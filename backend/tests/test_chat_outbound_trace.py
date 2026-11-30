import asyncio
import json
import logging
import re
from uuid import UUID, uuid4

import httpx
import pytest

from backend.app import chat_model
from backend.app.ai_server import AIEndpoint, AIServerClient, AIServerConfig, AIServerError
from backend.app.chat_trace import ai_http_stream, chat_trace_scope, logger


def events(caplog):
    return [json.loads(record.getMessage()) for record in caplog.records if record.name == logger.name]


def config():
    return AIServerConfig("https://ai.example", "private-key-" + "x" * 32)


def test_both_transports_correlate_each_send_and_isolate_messages(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=logger.name)
    received = []

    async def handler(request):
        await asyncio.sleep(0)
        rid, = request.headers.get_list("X-Request-ID")
        assert str(UUID(rid)) == rid and UUID(rid).version == 4
        cid = str(uuid4())
        received.append((request.url.path, rid, cid))
        return httpx.Response(200, json={"answer": "모의 답변", "model": "fixture"},
                              headers={"X-Request-ID": rid.upper(), "X-AutoFit-Call-ID": cid.upper()})

    transport = httpx.MockTransport(handler)
    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client_class(**{**kw, "transport": transport}))
    monkeypatch.setattr(chat_model, "get_model_config", lambda: chat_model.ModelConfig(
        "https://ai.example/chat", config().api_key))

    async def message():
        async with chat_trace_scope():
            assert await chat_model.request_model("private-message") == "모의 답변"
            await AIServerClient(config()).post(AIEndpoint.CHAT, {"content": "private-message"})

    async def scenario():
        await asyncio.gather(message(), message())

    asyncio.run(scenario())
    logs = events(caplog)
    assert len(received) == 4 and len({cid for _, _, cid in received}) == 4
    assert len({rid for _, rid, _ in received}) == 2 and len(logs) == 8
    for path, rid, cid in received:
        start, end = [row for row in logs if row["request_id"] == rid and row["path"] == path]
        assert start["event"] == "ai_chat_outbound_started"
        assert end["event"] == "ai_chat_outbound_finished"
        assert start["attempt_number"] == end["attempt_number"] == (1 if path == "/chat" else 2)
        assert end["ai_request_id"] == rid and end["ai_call_id"] == cid
        assert end["status_code"] == 200 and end["elapsed_ms"] >= 0
        for row in (start, end):
            assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", row["timestamp"])
    assert "private-" not in json.dumps(logs)


@pytest.mark.parametrize("status", [401, 422, 500])
def test_error_response_keeps_observed_status_and_ai_generated_ids(status, caplog):
    caplog.set_level(logging.INFO, logger=logger.name)
    fallback, cid = str(uuid4()), str(uuid4())
    transport = httpx.MockTransport(lambda req: httpx.Response(status, text="private-error", headers={
        "X-Request-ID": fallback, "X-AutoFit-Call-ID": cid, "X-Unrelated": "private-header",
    }))
    with pytest.raises(AIServerError):
        asyncio.run(AIServerClient(config(), transport=transport).post(AIEndpoint.CHAT, {}))
    start, end = events(caplog)
    assert start["request_id"] == end["request_id"] != fallback
    assert (end["status_code"], end["ai_request_id"], end["ai_call_id"]) == (status, fallback, cid)
    assert "private-" not in json.dumps([start, end])


@pytest.mark.parametrize("bad", ["missing", "duplicate", "space", "comma", "version", "compact", "raw"])
def test_untrusted_response_ids_are_filtered_independently(bad, caplog):
    caplog.set_level(logging.INFO, logger=logger.name)
    rid, cid = str(uuid4()), str(uuid4())
    values = {"missing": [], "duplicate": [rid, rid], "space": [" " + rid], "comma": [rid + "," + rid],
              "version": [rid[:14] + "1" + rid[15:]], "compact": [rid.replace("-", "")],
              "raw": ["private-header"]}

    async def scenario():
        for bad_header, good_header in (("X-Request-ID", "X-AutoFit-Call-ID"), ("X-AutoFit-Call-ID", "X-Request-ID")):
            headers = [(bad_header, v) for v in values[bad]] + [(good_header, cid)]
            transport = httpx.MockTransport(lambda req: httpx.Response(200, json={}, headers=headers))
            await AIServerClient(config(), transport=transport).post(AIEndpoint.CHAT, {})

    asyncio.run(scenario())
    _, first, _, second = events(caplog)
    assert (first["ai_request_id"], first["ai_call_id"]) == (None, cid)
    assert (second["ai_request_id"], second["ai_call_id"]) == (cid, None)
    assert "private-" not in json.dumps(events(caplog)) and rid not in json.dumps(events(caplog))


@pytest.mark.parametrize("error", [httpx.ReadTimeout, httpx.ConnectError, asyncio.CancelledError])
def test_no_response_emits_one_finish_without_status_or_returned_ids(error, caplog):
    caplog.set_level(logging.INFO, logger=logger.name)

    def handler(request):
        raise error("private-exception")

    with pytest.raises(asyncio.CancelledError if error is asyncio.CancelledError else AIServerError):
        asyncio.run(AIServerClient(config(), transport=httpx.MockTransport(handler)).post(AIEndpoint.CHAT, {}))
    start, end = events(caplog)
    assert start["request_id"] == end["request_id"]
    assert end["event"] == "ai_chat_outbound_finished"
    assert end["status_code"] is end["ai_request_id"] is end["ai_call_id"] is None
    assert "private-" not in json.dumps([start, end])


def test_body_failure_keeps_received_headers(caplog):
    caplog.set_level(logging.INFO, logger=logger.name)
    cid = str(uuid4())

    class BrokenBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"{"
            raise httpx.ReadError("private-stream-error")

    def handler(req):
        return httpx.Response(200, stream=BrokenBody(), headers={
            "X-Request-ID": req.headers["X-Request-ID"], "X-AutoFit-Call-ID": cid,
        })

    with pytest.raises(AIServerError):
        asyncio.run(AIServerClient(config(), transport=httpx.MockTransport(handler)).post(AIEndpoint.CHAT, {}))
    start, end = events(caplog)
    assert (end["status_code"], end["ai_request_id"], end["ai_call_id"]) == (200, start["request_id"], cid)


def test_exact_method_and_path_only_and_query_never_logged(caplog):
    caplog.set_level(logging.INFO, logger=logger.name)
    captured = []

    def handler(req):
        captured.append(req.headers.get("X-Request-ID"))
        return httpx.Response(200, json={})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            for method, path in (("GET", "/chat"), ("POST", "/chat/"), ("POST", "/chat/intent-test"),
                                 ("GET", "/health/chat"), ("POST", "/recommend/diet"),
                                 ("POST", "/chat?private-query")):
                async with ai_http_stream(client, method, "https://ai.example" + path, headers={}):
                    pass

    asyncio.run(scenario())
    start, end = events(caplog)
    assert captured == [None] * 5 + [start["request_id"]]
    assert start["path"] == end["path"] == "/chat"
    assert "private-query" not in json.dumps([start, end])
