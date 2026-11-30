"""Transport for structured AI endpoints, with server-only credentials.

This client has no database access and never retries generation requests.
Callers must validate endpoint-specific responses before applying any changes.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import BinaryIO
from urllib.parse import urlsplit

import httpx

from backend.app.chat_trace import ai_http_stream


class AIEndpoint(str, Enum):
    DIET = "/recommend/diet"
    REPLACE_MEAL = "/recommend/diet/replace-meal"
    RECIPE = "/recommend/diet/recipe"
    CHAT = "/chat/orchestrate"
    HEALTH = "/health-analysis"
    DIET_REFRESH = "/health-analysis/diet-refresh"
    EXERCISE = "/recommend/exercise"
    EXERCISE_ANALYSIS = "/analyze/exercise-session"
    FOOD_SHOT_RECALCULATE = "/food-analysis/recalculate"


class PostureEndpoint(str, Enum):
    CAPABILITIES = "/posture-analysis/capabilities"
    ANALYZE = "/posture-analysis/analyze"


@dataclass(frozen=True)
class AIServerConfig:
    base_url: str
    api_key: str = field(repr=False)

    def __post_init__(self) -> None:
        parsed = urlsplit(self.base_url)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError("AI_SERVER_BASE_URL has an invalid port") from None
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
                or any(char.isspace() for char in self.base_url)
                or "?" in self.base_url or "#" in self.base_url or port == 0):
            raise ValueError("AI_SERVER_BASE_URL must be a trusted HTTPS origin")
        if (len(self.api_key) < 32 or not self.api_key.isascii()
                or any(not 33 <= ord(char) <= 126 for char in self.api_key)):
            raise ValueError("AI_SERVER_API_KEY must contain 32+ printable non-space ASCII characters")


def get_ai_server_config() -> AIServerConfig | None:
    enabled = os.getenv("AI_SERVER_ENABLED", "false")
    if enabled not in {"true", "false"}:
        raise ValueError("AI_SERVER_ENABLED must be true or false")
    if enabled == "false":
        return None
    return AIServerConfig(
        os.getenv("AI_SERVER_BASE_URL", ""), os.getenv("AI_SERVER_API_KEY", "")
    )


class AIServerError(RuntimeError):
    """Safe internal error: never includes response bodies, credentials or input."""

    def __init__(
        self, code: str, upstream_status: int | None = None,
        retry_after: int | None = None,
    ):
        super().__init__(code)
        self.code = code
        self.upstream_status = upstream_status
        self.retry_after = retry_after


HTTP_TIMEOUT_SECONDS = 60
WALL_TIMEOUT_SECONDS = 65
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_POSTURE_ERROR_BYTES = 4096
POSTURE_HTTP_TIMEOUT_SECONDS = 180
POSTURE_WALL_TIMEOUT_SECONDS = 185
POSTURE_ERROR_CODES = {
    422: frozenset({
        "UNSUPPORTED_EXERCISE", "CAMERA_VIEW_NOT_SUPPORTED",
        "EXPERIMENTAL_EXERCISE_DISABLED", "ANALYSIS_SIDE_INVALID",
        "ANALYSIS_SIDE_NOT_ALLOWED", "ANALYSIS_SIDE_REQUIRED",
        "EXERCISE_KEY_REQUIRED", "EXERCISE_ASSET_MISMATCH",
        "EMPTY_VIDEO", "VIDEO_FILE_TOO_LARGE", "UNSUPPORTED_VIDEO_TYPE",
        "VIDEO_DECODE_FAILED", "VIDEO_METADATA_INVALID", "VIDEO_TOO_SHORT",
        "VIDEO_TOO_LONG", "INSUFFICIENT_FRAMES", "POSE_NOT_DETECTED",
        "POSE_COVERAGE_LOW", "MOTION_NOT_COMPLETED", "PLANK_HOLD_TOO_SHORT",
        "TOO_MANY_REPETITIONS", "ANGLE_CALCULATION_FAILED",
    }),
    503: frozenset({"MODEL_UNAVAILABLE"}),
    500: frozenset({"INTERNAL_ERROR"}),
}


def _invalid_constant(value: str):
    raise ValueError("Non-finite JSON number")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite JSON number")
    return result


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


async def _posture_failure_code(response: httpx.Response) -> str | None:
    """Read only a bounded, known code; never keep upstream error prose."""
    allowed = POSTURE_ERROR_CODES.get(response.status_code)
    if allowed is None:
        return None
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > MAX_POSTURE_ERROR_BYTES:
            return None
        data.extend(chunk)
    try:
        payload = json.loads(data, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
        return None
    code = payload["error"].get("code")
    return code if isinstance(code, str) and code in allowed else None


class AIServerClient:
    def __init__(self, config: AIServerConfig, *, transport=None):
        self.config = config
        self._transport = transport

    async def post(self, endpoint: AIEndpoint, payload: dict) -> dict:
        if not isinstance(endpoint, AIEndpoint):
            raise ValueError("Use an explicitly supported AIEndpoint")
        if not isinstance(payload, dict):
            raise ValueError("AI request must be a JSON object")
        # Serialize before opening a connection; reject NaN/Infinity in input.
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return await self._request_json(
            "POST", endpoint.value,
            headers={"Content-Type": "application/json"}, content=body,
        )

    async def posture_capabilities(self) -> dict:
        return await self._request_json("GET", PostureEndpoint.CAPABILITIES.value)

    async def analyze_food_image(self, image: bytes, content_type: str) -> dict:
        if not image or content_type not in {"image/jpeg", "image/png", "image/webp"}:
            raise ValueError("Unsupported food image")
        return await self._request_json(
            "POST", "/food-analysis/analyze",
            files={"image": ("food-image", image, content_type)},
        )

    async def analyze_posture_video(
        self, *, video: BinaryIO, content_type: str, filename: str,
        posture_analysis_job_id: str, exercise_key: str | None,
        exercise_code: str, camera_view: str, analysis_side: str | None = None,
    ) -> dict:
        if exercise_key is None and (exercise_code, camera_view) != ("squat", "side"):
            raise ValueError("exercise_key is required outside legacy side squat")
        fields = {
            "posture_analysis_job_id": posture_analysis_job_id,
            "exercise_code": exercise_code,
            "camera_view": camera_view,
        }
        if exercise_key is not None:
            fields["exercise_key"] = exercise_key
        if analysis_side is not None:
            fields["analysis_side"] = analysis_side
        return await self._request_json(
            "POST", PostureEndpoint.ANALYZE.value,
            data=fields, files={"video": (filename, video, content_type)},
            http_timeout=POSTURE_HTTP_TIMEOUT_SECONDS,
            wall_timeout=POSTURE_WALL_TIMEOUT_SECONDS,
        )

    async def _request_json(
        self, method: str, path: str, *, headers: dict[str, str] | None = None,
        content: bytes | None = None, data: dict[str, str] | None = None,
        files: dict | None = None, http_timeout: float | None = None,
        wall_timeout: float | None = None,
    ) -> dict:
        try:
            async with asyncio.timeout(wall_timeout or WALL_TIMEOUT_SECONDS):
                # Never borrow the Supabase client: it can carry privileged headers.
                async with httpx.AsyncClient(
                    timeout=http_timeout or HTTP_TIMEOUT_SECONDS, follow_redirects=False,
                    trust_env=False, transport=self._transport,
                ) as client:
                    async with ai_http_stream(
                        client, method, self.config.base_url.rstrip("/") + path,
                        headers={
                            "Authorization": f"Bearer {self.config.api_key}",
                            "Accept": "application/json",
                            **(headers or {}),
                        }, content=content, data=data, files=files,
                    ) as response:
                        if response.status_code != 200:
                            code = {
                                401: "AI_AUTH_FAILED", 413: "AI_IMAGE_TOO_LARGE",
                                415: "AI_UNSUPPORTED_IMAGE", 422: "AI_INPUT_REJECTED",
                                500: "AI_INTERNAL_ERROR", 503: "AI_UNAVAILABLE",
                            }.get(response.status_code, "AI_HTTP_ERROR")
                            if path == PostureEndpoint.ANALYZE.value:
                                code = await _posture_failure_code(response) or code
                            retry_header = response.headers.get("retry-after", "")
                            retry_after = (int(retry_header) if retry_header.isascii()
                                           and retry_header.isdecimal()
                                           and len(retry_header) <= 4 else None)
                            if retry_after is not None and not 1 <= retry_after <= 3600:
                                retry_after = None
                            raise AIServerError(code, response.status_code, retry_after)
                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(data) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise AIServerError("AI_RESPONSE_TOO_LARGE")
                            data.extend(chunk)
                        result = json.loads(
                            data, parse_constant=_invalid_constant,
                            parse_float=_finite_float,
                            object_pairs_hook=_unique_object,
                        )
                        if not isinstance(result, dict):
                            raise AIServerError("AI_INVALID_RESPONSE")
                        return result
        except (httpx.TimeoutException, TimeoutError):
            raise AIServerError("AI_TIMEOUT") from None
        except httpx.HTTPError:
            raise AIServerError("AI_CONNECTION_ERROR") from None
        except (ValueError, RecursionError):
            raise AIServerError("AI_INVALID_RESPONSE") from None
