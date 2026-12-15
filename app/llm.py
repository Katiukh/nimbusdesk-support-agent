import asyncio
import json
import os
import time

import httpx

from app.config import CONFIG, LLM_BASE_URL
from app.telemetry import span, record_llm, context_snapshot
from app.prompts import PROMPT_VERSION
from app.reliability import (
    IncompleteLLMStream,
    get_budget,
    is_retryable,
    retry_delay,
    retry_sleep,
)


async def call_llm(
    messages,
    tools=None,
    max_tokens=256,
    config=None,
    tool_choice="auto",
    on_delta=None,
):
    config = config or CONFIG
    limits = config["limits"]
    budget = get_budget(config)
    max_retries = limits.get("max_retries", 2)

    for retry_index in range(max_retries + 1):
        attempt_tokens = budget.check_attempt(max_tokens)
        timeout = min(limits["llm_timeout_seconds"], budget.remaining_time())
        callback_started = False

        async def deliver(text):
            nonlocal callback_started
            # Never retry once any raw content reached a downstream parser.
            callback_started = True
            await on_delta(text)

        budget.attempts += 1
        try:
            with span("llm.attempt", **{
                "llm.model": config["llm"]["model"],
                "llm.prompt_version": PROMPT_VERSION,
                "llm.phase": "agent" if tools else "review_or_text",
                "llm.temperature": config["llm"]["temperature"],
                "llm.max_tokens": attempt_tokens,
                "llm.seed": 42,
                "llm.retry_index": retry_index,
                "llm.cost_status": "not_estimated_local_model",
                "context.snapshot": context_snapshot(messages),
            }) as attempt_span:
                attempt_start = time.perf_counter()
                try:
                    async with asyncio.timeout(timeout):
                        result = await _call_once(
                            messages=messages,
                            tools=tools,
                            max_tokens=attempt_tokens,
                            config=config,
                            tool_choice=tool_choice,
                            on_delta=deliver if on_delta is not None else None,
                            timeout=timeout,
                        )
                except BaseException as err:
                    status = "cancelled" if isinstance(err, asyncio.CancelledError) else "error"
                    record_llm(attempt_span, attempt_start, retry_index, status)
                    if isinstance(err, httpx.HTTPStatusError):
                        attempt_span.set_attribute("http.status_code", err.response.status_code)
                    raise
                else:
                    record_llm(attempt_span, attempt_start, retry_index, "ok", result)
        except Exception as exc:
            # With no usage from a failed attempt we conservatively charge the
            # requested output cap, except for explicit HTTP rate rejection.
            if not (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429):
                budget.uncertain_output += attempt_tokens

            if callback_started or not is_retryable(exc) or retry_index >= max_retries:
                raise

            budget.check_attempt(max_tokens)
            delay = retry_delay(exc, retry_index)
            if delay >= budget.remaining_time():
                raise TimeoutError("Retry would exceed request deadline") from exc
            budget.retries += 1

            if budget.on_event is not None:
                await budget.on_event("llm_retry", {
                    "attempt": retry_index + 2,
                    "reason": (
                        f"http_{exc.response.status_code}"
                        if isinstance(exc, httpx.HTTPStatusError)
                        else type(exc).__name__
                    ),
                    "delay_seconds": delay,
                })

            await retry_sleep(delay, budget)
            continue

        usage = result.get("usage") or {}
        budget.observed_output += usage.get("completion_tokens", attempt_tokens)
        result["retries"] = retry_index
        return result

    raise RuntimeError("Unreachable LLM retry state")


async def _call_once(
    messages, tools, max_tokens, config, tool_choice, on_delta, timeout,
):
    payload = {
        "model": config["llm"]["model"],
        "messages": messages,
        "temperature": config["llm"]["temperature"],
        "max_tokens": max_tokens,
        "seed": 42,
        "stream": True,
        "stream_options": {"include_usage": True},
    }

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice

    headers = {}
    api_key = os.getenv("LLM_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    content_parts = []
    tool_calls = {}
    usage = {}
    finish_reason = None
    response_id = None
    started_at = time.perf_counter()
    first_delta_at = None
    stream_finished = False

    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream(
            "POST",
            f"{LLM_BASE_URL.rstrip('/')}/chat/completions",
            json=payload,
            headers=headers,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    stream_finished = True
                    break
                chunk = json.loads(data)
                response_id = chunk.get("id", response_id)
                if chunk.get("usage"):
                    usage = chunk["usage"]

                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    content = delta.get("content") or ""
                    calls = delta.get("tool_calls") or []
                    if first_delta_at is None and (content or calls):
                        first_delta_at = time.perf_counter()
                    if content:
                        content_parts.append(content)
                        if on_delta is not None:
                            await on_delta(content)

                    for call in calls:
                        index = call["index"]
                        target = tool_calls.setdefault(index, {
                            "id": "", "type": "function",
                            "function": {"name": "", "arguments": ""},
                        })
                        if call.get("id"):
                            target["id"] = call["id"]
                        function = call.get("function") or {}
                        target["function"]["name"] += function.get("name") or ""
                        target["function"]["arguments"] += function.get("arguments") or ""
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]

    if not stream_finished or finish_reason is None:
        raise IncompleteLLMStream("Incomplete LLM stream")

    message = {"role": "assistant", "content": "".join(content_parts)}
    if tool_calls:
        for call in tool_calls.values():
            if not call["function"]["arguments"].strip():
                call["function"]["arguments"] = "{}"
        message["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]

    return {
        "id": response_id,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": usage,
        "ttft_seconds": first_delta_at - started_at if first_delta_at is not None else None,
        "latency_seconds": time.perf_counter() - started_at,
    }
