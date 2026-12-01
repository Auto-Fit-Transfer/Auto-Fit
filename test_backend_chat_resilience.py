import asyncio
from types import SimpleNamespace

import pytest

import app.services.llm_service as service
from app.routers.health_router import chat_health_check
from app.schemas.chat import BackendChatRequest, BackendChatHistoryItem


class SuccessResponses:
    async def create(self, **kwargs):
        return SimpleNamespace(
            status="completed",
            incomplete_details=None,
            output_text="  정상 레거시 응답  ",
            usage=None,
        )


class ErrorResponses:
    async def create(self, **kwargs):
        raise RuntimeError("simulated legacy OpenAI failure")


class SlowResponses:
    async def create(self, **kwargs):
        await asyncio.sleep(0.05)
        return SimpleNamespace(output_text="늦은 응답")


class EmptyResponses:
    async def create(self, **kwargs):
        return SimpleNamespace(
            status="completed",
            incomplete_details=None,
            output_text="  ",
            usage=None,
        )


class FakeOpenAI:
    responses_factory = SuccessResponses

    def __init__(self, *, api_key):
        self.responses = self.responses_factory()


async def _run_all() -> None:
    original_settings = service.get_settings
    original_openai = service.AsyncOpenAI

    settings = SimpleNamespace(
        openai_api_key="test-key",
        openai_model="test-model",
        chat_openai_timeout_seconds=1.0,
    )
    service.get_settings = lambda: settings
    service.AsyncOpenAI = FakeOpenAI
    service._reset_backend_chat_resilience_for_tests()

    request = BackendChatRequest(
        question="운동 방법을 알려줘",
        chat_history=[],
    )

    try:
        FakeOpenAI.responses_factory = SuccessResponses
        success = await service.generate_backend_chat_response(request)
        assert success.answer == "정상 레거시 응답"

        FakeOpenAI.responses_factory = ErrorResponses
        error_fallback = await service.generate_backend_chat_response(request)
        assert "잠시 후" in error_fallback.answer

        settings.chat_openai_timeout_seconds = 0.01
        FakeOpenAI.responses_factory = SlowResponses
        timeout_fallback = await service.generate_backend_chat_response(request)
        assert "잠시 후" in timeout_fallback.answer

        settings.chat_openai_timeout_seconds = 1.0
        FakeOpenAI.responses_factory = EmptyResponses
        empty_fallback = await service.generate_backend_chat_response(request)
        assert "잠시 후" in empty_fallback.answer

        health = await chat_health_check()
        stats = health["backend_chat_resilience"]
        assert stats == {
            "openai_requests": 4,
            "successes": 1,
            "fallbacks": 3,
            "timeouts": 1,
            "errors": 2,
            "incomplete_responses": 0,
            "usage_missing": 2,
            "input_tokens": 0,
            "cached_input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
        }
    finally:
        service.get_settings = original_settings
        service.AsyncOpenAI = original_openai
        service._reset_backend_chat_resilience_for_tests()


def main() -> None:
    asyncio.run(_run_all())
    print("Backend-compatible chat resilience 테스트: OK")


def test_existing_backend_chat_resilience() -> None:
    main()


@pytest.mark.asyncio
async def test_legacy_general_chat_repeats_with_privacy_and_no_storage(
    monkeypatch,
) -> None:
    calls = []

    class Responses:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                status="completed", incomplete_details=None, usage=None,
                output_text="일반 설명이에요. test@example.com 010-1234-5678",
            )

    monkeypatch.setattr(service, "get_openai_client", lambda: SimpleNamespace(
        responses=Responses(),
    ))
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        openai_model="gpt-5", chat_openai_timeout_seconds=1.0,
    ))
    history = [BackendChatHistoryItem(role="user", content="연락처는 010-1234-5678")]
    service._reset_backend_chat_resilience_for_tests()
    try:
        for question in ("파이썬이 무엇이야?", "발표 자료 구성법을 알려줘"):
            result = await service.generate_backend_chat_response(
                BackendChatRequest(
                    question=question + " test@example.com",
                    chat_history=history,
                    character_id="nabi",
                )
            )
            assert result.answer.startswith("일반 설명이에요.")
            assert "test@example.com" not in result.answer
            assert "010-1234-5678" not in result.answer
            history.extend([
                BackendChatHistoryItem(role="user", content=question),
                BackendChatHistoryItem(role="assistant", content=result.answer),
            ])
        assert len(calls) == 2
        for call in calls:
            assert call["store"] is False
            assert call["reasoning"] == {"effort": "minimal"}
            assert "일반" in call["instructions"]
            assert "의료" in call["instructions"]
            assert "느긋한" in call["instructions"]
            assert "test@example.com" not in call["input"]
            assert "010-1234-5678" not in call["input"]
        assert "파이썬" in calls[1]["input"]
    finally:
        service._reset_backend_chat_resilience_for_tests()


@pytest.mark.asyncio
async def test_legacy_incomplete_general_answer_is_not_returned_or_retried(
    monkeypatch,
) -> None:
    calls = []

    class Responses:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                status="incomplete",
                incomplete_details=SimpleNamespace(reason="max_output_tokens"),
                usage=None,
                output_text="완료되지 않은 답변",
            )

    monkeypatch.setattr(service, "get_openai_client", lambda: SimpleNamespace(
        responses=Responses(),
    ))
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        openai_model="gpt-5", chat_openai_timeout_seconds=1.0,
    ))
    service._reset_backend_chat_resilience_for_tests()
    try:
        result = await service.generate_backend_chat_response(
            BackendChatRequest(question="파이썬이 무엇이야?")
        )
        assert len(calls) == 1
        assert "잠시 후" in result.answer
        assert "완료되지 않은 답변" not in result.answer
        stats = service.get_backend_chat_resilience_stats()
        assert stats["incomplete_responses"] == 1
        assert stats["fallbacks"] == 1
    finally:
        service._reset_backend_chat_resilience_for_tests()


if __name__ == "__main__":
    main()
