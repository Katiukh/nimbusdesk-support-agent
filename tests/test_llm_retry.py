import json
import unittest
from unittest.mock import patch

import httpx

from app.llm import call_llm
from app.reliability import LLMBudgetExceeded, IncompleteLLMStream, request_budget, retry_delay


CONFIG = {
    "llm": {"model": "fake", "temperature": 0},
    "limits": {
        "max_llm_calls": 6,
        "max_output_tokens": 2048,
        "request_timeout_seconds": 10,
        "llm_timeout_seconds": 1,
        "max_retries": 2,
    },
}
MESSAGES = [{"role": "user", "content": "test"}]


def event(payload):
    return "data: " + json.dumps(payload) + "\n\n"


def stream_response(complete=True):
    body = event({"choices": [{"delta": {"content": "hello"}, "finish_reason": None}]})
    if complete:
        body += event({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        body += event({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1}})
        body += "data: [DONE]\n\n"
    return httpx.Response(200, text=body)


class RetryTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, outcomes, callback=None, config=None, calls=None):
        config = config or CONFIG
        if calls is None:
            calls = []
        pending = iter(outcomes)

        def handler(request):
            calls.append(json.loads(request.content))
            item = next(pending)
            if item == "timeout":
                raise httpx.ReadTimeout("simulated", request=request)
            if isinstance(item, int):
                return httpx.Response(item)
            return stream_response(complete=(item == "success"))

        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(handler)
        with patch("app.llm.httpx.AsyncClient", side_effect=lambda **kw: real_client(transport=transport, **kw)), \
             patch("app.llm.retry_delay", return_value=0):
            result = await call_llm(MESSAGES, config=config, on_delta=callback)
        return result, calls

    async def test_recovers_429(self):
        result, calls = await self.exercise([429, "success"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["retries"], 1)

    async def test_recovers_503_and_timeout(self):
        result, calls = await self.exercise([503, "timeout", "success"])
        self.assertEqual(len(calls), 3)
        self.assertEqual(result["choices"][0]["message"]["content"], "hello")
        self.assertEqual(result["retries"], 2)

    async def test_no_retry_after_partial_callback(self):
        calls, emitted = [], []
        async def callback(text):
            emitted.append(text)
        with self.assertRaises(IncompleteLLMStream):
            await self.exercise(["partial", "success"], callback=callback, calls=calls)
        self.assertEqual(len(calls), 1)
        self.assertEqual(emitted, ["hello"])

    async def test_internal_partial_retry(self):
        result, calls = await self.exercise(["partial", "success"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["choices"][0]["message"]["content"], "hello")

    async def test_permanent_error(self):
        calls = []
        with self.assertRaises(httpx.HTTPStatusError):
            await self.exercise([400, "success"], calls=calls)
        self.assertEqual(len(calls), 1)

    async def test_retries_bounded(self):
        calls = []
        with self.assertRaises(httpx.HTTPStatusError):
            await self.exercise([503, 503, 503, "success"], calls=calls)
        self.assertEqual(len(calls), 3)

    async def test_shared_attempt_budget(self):
        config = {**CONFIG, "limits": {**CONFIG["limits"], "max_llm_calls": 2}}
        with request_budget(config) as budget:
            await self.exercise([429, "success"], config=config)
            with self.assertRaises(LLMBudgetExceeded):
                await self.exercise(["success"], config=config)
            self.assertEqual(budget.attempts, 2)

    async def test_shared_output_budget(self):
        config = {**CONFIG, "limits": {**CONFIG["limits"], "max_output_tokens": 300}}
        with request_budget(config) as budget:
            _, calls = await self.exercise([503, "success"], config=config)
            self.assertEqual([x["max_tokens"] for x in calls], [256, 44])
            self.assertEqual(budget.uncertain_output, 256)

    def test_retry_after(self):
        request = httpx.Request("POST", "http://fake")
        response = httpx.Response(429, headers={"Retry-After": "9"}, request=request)
        with self.assertRaises(httpx.HTTPStatusError) as ctx:
            response.raise_for_status()
        self.assertEqual(retry_delay(ctx.exception, 0), 9)


if __name__ == "__main__":
    unittest.main()
