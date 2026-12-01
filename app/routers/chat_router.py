import logging

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
)

from fastapi.security import (
    HTTPAuthorizationCredentials,
)

from app.core.security import (
    security,
    verify_api_key,
)

from app.schemas.chat import (
    BackendChatRequest,
    BackendChatResponse,
    ChatIntentResult,
    ChatRequest,
    ChatResponse,
)

from app.services.chat_intent_service import (
    classify_chat_intent,
)

from app.services.chat_orchestrator_service import (
    process_chat,
)

from app.services.llm_service import (
    generate_backend_chat_response,
)


logger = logging.getLogger(
    __name__
)


router = APIRouter(
    tags=["chat"],
)


_CHAT_TRACE_OPENAPI = {
    "parameters": [{
        "name": "X-Request-ID",
        "in": "header",
        "required": False,
        "schema": {"type": "string"},
        "description": (
            "Backend가 논리적 메시지마다 생성하는 하이픈 포함 UUIDv4. "
            "재시도에는 같은 값을 사용합니다. 대문자는 소문자로 정규화하며, "
            "누락·잘못된 형식·중복 헤더는 AI가 새 ID로 대체합니다. "
            "개인정보나 인증값을 넣지 마세요. 중복 실행 방지 기능은 아닙니다."
        ),
    }],
}
_CHAT_TRACE_RESPONSE_HEADERS = {
    "X-Request-ID": {
        "schema": {"type": "string", "format": "uuid"},
        "description": "정규화된 Backend 요청 ID 또는 AI가 생성한 UUIDv4",
    },
    "X-AutoFit-Call-ID": {
        "schema": {"type": "string", "format": "uuid"},
        "description": "AI가 각 HTTP 수신 건마다 생성하는 UUIDv4; 재시도마다 다름",
    },
}


# =========================================================
# Backend Compatibility Chat API
# =========================================================


@router.post(
    "/chat",
    response_model=BackendChatResponse,
    response_model_exclude_none=True,
    openapi_extra=_CHAT_TRACE_OPENAPI,
    responses={200: {"headers": _CHAT_TRACE_RESPONSE_HEADERS}},
)
async def backend_compatible_chat(
    request: BackendChatRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(
        security
    ),
) -> BackendChatResponse:
    """
    기존 Auto-Fit Backend와 호환되는 Chat API.

    Backend 계약:
    request:
        question
        user_info
        chat_history

    response:
        answer
        model
        usage (OpenAI가 제공한 경우)
    """

    verify_api_key(
        credentials
    )

    try:
        response = await generate_backend_chat_response(
            request
        )
        return response

    except Exception:
        # 사용자 질문 및 개인정보는 로그에 기록하지 않는다.
        logger.exception(
            "Backend-compatible chat failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Chat processing failed.",
        )


# =========================================================
# Internal / Future Chat Orchestration API
# =========================================================


@router.post(
    "/chat/orchestrate",
    response_model=ChatResponse,
    openapi_extra=_CHAT_TRACE_OPENAPI,
    responses={200: {"headers": _CHAT_TRACE_RESPONSE_HEADERS}},
)
async def orchestrate_chat(
    request: ChatRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(
        security
    ),
) -> ChatResponse:
    """
    AI Server 내부 확장형 챗봇 API.

    context/history 기반 개인화 기능을 사용할 수 있다.
    """

    verify_api_key(
        credentials
    )

    try:
        return await process_chat(
            request
        )

    except Exception:
        logger.exception(
            "Chat orchestration failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Chat processing failed.",
        )


# =========================================================
# Development Intent Test
# =========================================================


@router.post(
    "/chat/intent-test",
    response_model=ChatIntentResult,
)
async def test_chat_intent(
    request: ChatRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(
        security
    ),
) -> ChatIntentResult:
    """
    개발용 intent 분류 확인 API.
    """

    verify_api_key(
        credentials
    )

    try:
        return await classify_chat_intent(
            message=request.content,
            history=request.history,
            health_score_available=(
                request.context is not None
                and request.context.health_score is not None
            ),
            active_exercise_session_available=(
                request.context is not None
                and request.context.active_exercise_session
                is not None
            ),
        )

    except Exception:
        logger.exception(
            "Chat intent classification failed."
        )

        raise HTTPException(
            status_code=500,
            detail="Chat intent classification failed.",
        )
