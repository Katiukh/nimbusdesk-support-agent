import asyncio
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


class LLMBudgetExceeded(RuntimeError):
    pass


class IncompleteLLMStream(RuntimeError):
    pass


@dataclass
class LLMBudget:
    max_calls: int
    max_output: int
    deadline: float
    on_event: object = None
    attempts: int = 0
    retries: int = 0
    observed_output: int = 0
    uncertain_output: int = 0

    @classmethod
    def from_config(cls, config, on_event=None):
        limits = config["limits"]
        return cls(
            max_calls=limits["max_llm_calls"],
            max_output=limits["max_output_tokens"],
            deadline=time.monotonic() + limits["request_timeout_seconds"],
            on_event=on_event,
        )

    def remaining_time(self):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Request deadline exceeded")
        return remaining

    def check_attempt(self, max_tokens):
        self.remaining_time()
        if self.attempts >= self.max_calls:
            raise LLMBudgetExceeded("LLM attempt limit exceeded")
        remaining = self.max_output - self.observed_output - self.uncertain_output
        if remaining <= 0:
            raise LLMBudgetExceeded("Output token budget exceeded")
        return min(max_tokens, remaining)


_current_budget = ContextVar("llm_budget", default=None)


@contextmanager
def request_budget(config, on_event=None):
    budget = LLMBudget.from_config(config, on_event)
    token = _current_budget.set(budget)
    try:
        yield budget
    finally:
        _current_budget.reset(token)


def get_budget(config):
    return _current_budget.get() or LLMBudget.from_config(config)


def is_retryable(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or 500 <= exc.response.status_code < 600
    return isinstance(exc, (TimeoutError, httpx.TransportError, IncompleteLLMStream))


def retry_delay(exc, retry_index):
    delay = min(0.5 * (2 ** retry_index), 4.0)
    if isinstance(exc, httpx.HTTPStatusError):
        value = exc.response.headers.get("Retry-After")
        if value:
            try:
                seconds = float(value)
            except ValueError:
                try:
                    date = parsedate_to_datetime(value)
                    if date.tzinfo is None:
                        date = date.replace(tzinfo=timezone.utc)
                    seconds = (date - datetime.now(timezone.utc)).total_seconds()
                except (ValueError, TypeError, OverflowError):
                    seconds = 0
            # Respect a valid server delay, but do not exceed the request deadline.
            if seconds >= 0:
                delay = max(delay, seconds)
    return delay


async def retry_sleep(delay, budget):
    if delay >= budget.remaining_time():
        raise TimeoutError("Retry would exceed request deadline")
    await asyncio.sleep(delay)
