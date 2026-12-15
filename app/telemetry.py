"""Low-cardinality metrics and privacy-conscious OpenTelemetry spans."""
import asyncio
import hashlib
import json
import os
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Histogram

TRACER = trace.get_tracer("nimbusdesk")
_initialized = False
REQUESTS = Counter("nimbus_chat_requests", "Chat attempts", ["status", "config"])
DURATION = Histogram("nimbus_chat_duration_seconds", "Chat application duration", ["status", "config"], buckets=(.1,.5,1,2,5,10,20,30,60,120,240))
TTFT = Histogram("nimbus_chat_ttft_seconds", "Time to first nonempty text queued", ["config"], buckets=(.1,.5,1,2,5,10,20,30,60,120))
LLM_ATTEMPTS = Counter("nimbus_llm_attempts", "Physical LLM calls", ["status", "retry"])
LLM_DURATION = Histogram("nimbus_llm_duration_seconds", "LLM attempt duration", ["status"], buckets=(.1,.5,1,2,5,10,20,30,60,120))
LLM_TTFT = Histogram("nimbus_llm_ttft_seconds", "Time to first text or tool fragment", buckets=(.05,.1,.25,.5,1,2,5,10,20,30,60))
TOKENS = Counter("nimbus_llm_tokens", "Provider-reported tokens", ["direction"])
TOOL_DURATION = Histogram("nimbus_tool_duration_seconds", "Tool execution duration", ["tool", "status"], buckets=(.01,.05,.1,.25,.5,1,2,5,10,30))
KNOWN_TOOLS = {"get_account", "get_service_status", "get_ticket", "search_knowledge", "propose_ticket", "create_ticket"}


def init_tracing():
    global _initialized
    if _initialized or os.getenv("TRACE_ENABLED", "1") == "0":
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    provider = TracerProvider(resource=Resource.create({"service.name": "nimbusdesk-agent"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
        endpoint=os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "http://127.0.0.1:4318/v1/traces"), timeout=3,
    )))
    trace.set_tracer_provider(provider)
    _initialized = True


def current_trace_id():
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


@contextmanager
def span(name, **attributes):
    # Never record exception text or stack frames: they can contain credentials.
    with TRACER.start_as_current_span(name, attributes=attributes, record_exception=False, set_status_on_exception=False) as active:
        try:
            yield active
        except BaseException as exc:
            active.set_attribute("status", "cancelled" if isinstance(exc, asyncio.CancelledError) else "error")
            active.set_attribute("error.type", type(exc).__name__)
            active.set_status(Status(StatusCode.ERROR))
            raise


def record_llm(active, started, retry, status, result=None):
    active.set_attribute("status", status)
    LLM_ATTEMPTS.labels(status, str(bool(retry)).lower()).inc()
    LLM_DURATION.labels(status).observe(time.perf_counter() - started)
    if result is None:
        return
    usage = result.get("usage") or {}
    for key, direction in (("prompt_tokens", "input"), ("completion_tokens", "output")):
        if key in usage:
            active.set_attribute("llm." + key, usage[key])
            TOKENS.labels(direction).inc(usage[key])
    if result.get("ttft_seconds") is not None:
        active.set_attribute("llm.ttft_seconds", result["ttft_seconds"])
        LLM_TTFT.observe(result["ttft_seconds"])
    active.set_attribute("llm.finish_reason", result["choices"][0].get("finish_reason") or "unknown")


def safe_tool_name(name):
    return name if name in KNOWN_TOOLS else "unknown"


@lru_cache(maxsize=1)
def index_version():
    path = Path(__file__).resolve().parents[1] / "data" / "knowledge.jsonl"
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "unknown"


def context_snapshot(messages):
    # Deliberately omit arbitrary user, assistant, memory and ticket text.
    # Keep order, roles, sizes and trusted tool names, not just hashes.
    snapshot = []
    for msg in messages:
        item = {"role": msg.get("role", "unknown"), "chars": len(str(msg.get("content") or ""))}
        if msg.get("tool_calls"):
            item["tools"] = [safe_tool_name(c.get("function", {}).get("name")) for c in msg["tool_calls"]]
        # Review context wraps the original conversation in a JSON object.
        if msg.get("role") == "user" and isinstance(msg.get("content"), str):
            try:
                value = json.loads(msg["content"])
            except (ValueError, TypeError):
                value = None
            if isinstance(value, dict) and isinstance(value.get("conversation"), list) and "draft_answer" in value:
                item["review_context_messages"] = len(value["conversation"])
        snapshot.append(item)
    return json.dumps(snapshot, ensure_ascii=False)
