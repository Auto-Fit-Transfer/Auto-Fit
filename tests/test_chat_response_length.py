"""Chat answer length contract; every external dependency is replaced locally."""

import json
from types import SimpleNamespace

import httpx
import pytest

import app.core.security as security
import app.routers.chat_router as router
import app.services.chat_orchestrator_service as orchestrator
from app.main import app
from app.schemas.chat import (
    BackendChatResponse,
    ChatActiveExerciseSessionContext,
    ChatContext,
    ChatPendingAction,
    ChatRequest,
    ChatResponse,
)
from app.services.chat_persona_service import build_persona_system_instructions


LENGTH_FALLBACK = (
    "답변을 300자 안으로 정리하지 못했어요. "
    "궁금한 내용을 한 가지씩 물어봐 주세요."
)


def non_whitespace_count(text: str) -> int:
    return sum(not character.isspace() for character in text)


def response_payload(kind: str, text: str) -> dict:
    if kind == "orchestrate":
        return {"intent": "general_chat", "message": text, "action": "general_chat"}
    return {"answer": text, "model": "test-model"}


def response_model(kind: str):
    return ChatResponse if kind == "orchestrate" else BackendChatResponse


def answer_field(kind: str) -> str:
    return "message" if kind == "orchestrate" else "answer"


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
@pytest.mark.parametrize("length", [299, 300])
def test_answer_at_or_under_non_whitespace_limit_is_unchanged(kind, length):
    text = "가" * length
    result = response_model(kind).model_validate(response_payload(kind, text))
    assert getattr(result, answer_field(kind)) == text
    assert json.loads(result.model_dump_json())[answer_field(kind)] == text


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
def test_301_character_sentence_without_safe_boundary_uses_short_fallback(kind):
    text = "가" * 301
    result = response_model(kind).model_validate_json(
        json.dumps(response_payload(kind, text), ensure_ascii=False)
    )
    answer = getattr(result, answer_field(kind))
    assert 0 < non_whitespace_count(answer) <= 300
    assert answer == LENGTH_FALLBACK
    assert json.loads(result.model_dump_json())[answer_field(kind)] == answer


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
@pytest.mark.parametrize("separator", [" ", "\t", "\n", "\r\n", "\u00a0", "\u3000"])
def test_spaces_and_unicode_whitespace_do_not_count_toward_limit(kind, separator):
    text = separator.join(["🙂"] * 299) + "!"
    assert non_whitespace_count(text) == 300
    result = response_model(kind).model_validate_json(
        json.dumps(response_payload(kind, text), ensure_ascii=False)
    )
    assert getattr(result, answer_field(kind)) == text


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
def test_overflow_replaces_entire_answer_even_when_first_sentence_fits(kind):
    prefix = "먼저 확인할 내용이에요."
    text = prefix + " 아직 끝나지 않은 설명" * 60
    result = response_model(kind).model_validate(response_payload(kind, text))
    answer = getattr(result, answer_field(kind))
    assert non_whitespace_count(answer) <= 300
    assert answer == LENGTH_FALLBACK
    assert prefix not in answer


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
def test_299_character_prefix_is_not_returned_without_remaining_context(kind):
    prefix = "가" * 298 + "."
    text = prefix + " 이어지는 설명은 길어요." * 30
    result = response_model(kind).model_validate(response_payload(kind, text))
    answer = getattr(result, answer_field(kind))
    assert answer == LENGTH_FALLBACK
    assert non_whitespace_count(answer) <= 300


@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
def test_overlong_exercise_advice_never_returns_prefix_without_safety_condition(kind):
    text = (
        "이어서 동작을 반복해 주세요. "
        + "진행 상태를 확인하는 참고 설명이에요. " * 40
        + "단, 통증이 있으면 반복하지 말고 즉시 중단해 주세요."
    )
    result = response_model(kind).model_validate(response_payload(kind, text))
    answer = getattr(result, answer_field(kind))
    assert answer == LENGTH_FALLBACK
    assert "동작을 반복" not in answer
    assert "통증" not in answer


def test_shortening_answer_preserves_structured_action_data_and_sources():
    pending = ChatPendingAction(
        action="diet_replace", target_day="monday", target_meal="lunch"
    )
    data = {"description": "경로와 영양정보는 요약하지 않아요." * 50, "items": [1, 2, 3]}
    sources = [{"source_org": "검증 기관", "title": "긴 출처명" * 100}]
    result = ChatResponse(
        intent="diet_replace_request",
        message="변경하려면 확인해 주세요. " + "상세 설명이에요. " * 80,
        action="confirm_diet_replace",
        action_status="awaiting_confirmation",
        requires_backend_apply=False,
        pending_action=pending,
        target_day="monday",
        target_meal="lunch",
        data=data,
        sources=sources,
    )
    dumped = json.loads(result.model_dump_json())
    assert non_whitespace_count(dumped["message"]) <= 300
    assert dumped["message"] == LENGTH_FALLBACK
    assert dumped["data"] == data
    assert dumped["sources"] == sources
    assert dumped["pending_action"] == pending.model_dump(mode="json")
    assert dumped["action"] == "confirm_diet_replace"
    assert dumped["action_status"] == "awaiting_confirmation"
    assert dumped["requires_backend_apply"] is False
    assert dumped["target_day"] == "monday"
    assert dumped["target_meal"] == "lunch"


@pytest.mark.parametrize("character_id", [None, "quni", "nabi", "coach"])
def test_answer_length_prompt_applies_with_or_without_persona(character_id):
    prompt = build_persona_system_instructions("기존 안전 규칙", character_id)
    assert "기존 안전 규칙" in prompt
    assert "300" in prompt
    assert "공백" in prompt
    if character_id is not None:
        assert "답변 전체" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("character_id", [None, "quni", "nabi", "coach"])
async def test_existing_emergency_stop_text_remains_complete(monkeypatch, character_id):
    async def forbid_external_answer(*args, **kwargs):
        raise AssertionError("Emergency stop guidance must not call an external model")

    for name in (
        "answer_general_chat", "answer_exercise_question",
        "answer_diet_question", "answer_health_question_with_sources",
    ):
        monkeypatch.setattr(orchestrator, name, forbid_external_answer)
    context = ChatContext(active_exercise_session=ChatActiveExerciseSessionContext(
        session_id="11111111-1111-1111-1111-111111111111",
        plan_session_id="22222222-2222-2222-2222-222222222222",
        status="in_progress", version="test-version",
    ))
    result = await orchestrator.process_chat(ChatRequest(
        content="어지러워요", context=context, character_id=character_id,
    ))
    expected = (
        "즉시 운동을 멈추고 넘어지지 않도록 앉거나 편한 "
        "자세를 취해 주세요. 증상이 심하거나 계속되면 "
        "의료진과 상담해 주세요. 응급 신호가 있으면 주변에 "
        "도움을 요청하고 119에 연락해 주세요."
    )
    assert non_whitespace_count(expected) <= 300
    assert result.message == expected
    assert result.action == "exercise_session_stop"
    assert result.action_status == "ready_for_backend_apply"
    assert result.requires_backend_apply is True
    assert result.pending_action is None
    assert result.data["safety_guidance"]["allow_resume"] is False
    assert result.data["safety_guidance"]["allow_replacement"] is False
    assert result.data["safety_guidance"]["emergency_number"] == "119"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["orchestrate", "legacy"])
async def test_http_response_model_enforces_limit_for_oversized_provider_result(
    monkeypatch, kind,
):
    text = "먼저 알려드릴 내용이에요. " + "추가 설명을 계속해요. " * 100
    payload = response_payload(kind, text)
    if kind == "orchestrate":
        payload["data"] = {"unchanged": "상세 데이터" * 100}

    async def fake_result(request):
        # Return a dict so FastAPI's response model must enforce the limit.
        return payload

    monkeypatch.setattr(security, "get_settings", lambda: SimpleNamespace(
        ai_server_api_key="test-chat-length-key",
    ))
    monkeypatch.setattr(
        router,
        "process_chat" if kind == "orchestrate" else "generate_backend_chat_response",
        fake_result,
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.post(
            "/chat/orchestrate" if kind == "orchestrate" else "/chat",
            headers={"Authorization": "Bearer test-chat-length-key"},
            json={"content" if kind == "orchestrate" else "question": "안녕하세요"},
        )
    assert response.status_code == 200, response.text
    body = response.json()
    answer = body[answer_field(kind)]
    assert 0 < non_whitespace_count(answer) <= 300
    assert answer == LENGTH_FALLBACK
    if kind == "orchestrate":
        assert body["data"] == payload["data"]
