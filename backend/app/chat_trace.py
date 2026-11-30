"""Correlate server-to-server chat HTTP attempts without recording their contents."""

import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import perf_counter
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx


logger = logging.getLogger("uvicorn.error.autofit.chat_outbound")


@dataclass
class ChatTrace:
    request_id: str = field(default_factory=lambda: str(uuid4()))
    attempts: int = 0

    async def next_attempt(self) -> tuple[str, int]:
        self.attempts += 1
        return self.request_id, self.attempts


AttemptSource = Callable[[], Awaitable[tuple[str, int]]]
_attempt_source: ContextVar[AttemptSource | None] = ContextVar("ai_chat_attempt_source", default=None)


def current_or_new_attempt_source() -> AttemptSource:
    return _attempt_source.get() or ChatTrace().next_attempt


@asynccontextmanager
async def chat_trace_scope(next_attempt: AttemptSource | None = None):
    token = _attempt_source.set(next_attempt or ChatTrace().next_attempt)
    try:
        yield
    finally:
        _attempt_source.reset(token)


def safe_uuid4(value: object) -> str | None:
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    canonical = str(parsed)
    return canonical if parsed.version == 4 and canonical == value.lower() else None


def _response_id(response: httpx.Response | None, header: str) -> str | None:
    if response is None:
        return None
    values = response.headers.get_list(header)
    return safe_uuid4(values[0]) if len(values) == 1 else None


def _emit(event: str, **fields) -> None:
    timestamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    logger.info(json.dumps({"event": event, "timestamp": timestamp, **fields}, separators=(",", ":")))


@asynccontextmanager
async def ai_http_stream(client, method, url, *, headers, **kwargs):
    path = urlsplit(url).path
    if method != "POST" or path not in {"/chat", "/chat/orchestrate"}:
        async with client.stream(method, url, headers=headers, **kwargs) as response:
            yield response
        return

    next_attempt = current_or_new_attempt_source()
    request_id, number = await next_attempt()
    fields = {"request_id": request_id, "attempt_number": number, "path": path}
    started = perf_counter()
    response = None
    _emit("ai_chat_outbound_started", **fields)
    try:
        async with client.stream(
            method, url, headers={**headers, "X-Request-ID": request_id}, **kwargs
        ) as response:
            yield response
    finally:
        _emit("ai_chat_outbound_finished", **fields,
              elapsed_ms=round((perf_counter() - started) * 1000, 3),
              status_code=response.status_code if response is not None else None,
              ai_request_id=_response_id(response, "X-Request-ID"),
              ai_call_id=_response_id(response, "X-AutoFit-Call-ID"))
