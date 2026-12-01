"""Correlation logging without request bodies, secrets, or external calls."""

import asyncio
import copy
import json
import logging
import os
import subprocess
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

import app.core.security as security
import app.routers.chat_router as chat_router
from app.core.chat_request_logging import ChatRequestLoggingMiddleware
from app.main import app
from app.schemas.chat import BackendChatResponse, ChatResponse


LOGGER_NAME = "uvicorn.error.autofit.chat_requests"
REQUEST_ID = "ea430609-7be8-44b3-a3c2-8901493bddbd"
ALLOWED_LOG_FIELDS = {
    "event", "request_id", "call_id", "request_id_source", "received_at",
    "method", "path", "worker_pid", "status_code", "outcome",
    "duration_ms", "completed_at", "response_complete",
}


@pytest.fixture(autouse=True)
def capture_chat_request_logger(caplog):
    logger = logging.getLogger(LOGGER_NAME)
    previous_propagation = logger.propagate
    logger.propagate = False
    logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)
    try:
        yield
    finally:
        logger.removeHandler(caplog.handler)
        logger.propagate = previous_propagation


def events(caplog):
    result = []
    for record in caplog.records:
        if record.name != LOGGER_NAME:
            continue
        event = json.loads(record.getMessage())
        assert set(event) <= ALLOWED_LOG_FIELDS
        result.append(event)
    return result


def assert_uuid4(value):
    parsed = UUID(value)
    assert parsed.version == 4
    assert str(parsed) == value


def assert_utc_timestamp(value):
    assert value.endswith("Z")
    parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00")
    assert parsed.tzinfo == timezone.utc


def make_scope(*, path="/chat", method="POST", headers=None, scope_type="http"):
    return {
        "type": scope_type,
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"private_query=DO_NOT_LOG_QUERY",
        "headers": list(headers or []),
        "client": ("192.0.2.123", 4567),
        "server": ("testserver", 80),
    }


async def invoke(inner, *, scope=None):
    sent = []

    async def receive():
        raise AssertionError("Middleware must not read the request body")

    async def send(message):
        sent.append(copy.deepcopy(message))

    await ChatRequestLoggingMiddleware(inner)(scope or make_scope(), receive, send)
    return sent


async def normal_inner(scope, receive, send):
    await send({
        "type": "http.response.start", "status": 200,
        "headers": [(b"content-type", b"application/json")],
    })
    await send({"type": "http.response.body", "body": b'{"answer":"unchanged"}'})


def assert_pair(logs, *, status=200, outcome="completed", complete=True, worker_pid=None):
    assert len(logs) == 2
    received, completed = logs
    assert received["event"] == "chat_http_received"
    assert completed["event"] == "chat_http_completed"
    assert received["status_code"] is None
    assert received["outcome"] == "received"
    assert completed["status_code"] == status
    assert completed["outcome"] == outcome
    assert completed["response_complete"] is complete
    assert completed["duration_ms"] >= 0
    for field in ("request_id", "call_id", "request_id_source", "received_at", "method", "path"):
        assert received[field] == completed[field]
    for event in logs:
        assert_uuid4(event["request_id"])
        assert_uuid4(event["call_id"])
        assert event["worker_pid"] == (os.getpid() if worker_pid is None else worker_pid)
        assert_utc_timestamp(event["received_at"])
    assert_utc_timestamp(completed["completed_at"])


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/chat", "/chat/orchestrate"])
@pytest.mark.parametrize("upper_case", [False, True])
async def test_backend_uuid_is_normalized_and_returned_with_call_id(caplog, path, upper_case):
    supplied = REQUEST_ID.upper() if upper_case else REQUEST_ID
    sent = await invoke(normal_inner, scope=make_scope(
        path=path, headers=[(b"X-Request-ID", supplied.encode())],
    ))
    logs = events(caplog)
    assert_pair(logs)
    assert logs[0]["request_id"] == REQUEST_ID
    assert logs[0]["request_id_source"] == "backend"
    assert logs[0]["path"] == path
    headers = dict(sent[0]["headers"])
    assert headers[b"x-request-id"].decode() == REQUEST_ID
    assert headers[b"x-autofit-call-id"].decode() == logs[0]["call_id"]
    assert sent[1] == {"type": "http.response.body", "body": b'{"answer":"unchanged"}'}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("headers", "source"),
    [
        ([], "generated_missing"),
        ([(b"x-request-id", b"private@example.com")], "generated_invalid"),
        ([(b"x-request-id", b"")], "generated_invalid"),
        ([(b"x-request-id", REQUEST_ID.replace("-", "").encode())], "generated_invalid"),
        ([(b"x-request-id", b" ea430609-7be8-44b3-a3c2-8901493bddbd")], "generated_invalid"),
        ([(b"x-request-id", b"ea430609-7be8-14b3-a3c2-8901493bddbd")], "generated_invalid"),
        ([(b"x-request-id", b"ea430609-7be8-44b3-33c2-8901493bddbd")], "generated_invalid"),
        ([(b"x-request-id", REQUEST_ID.encode())] * 2, "generated_invalid"),
        ([(b"x-request-id", REQUEST_ID.encode()), (b"X-REQUEST-ID", b"private@example.com")], "generated_invalid"),
        ([(b"x-request-id", b"\xffprivate-invalid")], "generated_invalid"),
    ],
    ids=["missing", "pii", "empty", "compact", "space", "v1", "invalid-variant", "duplicate", "mixed-duplicate", "nonascii"],
)
async def test_invalid_or_missing_ids_are_replaced_without_echo(caplog, headers, source):
    sent = await invoke(normal_inner, scope=make_scope(headers=headers))
    logs = events(caplog)
    assert_pair(logs)
    assert logs[0]["request_id_source"] == source
    if headers:
        assert logs[0]["request_id"] not in [value.decode(errors="replace") for _, value in headers]
    response_headers = dict(sent[0]["headers"])
    assert response_headers[b"x-request-id"].decode() == logs[0]["request_id"]
    assert "private@example.com" not in json.dumps(logs)
    assert "private-invalid" not in json.dumps(logs)
    assert b"private" not in response_headers[b"x-request-id"]


@pytest.mark.asyncio
async def test_response_correlation_headers_are_unique_and_authoritative(caplog):
    async def inner(scope, receive, send):
        await send({
            "type": "http.response.start", "status": 200,
            "headers": [
                (b"X-Request-ID", b"invalid-inner-id"),
                (b"x-autofit-call-id", b"invalid-inner-call"),
                (b"content-type", b"application/json"),
            ],
        })
        await send({"type": "http.response.body", "body": b"{}"})

    sent = await invoke(inner)
    logs = events(caplog)
    headers = [(key.lower(), value) for key, value in sent[0]["headers"]]
    assert sum(key == b"x-request-id" for key, _ in headers) == 1
    assert sum(key == b"x-autofit-call-id" for key, _ in headers) == 1
    assert dict(headers)[b"x-request-id"].decode() == logs[0]["request_id"]
    assert dict(headers)[b"x-autofit-call-id"].decode() == logs[0]["call_id"]


@pytest.mark.asyncio
async def test_request_receive_and_streamed_response_are_untouched_and_private(caplog):
    body_chunks = [
        {"type": "http.request", "body": b"DO_NOT_LOG_BODY_PART_ONE", "more_body": True},
        {"type": "http.request", "body": b"DO_NOT_LOG_BODY_PART_TWO", "more_body": False},
    ]
    expected_response = [
        {"type": "http.response.body", "body": b"DO_NOT_LOG_RESPONSE_ONE", "more_body": True},
        {"type": "http.response.body", "body": b"DO_NOT_LOG_RESPONSE_TWO", "more_body": False},
    ]
    read_count = 0
    sent = []

    async def receive():
        nonlocal read_count
        chunk = body_chunks[read_count]
        read_count += 1
        return chunk

    async def send(message):
        sent.append(copy.deepcopy(message))

    async def inner(scope, passed_receive, passed_send):
        assert passed_receive is receive
        assert read_count == 0
        assert await passed_receive() == body_chunks[0]
        assert await passed_receive() == body_chunks[1]
        await passed_send({"type": "http.response.start", "status": 200, "headers": []})
        for chunk in expected_response:
            await passed_send(chunk)

    await ChatRequestLoggingMiddleware(inner)(
        make_scope(headers=[(b"authorization", b"Bearer DO_NOT_LOG_AUTH")]), receive, send,
    )
    assert read_count == 2
    assert sent[1:] == expected_response
    logs = events(caplog)
    assert_pair(logs)
    serialized = json.dumps(logs)
    for forbidden in ("DO_NOT_LOG", "192.0.2.123", "authorization", "private_query"):
        assert forbidden not in serialized


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "method", "scope_type"),
    [
        ("/chat", "GET", "http"),
        ("/chat/orchestrate", "GET", "http"),
        ("/chat/intent-test", "POST", "http"),
        ("/chat/", "POST", "http"),
        ("/health", "POST", "http"),
        ("/chat", "POST", "websocket"),
    ],
)
async def test_only_exact_post_chat_endpoints_are_logged(caplog, path, method, scope_type):
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope)

    scope = make_scope(path=path, method=method, scope_type=scope_type)
    assert await invoke(inner, scope=scope) == []
    assert seen == [scope]
    assert events(caplog) == []


@pytest.mark.asyncio
async def test_same_request_id_retry_has_separate_call_ids(caplog):
    responses = []
    for _ in range(2):
        responses.append(await invoke(normal_inner, scope=make_scope(
            headers=[(b"x-request-id", REQUEST_ID.encode())],
        )))
    logs = events(caplog)
    assert_pair(logs[:2])
    assert_pair(logs[2:])
    assert {event["request_id"] for event in logs} == {REQUEST_ID}
    call_ids = [dict(response[0]["headers"])[b"x-autofit-call-id"].decode() for response in responses]
    assert len(set(call_ids)) == 2
    assert [event["call_id"] for event in logs if event["event"] == "chat_http_received"] == call_ids


@pytest.mark.asyncio
async def test_concurrent_requests_keep_their_own_call_and_response_ids(caplog):
    arrived = 0
    release = asyncio.Event()

    async def inner(scope, receive, send):
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            release.set()
        await release.wait()
        await normal_inner(scope, receive, send)

    responses = await asyncio.gather(*[
        invoke(inner, scope=make_scope(path=path, headers=[(b"x-request-id", REQUEST_ID.encode())]))
        for path in ("/chat", "/chat/orchestrate")
    ])
    logs = events(caplog)
    assert len(logs) == 4
    received = [event for event in logs if event["event"] == "chat_http_received"]
    assert len(received) == 2
    assert len({event["call_id"] for event in received}) == 2
    for response, path in zip(responses, ("/chat", "/chat/orchestrate")):
        headers = dict(response[0]["headers"])
        call_id = headers[b"x-autofit-call-id"].decode()
        pair = [event for event in logs if event["call_id"] == call_id]
        assert_pair(pair)
        assert pair[0]["path"] == path
        assert pair[0]["request_id"] == headers[b"x-request-id"].decode() == REQUEST_ID


@pytest.mark.asyncio
@pytest.mark.parametrize("started, complete", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_exceptions_and_cancellation_are_reraised_with_observed_status(
    caplog, started, complete, cancelled,
):
    error = asyncio.CancelledError() if cancelled else RuntimeError("DO_NOT_LOG_EXCEPTION_BODY")

    async def inner(scope, receive, send):
        if started:
            await send({"type": "http.response.start", "status": 200, "headers": []})
        if complete:
            await send({"type": "http.response.body", "body": b"{}"})
        raise error

    with pytest.raises(type(error)) as captured:
        await invoke(inner)
    assert captured.value is error
    logs = events(caplog)
    assert_pair(
        logs, status=200 if started else None,
        outcome="cancelled" if cancelled else "exception", complete=complete,
    )
    assert "DO_NOT_LOG_EXCEPTION_BODY" not in json.dumps(logs)


@pytest.mark.asyncio
@pytest.mark.parametrize("started", [False, True])
async def test_return_without_final_response_body_is_incomplete(caplog, started):
    async def inner(scope, receive, send):
        if started:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"partial", "more_body": True})

    await invoke(inner)
    assert_pair(events(caplog), status=200 if started else None, outcome="incomplete", complete=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/chat", "/chat/orchestrate"])
@pytest.mark.parametrize("scenario, expected_status", [("ok", 200), ("unauthorized", 401), ("invalid", 422), ("handled-error", 500)])
async def test_registered_app_logs_success_and_handled_http_errors(
    monkeypatch, caplog, path, scenario, expected_status,
):
    legacy = path == "/chat"
    expected_body = (
        BackendChatResponse(answer="기본 응답이에요.", model="test-model").model_dump(exclude_none=True)
        if legacy else ChatResponse(
            intent="general_chat", message="기본 응답이에요.", action="general_chat",
            data={"unchanged": [1, 2]},
        ).model_dump(mode="json")
    )
    calls = []

    async def fake_service(request):
        calls.append(request)
        if scenario == "handled-error":
            raise RuntimeError("simulated service failure")
        return expected_body

    monkeypatch.setattr(security, "get_settings", lambda: SimpleNamespace(ai_server_api_key="test-log-key"))
    monkeypatch.setattr(
        chat_router, "generate_backend_chat_response" if legacy else "process_chat", fake_service,
    )
    headers = {"X-Request-ID": REQUEST_ID}
    if scenario != "unauthorized":
        headers["Authorization"] = "Bearer test-log-key"
    body = {} if scenario == "invalid" else {"question" if legacy else "content": "DO_NOT_LOG_USER_MESSAGE"}
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(path + "?private_query=DO_NOT_LOG_QUERY", headers=headers, json=body)
    assert response.status_code == expected_status
    logs = events(caplog)
    assert_pair(logs, status=expected_status)
    assert response.headers["X-Request-ID"] == REQUEST_ID
    assert response.headers["X-AutoFit-Call-ID"] == logs[0]["call_id"]
    assert "DO_NOT_LOG" not in json.dumps(logs)
    assert "test-log-key" not in json.dumps(logs)
    if scenario == "ok":
        assert response.json() == expected_body
    elif scenario in {"unauthorized", "invalid"}:
        assert calls == []


@pytest.mark.parametrize("path", ["/chat", "/chat/orchestrate"])
def test_chat_openapi_documents_correlation_response_headers(path):
    headers = app.openapi()["paths"][path]["post"]["responses"]["200"]["headers"]
    assert "X-Request-ID" in headers
    assert "X-AutoFit-Call-ID" in headers


@pytest.mark.asyncio
async def test_outer_error_handler_keeps_500_separate_from_unobserved_status(caplog):
    isolated_app = FastAPI()
    isolated_app.add_middleware(ChatRequestLoggingMiddleware)

    @isolated_app.post("/chat")
    async def broken_handler():
        raise RuntimeError("DO_NOT_LOG_EXCEPTION_BODY")

    transport = httpx.ASGITransport(app=isolated_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post("/chat", headers={"X-Request-ID": REQUEST_ID})
    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert "X-AutoFit-Call-ID" not in response.headers
    logs = events(caplog)
    assert_pair(logs, status=None, outcome="exception", complete=False)
    assert logs[0]["request_id"] == REQUEST_ID
    assert "DO_NOT_LOG_EXCEPTION_BODY" not in json.dumps(logs)


def test_default_uvicorn_configuration_emits_one_pair_on_stderr():
    # A separate process avoids changing pytest's logging/capture configuration.
    # Config only initializes logging; no socket, server, or external call starts.
    script = '''
import asyncio
import os
from uvicorn import Config
from app.core.chat_request_logging import ChatRequestLoggingMiddleware

async def inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"{}"})

async def receive():
    raise AssertionError("No body should be read")

async def send(message):
    pass

Config(inner, use_colors=False)
scope = {"type": "http", "method": "POST", "path": "/chat", "headers": []}
asyncio.run(ChatRequestLoggingMiddleware(inner)(scope, receive, send))
print(os.getpid())
'''
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", script],
        capture_output=True, text=True, encoding="utf-8", timeout=20, check=True,
    )
    # Windows venv python.exe can launch a second process; use the interpreter's
    # own PID, not the launcher PID. stdout contains only this test marker.
    worker_pid = int(result.stdout.strip())
    assert worker_pid != os.getpid()
    lines = [line for line in result.stderr.splitlines() if "chat_http_" in line]
    logs = [json.loads(line[line.index("{"):]) for line in lines]
    assert_pair(logs, worker_pid=worker_pid)
