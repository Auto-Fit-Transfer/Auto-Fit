"""Observe chat HTTP attempts without reading message bodies or credentials."""

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


# Inherit Uvicorn's INFO console handler, including in multi-worker deployments.
# No independent handler or file is added, so events are not duplicated here.
logger = logging.getLogger("uvicorn.error.autofit.chat_requests")

_CHAT_PATHS = frozenset({"/chat", "/chat/orchestrate"})
_UUID4_HEADER = re.compile(
    rb"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-4[0-9a-fA-F]{3}-"
    rb"[89aAbB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}"
)


def _request_id(scope: Scope) -> tuple[str, str]:
    values = [
        value
        for name, value in scope.get("headers", [])
        if name.lower() == b"x-request-id"
    ]
    if not values:
        return str(uuid4()), "generated_missing"
    if (
        len(values) == 1
        and len(values[0]) == 36
        and _UUID4_HEADER.fullmatch(values[0])
    ):
        return values[0].decode("ascii").lower(), "backend"
    # Do not copy an invalid value into logs, exceptions, or response headers.
    return str(uuid4()), "generated_invalid"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


class ChatRequestLoggingMiddleware:
    """Log one receive event and one terminal event per observed HTTP call.

    A request ID correlates a logical Backend message across retries; a call ID
    identifies one actual ASGI invocation. Neither ID provides deduplication.
    Request and response bodies are passed through without buffering them.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or scope.get("path") not in _CHAT_PATHS
        ):
            await self.app(scope, receive, send)
            return

        request_id, request_id_source = _request_id(scope)
        call_id = str(uuid4())
        started = perf_counter()
        common = {
            "request_id": request_id,
            "call_id": call_id,
            "request_id_source": request_id_source,
            "received_at": _utc_now(),
            "method": "POST",
            "path": scope["path"],
            "worker_pid": os.getpid(),
        }
        logger.info(json.dumps({
            "event": "chat_http_received",
            **common,
            "status_code": None,
            "outcome": "received",
        }, separators=(",", ":")))

        status_code = None
        response_complete = False
        outcome = "incomplete"

        async def send_with_ids(message: Message) -> None:
            nonlocal status_code, response_complete
            if message["type"] == "http.response.start":
                status_code = message["status"]
                # Upstream ASGI apps can use mixed-case raw header names.
                # Remove their trace headers case-insensitively before setting
                # the single authoritative pair for this invocation.
                message = {
                    **message,
                    "headers": [
                        (name, value)
                        for name, value in message.get("headers", [])
                        if name.lower() not in {b"x-request-id", b"x-autofit-call-id"}
                    ],
                }
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-AutoFit-Call-ID"] = call_id
            await send(message)
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                response_complete = True

        try:
            await self.app(scope, receive, send_with_ids)
            if response_complete:
                outcome = "completed"
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception:
            # Do not log exception text: it can contain questions or credentials.
            # An outer ServerErrorMiddleware may subsequently return a 500 that
            # this observer cannot see. Leave an unobserved status as null.
            outcome = "exception"
            raise
        finally:
            logger.info(json.dumps({
                "event": "chat_http_completed",
                **common,
                "completed_at": _utc_now(),
                "duration_ms": round((perf_counter() - started) * 1000, 3),
                "status_code": status_code,
                "outcome": outcome,
                "response_complete": response_complete,
            }, separators=(",", ":")))
