from __future__ import annotations

import os
import asyncio
import hashlib
import logging
import re
import secrets
from collections import defaultdict
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import partial
from math import ceil
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.app.chat_health_scores import (
    build_score_answer,
    fetch_assessment_items,
    fetch_scores,
)
from backend.app.chat_answers import answer_question
from backend.app.chat_exercise_info import load_exercise_types
from backend.app.chat_model import get_model_config, request_model
from backend.app.chat_records import answer_records
from backend.app.chat_storage import CHAT_FIELDS, MESSAGE_FIELDS, ChatStore, fail as chat_fail, project
from backend.app.chat_running import answer_running_course, search_running_courses
from backend.app.chat_service import ServiceQuery
from backend.app.chat_persona import ChatCharacterId
from backend.app.chat_rate_limit import ChatRateLimiter
from backend.app.chat_trace import chat_trace_scope
from backend.app.exercise_chat import (
    InvalidExerciseChatResponse,
    answer_from_exercise_response,
    fallback_stop_response,
    should_route_exercise_message,
    unavailable_exercise_answer,
    validate_exercise_response,
)
from backend.app.exercise_chat_service import (
    ITEM_FIELDS, SESSION_FIELDS, ExerciseChatStore, call_exercise_orchestrator,
)
from backend.app.http_client import client_scope, get_with_pgrst303_retry, retry_pgrst303_scope, SharedHttpClientMiddleware
from backend.app.diet_timing import DietTimingMiddleware, timed_http_client
from backend.app.diet_nutrition_profile import (
    build_nutrition_profile, completed_age_years, is_adult_birth_date,
    is_supported_diet_birth_date,
)
from backend.app.diet_health_context import (
    fetch_diet_metric_statuses, fetch_latest_diet_measurements,
)
from backend.app.diet_recipe import daily_recipe_request, daily_source_fingerprint, has_unavailable_recipe, snapshot_fields
from backend.app.saved_diet_allergy import meal_safety, recipe_conflicts, recipe_ingredients_complete
from backend.app.diet_ai import (
    DietAIUnavailable,
    conflicts_allergy,
    find_used_inventory_items,
    find_used_inventory_names,
    generate_ai_meals,
    generate_regenerated_meal,
    mix_meals,
    select_ai_slots,
    apply_inventory_to_ai_meals,
    food_matches_inventory as food_matches_inventory,
)
from backend.app.ai_server import AIEndpoint, AIServerClient, AIServerError, get_ai_server_config
from backend.app.exercise_ai import ExerciseAIError, build_plan as build_ai_exercise_plan, build_request as build_ai_exercise_request, gif_url_for_exercise
from backend.app.exercise_gifs import private_gif_urls
from backend.app.exercise_guides import (
    ExerciseGuideError, select_exercise_guide, select_exercise_guide_for_gif,
    voice_guide_source_available,
)
from backend.app.exercise_analysis_ai import analysis_input_hash, build_analysis_input, build_public_analysis
from backend.app.food_image_generation import (
    generate_missing_menu_images,
    get_food_image_settings,
)
from backend.app.food_shots import create_food_shots_router
from backend.app.home import HomeResponse, build_home_response
from backend.app.health_documents import create_health_documents_router, purge_pending_health_document_sources
from backend.app.health_assessment_generation import (
    generate_confirmed_health_assessment, refresh_deferred_health_assessments,
    weekly_diet_score_context,
)
from backend.app.account_deletion import create_account_deletion_router
from backend.app.community import create_community_router
from backend.app.user_settings import (
    UserSettingsStore, create_diet_preferences_router, create_user_settings_router,
)
from backend.app.health_report import create_health_report_router
from backend.app.habit_tier import create_habit_tier_router
from backend.app.analysis_popups import create_analysis_popups_router
from backend.app.analysis_summary import create_analysis_summary_router
from backend.app.posture_analysis import create_posture_analysis_router
from backend.app.posture_workflow import posture_cleanup_loop
from backend.app.saved_workout_routines import create_saved_workout_router
from backend.app.running_sessions import create_running_sessions_router
from backend.app.weekly_diet import (
    call_ai, create_weekly_diet_router, get_weekly_ai_client, validate_recipe_reply,
)
from backend.app.weekly_diet_feedback import create_weekly_feedback_router
from backend.app.diet_rebalance import create_diet_rebalance_router
from backend.app.diet_rebalance_preview import create_weekly_rebalance_router
from backend.app.weekly_diet_store import WeeklyDietStore
from backend.app.weekly_recipe_contract import RecipeReply
from backend.app.running import create_running_router
from backend.app.meal_photos import attach_photos, create_meal_photos_router
from backend.app.security import (
    BlockedPathMiddleware,
    RequestBodyLimitMiddleware,
    SecurityHeadersMiddleware,
    environment_flag,
    parse_allowed_hosts,
    parse_request_body_limit,
)


KST = ZoneInfo("Asia/Seoul")
logger = logging.getLogger("uvicorn.error")
CHAT_REQUEST_TIMEOUT_SECONDS = 70
EXERCISE_ANALYSIS_LOCKS: dict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
DIET_GENERATION_LOCKS: dict[tuple[str, date], asyncio.Lock] = defaultdict(asyncio.Lock)
DUMMY_FOOD_NAME_PREFIX = re.compile(r"^\[DUMMY[^\]]*\]\s*", re.IGNORECASE)
FOOD_NAME_PARENTHETICAL = re.compile(r"\s*(?:\([^()]*\)|（[^（）]*）)")


def without_parenthetical_details(value: str) -> str:
    display_value = value.strip()
    previous_value = None
    while display_value != previous_value:
        previous_value = display_value
        display_value = FOOD_NAME_PARENTHETICAL.sub("", display_value)
    return " ".join(display_value.split())


def normalize_recommended_foods(
    foods: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Preserve full food names and add a parenthetical-free display name."""
    normalized: list[dict[str, Any]] = []
    for food in foods:
        item = food.copy()
        food_name = item.get("food_name")
        if isinstance(food_name, str):
            normalized_name = DUMMY_FOOD_NAME_PREFIX.sub("", food_name).strip()
            if normalized_name:
                item["food_name"] = normalized_name
                display_name = without_parenthetical_details(normalized_name)
                item["display_name"] = display_name or normalized_name
        unit = item.get("unit")
        if isinstance(unit, str):
            display_unit = without_parenthetical_details(unit)
            item["display_unit"] = display_unit or unit.strip()
        quantity = item.get("quantity")
        if quantity is not None:
            item["quantity"] = int(
                Decimal(str(quantity)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
        normalized.append(item)
    return normalized


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_publishable_key: str
    supabase_service_role_key: str
    frontend_origin: str


def get_settings() -> Settings:
    values = {
        "supabase_url": os.getenv("SUPABASE_URL", "").rstrip("/"),
        "supabase_publishable_key": os.getenv("SUPABASE_PUBLISHABLE_KEY", ""),
        "supabase_service_role_key": os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""),
        "frontend_origin": os.getenv("FRONTEND_ORIGIN", "http://localhost:3000"),
    }
    missing = [name.upper() for name, value in values.items() if not value]
    if missing:
        raise RuntimeError(f"Missing environment variables: {', '.join(missing)}")
    return Settings(**values)


class RoundtripRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=200)


class HealthScorePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["latest", "change"] = "latest"
    explain: bool = False


class ChatAnswerPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=500)

    @field_validator("content", mode="before")
    @classmethod
    def trim_content(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ChatMessageRequest(ChatAnswerPreviewRequest):
    client_message_id: UUID


class ExercisePendingDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: UUID


class CreateChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("title", mode="before")
    @classmethod
    def trim_title(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class UpdateChatRequest(CreateChatRequest):
    status: Literal["active", "archived"] | None = None

    @model_validator(mode="after")
    def require_update(self):
        if not self.model_fields_set or ("status" in self.model_fields_set and self.status is None):
            raise ValueError("Provide a title or valid status")
        return self


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=50)
    nickname: str | None = Field(default=None, max_length=30)
    bio: str | None = Field(default=None, max_length=50)
    birth_date: date | None = None
    gender: Literal["male", "female", "other"] | None = None
    height_cm: Decimal | None = Field(default=None, ge=100, le=250, max_digits=5, decimal_places=2)
    weight_kg: Decimal | None = Field(default=None, ge=20, le=500, max_digits=5, decimal_places=2)
    target_weight: Decimal | None = Field(default=None, ge=20, le=500)
    activity_level: Literal[
        "sedentary", "light", "moderate", "active", "very_active"
    ] | None = None

    @field_validator("name", "nickname", "bio", mode="before")
    @classmethod
    def trim_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("birth_date")
    @classmethod
    def reject_future_birth_date(cls, value: date | None) -> date | None:
        if value is not None and completed_age_years(value) < 19:
            raise ValueError("birth_date must indicate age 19 or older in Asia/Seoul")
        return value

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "ProfileUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one profile field is required")
        return self


class AllergySelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allergy_type_ids: list[UUID] = Field(default_factory=list, max_length=12)
    custom_names: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("allergy_type_ids")
    @classmethod
    def deduplicate_type_ids(cls, values: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(values))

    @field_validator("custom_names")
    @classmethod
    def normalize_custom_names(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            name = value.strip()
            if not 1 <= len(name) <= 50:
                raise ValueError("Custom allergy names must be between 1 and 50 characters")
            key = name.casefold()
            if key not in seen:
                normalized.append(name)
                seen.add(key)
        return normalized


class CompleteOnboardingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OnboardingStatusResponse(BaseModel):
    completed: bool


class ExercisePreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_type: Literal[
        "weight_loss",
        "muscle_gain",
        "endurance",
        "maintenance",
        "rehabilitation",
        "other",
    ]
    experience_level: Literal["beginner", "intermediate", "advanced"]
    custom_goal: str | None = Field(default=None, max_length=200)

    @field_validator("custom_goal")
    @classmethod
    def normalize_custom_goal(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @model_validator(mode="after")
    def validate_custom_goal(self) -> "ExercisePreferencesRequest":
        if self.goal_type == "other" and self.custom_goal is None:
            raise ValueError("custom_goal is required for other goals")
        if self.goal_type != "other":
            self.custom_goal = None
        return self


class ExerciseRecommendationContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available_minutes: int = Field(ge=5, le=200)
    location: Literal["gym", "home", "outdoor", "other"]
    available_equipment: list[
        Literal["machine", "band", "dumbbell", "mat", "other"]
    ] = Field(default_factory=list, max_length=5)
    condition_level: Literal["좋음", "보통", "피곤해요", "안 좋아요"]
    discomfort_areas: list[str] = Field(default_factory=list, max_length=1)
    condition_note: str | None = Field(default=None, max_length=500)

    @field_validator("available_equipment")
    @classmethod
    def deduplicate_equipment(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))

    @field_validator("condition_level", mode="before")
    @classmethod
    def trim_condition_level(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("condition_note", mode="before")
    @classmethod
    def normalize_condition_note(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @field_validator("discomfort_areas", mode="before")
    @classmethod
    def normalize_discomfort_areas(cls, values: Any) -> Any:
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            return values
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            area = value.strip()
            if not 1 <= len(area) <= 50:
                raise ValueError("Discomfort areas must be between 1 and 50 characters")
            key = area.casefold()
            if key not in seen:
                normalized.append(area)
                seen.add(key)
        return normalized


class GenerateExerciseRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartExerciseSessionRequest(BaseModel):
    plan_session_id: UUID | None = None
    model_config = ConfigDict(extra="forbid")


class ExerciseItemResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    completed: bool
    skipped: bool
    duration_minutes: int | None = Field(default=None, ge=0, le=300)
    completed_sets: int | None = Field(default=None, ge=0, le=100)
    performed_repetitions: int | None = Field(default=None, ge=0, le=10000)
    performed_weight_kg: Decimal | None = Field(default=None, ge=0, le=1000)
    note: str | None = Field(default=None, max_length=500)
    skip_reason: str | None = Field(default=None, max_length=200)

    @field_validator("note", "skip_reason", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def validate_result_state(self) -> "ExerciseItemResultRequest":
        if self.completed == self.skipped:
            raise ValueError("Exactly one of completed or skipped must be true")
        if self.skipped and not self.skip_reason:
            raise ValueError("skip_reason is required when skipped is true")
        return self


class CompleteExerciseSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExerciseDiscomfortRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exercise_item_id: UUID | None = None
    symptom_type: Literal["pain", "fatigue", "dizziness", "breathing", "other"]
    severity: int | None = Field(default=None, ge=0, le=10)
    body_areas: list[str] = Field(default_factory=list, max_length=10)
    detail: str | None = Field(default=None, max_length=500)
    action_taken: Literal["adjust", "stop", "continue"]

    @field_validator("body_areas")
    @classmethod
    def normalize_body_areas(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            area = value.strip()
            if not 1 <= len(area) <= 50:
                raise ValueError("Body areas must be between 1 and 50 characters")
            key = area.casefold()
            if key not in seen:
                normalized.append(area)
                seen.add(key)
        return normalized

    @field_validator("detail", mode="before")
    @classmethod
    def normalize_detail(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None


class ExerciseSessionFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    perceived_difficulty: int = Field(ge=1, le=5)
    post_condition: Literal["very_bad", "bad", "normal", "good", "very_good"]
    uncomfortable_areas: list[str] = Field(default_factory=list, max_length=10)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("uncomfortable_areas")
    @classmethod
    def normalize_uncomfortable_areas(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        seen: set[str] = set()
        for value in values:
            area = value.strip()
            if not 1 <= len(area) <= 50:
                raise ValueError("Uncomfortable areas must be between 1 and 50 characters")
            key = area.casefold()
            if key not in seen:
                normalized.append(area)
                seen.add(key)
        return normalized

    @field_validator("note", mode="before")
    @classmethod
    def normalize_feedback_note(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None


class ExerciseGoalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal_type: Literal[
        "weight_loss",
        "muscle_gain",
        "endurance",
        "maintenance",
        "rehabilitation",
    ]
    weekly_frequency: int = Field(ge=1, le=7)
    weekly_duration_minutes: int = Field(ge=1, le=10080)
    goal_period_weeks: int = Field(ge=1, le=260)
    starts_on: date = Field(default_factory=date.today)


class FoodInventoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    quantity: Decimal | None = Field(default=None, ge=0, le=100000)
    unit: str | None = Field(default=None, max_length=20)
    purchased_on: date | None = None
    expires_on: date | None = None

    @field_validator("name", "unit", mode="before")
    @classmethod
    def normalize_inventory_text(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def validate_inventory_dates(self) -> "FoodInventoryCreateRequest":
        if self.purchased_on and self.expires_on and self.expires_on < self.purchased_on:
            raise ValueError("expires_on cannot be before purchased_on")
        return self


class FoodInventoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    quantity: Decimal | None = Field(default=None, ge=0, le=100000)
    unit: str | None = Field(default=None, max_length=20)
    purchased_on: date | None = None
    expires_on: date | None = None

    @field_validator("name", "unit", mode="before")
    @classmethod
    def normalize_inventory_text(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        return normalized or None

    @model_validator(mode="after")
    def validate_inventory_update(self) -> "FoodInventoryUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("At least one inventory field is required")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        if self.purchased_on and self.expires_on and self.expires_on < self.purchased_on:
            raise ValueError("expires_on cannot be before purchased_on")
        return self


class GenerateDietRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegenerateDietMealRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UsedInventoryIngredientResponse(BaseModel):
    user_food_inventory_id: str | None = None
    name: str
    matched_food_name: str
    quantity: float | None = None
    unit: str | None = None
    planned_quantity: float | None = None
    planned_unit: str | None = None
    inventory_covers_planned_quantity: bool | None = None


class RegenerateDietMealResponse(BaseModel):
    ok: Literal[True]
    generator: Literal["ai_v1"]
    meal: dict[str, Any]
    used_ingredients: list[UsedInventoryIngredientResponse]


class MealLogItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    food_name: str = Field(min_length=1, max_length=100)
    quantity: Decimal = Field(gt=0, le=100000)
    unit: str = Field(min_length=1, max_length=20)
    calories: Decimal | None = Field(default=None, ge=0, le=100000)
    carbohydrates: Decimal | None = Field(default=None, ge=0, le=10000)
    protein: Decimal | None = Field(default=None, ge=0, le=10000)
    fat: Decimal | None = Field(default=None, ge=0, le=10000)

    @field_validator("food_name", "unit", mode="before")
    @classmethod
    def normalize_meal_item_text(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class DietMealFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback_type: Literal["eaten", "different_food", "skipped"]
    eaten_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    actual_items: list[MealLogItemRequest] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def require_actual_items_for_changed_meal(self) -> "DietMealFeedbackRequest":
        if self.feedback_type == "different_food" and not self.actual_items:
            raise ValueError("actual_items are required for different_food")
        if self.feedback_type != "different_food" and self.actual_items:
            raise ValueError("actual_items are only allowed for different_food")
        return self


class DietMealFeedbackUpdateRequest(DietMealFeedbackRequest):
    # Omission preserves the original consumption time on PATCH.
    eaten_at: datetime | None = None


class AuthenticatedUser(BaseModel):
    id: str
    email: str | None = None


class HealthScoreHistoryItem(BaseModel):
    health_assessment_id: UUID | None
    assessed_at: datetime
    measured_on: date
    score: float


class NutritionMetric(BaseModel):
    consumed: float
    target: float | None
    unit: Literal["kcal", "g"]


class NutritionSummary(BaseModel):
    date: date
    has_recommendation: bool
    has_unknown_items: bool
    recorded_meal_count: int = Field(ge=0)
    calories: NutritionMetric
    carbohydrates: NutritionMetric
    protein: NutritionMetric
    fat: NutritionMetric


class DailyNutritionSummaryResponse(BaseModel):
    summary: NutritionSummary


class WeeklyNutritionSummaryResponse(BaseModel):
    days: list[NutritionSummary] = Field(min_length=7, max_length=7)


async def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    settings: Settings = Depends(get_settings),
    request: Request = None,
) -> AuthenticatedUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token is required",
        )

    token = authorization.removeprefix("Bearer ").strip()
    headers = {
        "apikey": settings.supabase_publishable_key,
        "Authorization": f"Bearer {token}",
    }

    shared_client = getattr(request.app.state, "supabase_http_client", None) if request else None
    async with timed_http_client("auth", shared_client) as client:
        response = await client.get(
            f"{settings.supabase_url}/auth/v1/user",
            headers=headers,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Supabase session",
        )

    payload = response.json()
    return AuthenticatedUser(id=payload["id"], email=payload.get("email"))


def service_headers(settings: Settings, *, return_representation: bool = False) -> dict[str, str]:
    key = settings.supabase_service_role_key
    headers = {"apikey": key}
    if not key.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {key}"
    if return_representation:
        headers["Prefer"] = "return=representation"
    return headers


async def fetch_profile(
    user_id: str, settings: Settings, client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    params = {
        "select": (
            "user_id,name,nickname,bio,birth_date,gender,height_cm,weight_kg,target_weight,"
            "activity_level,onboarding_completed_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "limit": "1",
    }

    async with client_scope(client) as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/profiles",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase profile query failed",
        )

    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile was not created for this user",
        )
    return rows[0]


async def require_adult_diet_profile(user_id: str, settings: Settings) -> None:
    """Check persisted age before any paid or persistent diet generation."""
    profile = await fetch_profile(user_id, settings)
    if not is_adult_birth_date(profile.get("birth_date")):
        raise HTTPException(status_code=403, detail={
            "code": "DIET_ADULT_ONLY",
            "message": "만 19세 이상만 식단 추천을 생성하거나 다시 추천할 수 있습니다.",
        })
    if not is_supported_diet_birth_date(profile.get("birth_date")):
        raise HTTPException(status_code=422, detail={
            "code": "DIET_AGE_UNSUPPORTED",
            "message": "현재 식단 추천은 만 120세 이하까지 지원합니다.",
        })


async def update_profile(
    user_id: str,
    updates: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    params = {
        "select": (
            "user_id,name,nickname,bio,birth_date,gender,height_cm,weight_kg,target_weight,"
            "activity_level,onboarding_completed_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
    }

    async with client_scope() as client:
        response = await client.patch(
            f"{settings.supabase_url}/rest/v1/profiles",
            headers=service_headers(settings, return_representation=True),
            params=params,
            json=updates,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase profile update failed",
        )

    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile was not found for this user",
        )
    return rows[0]


async def fetch_allergy_catalog(settings: Settings) -> list[dict[str, Any]]:
    params = {
        "select": "allergy_type_id,name,description",
        "is_active": "eq.true",
        "order": "name.asc",
    }
    async with client_scope() as client:
        response = await get_with_pgrst303_retry(
            client,
            f"{settings.supabase_url}/rest/v1/allergy_types",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase allergy catalog query failed",
        )
    return response.json()


async def fetch_user_allergies(
    user_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    params = {
        "select": "user_allergy_id,allergy_type_id,custom_name,created_at",
        "user_id": f"eq.{user_id}",
        "order": "created_at.asc",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/user_allergies",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase user allergy query failed",
        )
    return response.json()


async def replace_user_allergies(
    user_id: str,
    selection: AllergySelectionRequest,
    settings: Settings,
) -> list[dict[str, Any]]:
    payload = {
        "p_user_id": user_id,
        "p_allergy_type_ids": [str(value) for value in selection.allergy_type_ids],
        "p_custom_names": selection.custom_names,
    }
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/replace_user_allergies",
            headers=service_headers(settings),
            json=payload,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY
            if response.status_code == status.HTTP_400_BAD_REQUEST
            else status.HTTP_502_BAD_GATEWAY,
            detail="Supabase allergy update failed",
        )
    return response.json()


async def fetch_exercise_preferences(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "user_exercise_profile_id,user_id,goal_type,experience_level,custom_goal,"
            "created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "limit": "1",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/user_exercise_profiles",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise preference query failed",
        )
    rows = response.json()
    return rows[0] if rows else None


async def upsert_exercise_preferences(
    user_id: str,
    preferences: ExercisePreferencesRequest,
    settings: Settings,
) -> dict[str, Any]:
    headers = service_headers(settings)
    headers["Prefer"] = "resolution=merge-duplicates,return=representation"
    params = {
        "on_conflict": "user_id",
        "select": (
            "user_exercise_profile_id,user_id,goal_type,experience_level,custom_goal,"
            "created_at,updated_at"
        ),
    }
    payload = {"user_id": user_id, **preferences.model_dump()}
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/user_exercise_profiles",
            headers=headers,
            params=params,
            json=payload,
        )

    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise preference update failed",
        )
    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise preference update returned no data",
        )
    return rows[0]


async def fetch_latest_exercise_context(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "exercise_recommendation_context_id,exercise_recommendation_id,user_id,"
            "available_minutes,location,available_equipment,condition_level,"
            "discomfort_areas,condition_note,created_at"
        ),
        "user_id": f"eq.{user_id}",
        "order": "created_at.desc",
        "limit": "1",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_recommendation_contexts",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise context query failed",
        )
    rows = response.json()
    return rows[0] if rows else None


async def create_exercise_context(
    user_id: str,
    context: ExerciseRecommendationContextRequest,
    settings: Settings,
) -> dict[str, Any]:
    params = {
        "select": (
            "exercise_recommendation_context_id,exercise_recommendation_id,user_id,"
            "available_minutes,location,available_equipment,condition_level,"
            "discomfort_areas,condition_note,created_at"
        ),
    }
    payload = {"user_id": user_id, **context.model_dump()}
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/exercise_recommendation_contexts",
            headers=service_headers(settings, return_representation=True),
            params=params,
            json=payload,
        )

    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise context creation failed",
        )
    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise context creation returned no data",
        )
    return rows[0]


async def fetch_latest_unlinked_exercise_context(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "exercise_recommendation_context_id,exercise_recommendation_id,user_id,"
            "available_minutes,location,available_equipment,condition_level,"
            "discomfort_areas,condition_note,created_at"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_recommendation_id": "is.null",
        "order": "created_at.desc",
        "limit": "1",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_recommendation_contexts",
            headers=service_headers(settings),
            params=params,
        )

    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise context query failed",
        )
    rows = response.json()
    return rows[0] if rows else None




async def create_exercise_recommendation(
    user_id: str,
    context_id: str,
    plan: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    payload = {
        "p_user_id": user_id,
        "p_context_id": context_id,
        "p_recommendation": plan["recommendation"],
        "p_items": plan["items"],
    }
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/create_exercise_recommendation",
            headers=service_headers(settings),
            json=payload,
        )

    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise recommendation creation failed",
        )
    return response.json()


async def attach_exercise_gif_urls(
    result: dict[str, Any], context: dict[str, Any], profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach fresh private links, or use the legacy public asset configuration."""
    items = result.get("items") or []
    base_url = os.getenv("EXERCISE_GIF_BASE_URL", "").strip()
    private_bucket = os.getenv("EXERCISE_GIF_BUCKET", "").strip()
    gender = (profile or {}).get("gender")
    if not (private_bucket or base_url) or gender not in {"male", "female"}:
        for item in items:
            item["demo_gif_url"] = None
        attach_exercise_voice_guides(items, context.get("location", ""), gender)
        return result

    if private_bucket:
        try:
            urls = private_gif_urls(
                {item["exercise_key"] for item in items if item.get("exercise_key")},
                context.get("location", ""), gender,
            )
        except ExerciseAIError:
            raise HTTPException(503, detail={"code": "EXERCISE_GIF_CONFIGURATION_ERROR"}) from None
        for item in items:
            item["demo_gif_url"] = urls.get(item.get("exercise_key"))
        attach_exercise_voice_guides(items, context.get("location", ""), gender)
        return result

    urls: dict[str, str | None] = {}
    try:
        for item in items:
            key = item.get("exercise_key")
            if key and key not in urls:
                urls[key] = gif_url_for_exercise(key, context["location"], gender, base_url)
    except ExerciseAIError:
        raise HTTPException(503, detail={"code": "EXERCISE_GIF_CONFIGURATION_ERROR"}) from None

    async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
        for url in set(url for url in urls.values() if url):
            try:
                response = await client.head(url)
                if response.status_code != 200:
                    urls = {key: None if value == url else value for key, value in urls.items()}
            except httpx.HTTPError:
                urls = {key: None if value == url else value for key, value in urls.items()}
    for item in items:
        item["demo_gif_url"] = urls.get(item.get("exercise_key"))
    attach_exercise_voice_guides(items, context.get("location", ""), gender)
    return result


def attach_exercise_voice_guides(items: list[dict[str, Any]], location: str,
                                 gender: str | None) -> None:
    """Expose v4 text only alongside its exact selected GIF asset."""
    if not voice_guide_source_available():
        mark_voice_guides_unavailable(items)
        return
    failed = False
    for item in items:
        key = item.get("exercise_key")
        try:
            selection = (select_exercise_guide_for_gif(key, location, gender)
                         if item.get("demo_gif_url") and gender else select_exercise_guide(key, None))
        except (ExerciseGuideError, ExerciseAIError):
            failed = True
            selection = {"asset_id": None, "status": "unavailable", "guide": None}
        item["demo_asset_id"] = selection["asset_id"]
        item["voice_guide_status"] = selection["status"]
        item["voice_guide"] = selection["guide"]
    if failed:
        logger.warning("Some exercise voice assets were unavailable")


def mark_voice_guides_unavailable(items: list[Any]) -> None:
    """A broken optional guide must never turn a saved session into a failed request."""
    for item in items:
        if isinstance(item, dict):
            item.update(demo_gif_url=None, demo_asset_id=None,
                        voice_guide_status="unavailable", voice_guide=None)


async def enrich_saved_routine_items(user_id: str, settings: Settings,
                                     result: dict[str, Any], resolve_asset: bool) -> None:
    """Enrich saved items only when their source recommendation selects a GIF."""
    items = result.get("items") or []
    if not items:
        return

    def without_gif() -> None:
        for item in items:
            if isinstance(item, dict):
                item["demo_gif_url"] = None
        attach_exercise_voice_guides(items, "", None)

    try:
        if not resolve_asset:
            without_gif()
            return
        routine_id = (result.get("session") or {}).get("user_workout_routine_id")
        if not routine_id:
            without_gif()
            return
        async with client_scope() as client:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/user_workout_routines",
                headers=service_headers(settings),
                params={"select": "source_recommendation_id", "user_id": f"eq.{user_id}",
                        "user_workout_routine_id": f"eq.{routine_id}", "limit": "1"},
            )
        if not response.is_success:
            raise ValueError("Saved routine source lookup failed")
        rows = response.json()
        source_id = rows[0].get("source_recommendation_id") if isinstance(rows, list) and rows else None
        if not source_id:
            without_gif()
            return
        context, profile = await asyncio.gather(
            fetch_exercise_context_for_recommendation(user_id, source_id, settings),
            fetch_profile(user_id, settings),
        )
        if not context or not profile:
            without_gif()
            return
        await attach_exercise_gif_urls(result, context, profile)
    except Exception:
        # The RPC may already have created the session. Optional enrichment
        # must never make that successful write appear to have failed.
        logger.warning("Saved routine voice asset unavailable")
        mark_voice_guides_unavailable(items)


def exercise_ai_enabled_for_user(user_id: str) -> bool:
    """Limit pilot AI generation to authenticated users named by the server."""
    enabled = os.getenv("EXERCISE_AI_ENABLED", "false")
    if enabled not in {"true", "false"}:
        raise HTTPException(503, detail={"code": "AI_CONFIGURATION_ERROR"})

    # A present pilot variable takes precedence, including an empty value.
    # An empty or invalid list disables AI generation.
    pilot_ids = os.getenv("EXERCISE_AI_TEST_USER_IDS")
    if pilot_ids is None:
        return enabled == "true"
    try:
        allowed = {UUID(value.strip()) for value in pilot_ids.split(",") if value.strip()}
        return UUID(user_id) in allowed
    except ValueError:
        return False


def require_exercise_ai_access(user_id: str) -> None:
    if not exercise_ai_enabled_for_user(user_id):
        raise HTTPException(403, detail={
            "code": "EXERCISE_AI_NOT_ENABLED",
            "message": "현재 일부 테스트 계정에만 AI 운동 추천과 분석을 제공하고 있어요.",
        })


async def prepare_exercise_routine(
    user_id: str,
    settings: Settings,
    *,
    generate: bool,
) -> dict[str, Any]:
    profile, preferences = await asyncio.gather(
        fetch_profile(user_id, settings),
        fetch_exercise_preferences(user_id, settings),
    )
    if not preferences:
        return {"missing": ["exercise_preferences"], "generated": False, "result": None}

    context = await fetch_latest_unlinked_exercise_context(user_id, settings)
    if not context:
        return {"missing": ["recommendation_context"], "generated": False, "result": None}
    if not generate:
        return {"missing": [], "generated": False, "result": None}

    if not 5 <= context["available_minutes"] <= 200:
        raise HTTPException(
            409,
            detail={
                "code": "EXERCISE_CONTEXT_INVALID",
                "message": "Select an exercise duration between 5 and 200 minutes again",
            },
        )

    require_exercise_ai_access(user_id)
    try:
        config = get_ai_server_config()
    except ValueError:
        raise HTTPException(503, detail={"code": "AI_CONFIGURATION_ERROR"}) from None
    if config is None:
        raise HTTPException(503, detail={"code": "AI_DISABLED"})
    try:
        ai_request = build_ai_exercise_request(preferences, context)
    except ExerciseAIError:
        raise HTTPException(409, detail={"code": "EXERCISE_CONTEXT_INVALID"}) from None
    try:
        ai_response = await AIServerClient(config).post(
            AIEndpoint.EXERCISE, ai_request
        )
    except AIServerError as exc:
        error_status = 503 if exc.code in {
            "AI_UNAVAILABLE", "AI_TIMEOUT", "AI_CONNECTION_ERROR"
        } else 502
        raise HTTPException(error_status, detail={"code": exc.code}) from None
    try:
        plan = build_ai_exercise_plan(
            ai_response, preferences, context, datetime.now(KST).date().isoformat()
        )
    except ExerciseAIError as exc:
        logger.warning("Exercise AI plan rejected reason=%s", ",".join(exc.reason_codes))
        raise HTTPException(502, detail={"code": "AI_EXERCISE_INVALID_RESPONSE"}) from None
    gif_preview = await attach_exercise_gif_urls(
        {"items": [item.copy() for item in plan["items"]]}, context, profile,
    )
    gif_fields = {
        item["exercise_key"]: {
            name: item[name] for name in ("demo_gif_url", "demo_asset_id",
                                         "voice_guide_status", "voice_guide")
        } for item in gif_preview["items"]
    }
    result = await create_exercise_recommendation(
        user_id,
        context["exercise_recommendation_context_id"],
        plan,
        settings,
    )
    for item in result.get("items") or []:
        item.update(gif_fields.get(item.get("exercise_key"), {
            "demo_gif_url": None, "demo_asset_id": None,
            "voice_guide_status": "unavailable", "voice_guide": None,
        }))
    return {"missing": [], "generated": True, "generator": "auto-fit-ai", "result": result}


async def fetch_latest_exercise_recommendation(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    recommendation_params = {
        "select": (
            "exercise_recommendation_id,user_id,recommendation_date,goal,"
            "total_duration_minutes,intensity,recommendation_summary,ai_reason,"
            "generator,catalog_version,status,created_at"
        ),
        "user_id": f"eq.{user_id}",
        "generator": "eq.auto-fit-ai",
        "order": "recommendation_date.desc,created_at.desc",
        "limit": "1",
    }
    async with client_scope() as client:
        recommendation_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_recommendations",
            headers=service_headers(settings),
            params=recommendation_params,
        )

    if recommendation_response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise recommendation query failed",
        )
    recommendations = recommendation_response.json()
    if not recommendations:
        return None

    recommendation = recommendations[0]
    item_params = {
        "select": (
            "exercise_item_id,exercise_recommendation_id,exercise_type_id,"
            "plan_session_id,exercise_key,exercise_name,body_regions,sequence_order,"
            "duration_minutes,sets,repetitions,"
            "calories_burned,intensity,instruction,execution_type,"
            "target_duration_seconds,target_weight_kg,rest_seconds"
        ),
        "exercise_recommendation_id": f"eq.{recommendation['exercise_recommendation_id']}",
        "order": "sequence_order.asc",
    }
    async with client_scope() as client:
        item_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_items",
            headers=service_headers(settings),
            params=item_params,
        )

    if item_response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise item query failed",
        )
    plan_params = {
        "select": (
            "exercise_plan_session_id,exercise_recommendation_id,session_index,"
            "scheduled_date,name,focus,duration_minutes"
        ),
        "exercise_recommendation_id": f"eq.{recommendation['exercise_recommendation_id']}",
        "order": "session_index.asc",
    }
    async with client_scope() as client:
        plan_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_plan_sessions",
            headers=service_headers(settings),
            params=plan_params,
        )
    if not plan_response.is_success:
        raise HTTPException(502, detail="Supabase exercise plan session query failed")

    session_params = {
        "select": "plan_session_id,status,started_at",
        "user_id": f"eq.{user_id}",
        "exercise_recommendation_id": f"eq.{recommendation['exercise_recommendation_id']}",
        "order": "started_at.asc",
    }
    async with client_scope() as client:
        session_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_sessions",
            headers=service_headers(settings),
            params=session_params,
        )
    if not session_response.is_success:
        raise HTTPException(502, detail="Supabase exercise plan status query failed")
    statuses = {row["plan_session_id"]: row["status"] for row in session_response.json()
                if row.get("plan_session_id")}
    return {
        "recommendation": recommendation,
        "items": item_response.json(),
        "plan_sessions": [
            {**plan, "status": statuses.get(plan["exercise_plan_session_id"], "planned")}
            for plan in plan_response.json()
        ],
    }


async def fetch_exercise_context_for_recommendation(
    user_id: str, recommendation_id: str, settings: Settings,
) -> dict[str, Any] | None:
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_recommendation_contexts",
            headers=service_headers(settings),
            params={
                "select": (
                    "exercise_recommendation_context_id,exercise_recommendation_id,"
                    "available_minutes,location,available_equipment,condition_level,"
                    "discomfort_areas,condition_note"
                ),
                "user_id": f"eq.{user_id}",
                "exercise_recommendation_id": f"eq.{recommendation_id}",
                "limit": "1",
            },
        )
    if not response.is_success:
        raise HTTPException(502, detail="Supabase exercise context query failed")
    rows = response.json()
    return rows[0] if rows else None


async def call_exercise_session_rpc(
    name: str,
    payload: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/{name}",
            headers=service_headers(settings),
            json=payload,
        )

    if not response.is_success:
        if name == "start_exercise_plan_session":
            try:
                error = response.json()
            except ValueError:
                error = None
            if isinstance(error, dict) and error.get("message") in {
                "Another exercise session is in progress",
                "Another exercise plan session is in progress",
            }:
                raise HTTPException(409, detail={"code": "EXERCISE_SESSION_IN_PROGRESS"})
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Exercise session operation failed: {name}",
        )
    return response.json()


async def call_stop_exercise_session_rpc(
    user_id: str, session_id: str, settings: Settings,
) -> dict[str, Any]:
    try:
        async with client_scope() as client:
            response = await client.post(
                f"{settings.supabase_url}/rest/v1/rpc/stop_exercise_session",
                headers=service_headers(settings),
                json={"p_user_id": user_id, "p_session_id": session_id},
            )
    except httpx.HTTPError:
        raise HTTPException(502, detail={"code": "EXERCISE_SESSION_STOP_UNAVAILABLE"}) from None

    try:
        result = response.json()
    except ValueError:
        result = None
    if not response.is_success:
        message = result.get("message") if isinstance(result, dict) else None
        if message == "EXERCISE_SESSION_NOT_FOUND":
            raise HTTPException(404, detail={"code": message})
        if message == "EXERCISE_SESSION_NOT_STOPPABLE":
            raise HTTPException(409, detail={"code": message})
        raise HTTPException(502, detail={"code": "EXERCISE_SESSION_STOP_UNAVAILABLE"})
    session = result.get("session") if isinstance(result, dict) else None
    if not isinstance(session, dict) or session.get("status") != "stopped":
        raise HTTPException(502, detail={"code": "EXERCISE_SESSION_STOP_UNAVAILABLE"})
    return result


async def fetch_owned_exercise_session_source(
    user_id: str, session_id: str, settings: Settings,
) -> dict[str, Any]:
    try:
        async with client_scope() as client:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/exercise_sessions",
                headers=service_headers(settings),
                params={
                    "select": "exercise_session_id,user_workout_routine_id",
                    "exercise_session_id": f"eq.{session_id}",
                    "user_id": f"eq.{user_id}",
                    "limit": "1",
                },
            )
        rows = response.json() if response.is_success else None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, detail="Supabase exercise session query failed") from None
    if not response.is_success:
        raise HTTPException(502, detail="Supabase exercise session query failed")
    if not isinstance(rows, list) or not rows:
        raise HTTPException(404, detail="Exercise session not found")
    if not isinstance(rows[0], dict) or "user_workout_routine_id" not in rows[0]:
        raise HTTPException(502, detail="Invalid exercise session source response")
    return rows[0]


async def fetch_latest_exercise_session(
    user_id: str,
    settings: Settings,
    *,
    source: Literal["recommendation", "saved_routine"] = "recommendation",
) -> dict[str, Any] | None:
    session_params = {
        "select": (
            "exercise_session_id,user_id,exercise_recommendation_id,status,"
            "plan_session_id,user_workout_routine_id,saved_routine_goal,"
            "started_at,completed_at,planned_item_count,completed_item_count,"
            "skipped_item_count,total_duration_seconds,total_calories_burned,"
            "completion_rate,created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "order": "started_at.desc",
        "limit": "1",
    }
    if source == "recommendation":
        session_params["exercise_recommendation_id"] = "not.is.null"
    else:
        session_params["user_workout_routine_id"] = "not.is.null"
    async with client_scope() as client:
        session_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_sessions",
            headers=service_headers(settings),
            params=session_params,
        )
    if not session_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise session query failed",
        )
    sessions = session_response.json()
    if not sessions:
        return None

    session = sessions[0]
    log_params = {
        "select": (
            "exercise_log_id,exercise_session_id,exercise_item_id,"
            "saved_routine_session_item_id,exercise_name,"
            "performed_at,duration_minutes,calories_burned,intensity,completed,"
            "completed_sets,performed_repetitions,performed_weight_kg,skipped,"
            "skip_reason,note"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_session_id": f"eq.{session['exercise_session_id']}",
        "order": "performed_at.asc",
    }
    async with client_scope() as client:
        log_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_logs",
            headers=service_headers(settings),
            params=log_params,
        )
    if not log_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise log query failed",
        )
    result = {"session": session, "logs": log_response.json()}
    if source == "saved_routine":
        async with client_scope() as client:
            item_response = await client.get(
                f"{settings.supabase_url}/rest/v1/saved_routine_session_items",
                headers=service_headers(settings),
                params={
                    "select": (
                        "saved_routine_session_item_id,exercise_session_id,user_id,"
                        "source_routine_item_id,sequence_order,exercise_type_id,"
                        "exercise_name,exercise_key,target_duration_seconds,sets,repetitions,"
                        "target_weight_kg,rest_seconds,instruction,demo_video_url,created_at"
                    ),
                    "user_id": f"eq.{user_id}",
                    "exercise_session_id": f"eq.{session['exercise_session_id']}",
                    "order": "sequence_order.asc",
                },
            )
        if not item_response.is_success:
            raise HTTPException(502, detail="Supabase saved routine session item query failed")
        rows = item_response.json()
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            raise HTTPException(502, detail="Invalid saved routine session items")
        if any(
            not isinstance(row.get("saved_routine_session_item_id"), str)
            or not isinstance(row.get("source_routine_item_id"), str)
            or row.get("exercise_session_id") != session["exercise_session_id"]
            or (row.get("target_duration_seconds") is not None and (
                isinstance(row["target_duration_seconds"], bool)
                or not isinstance(row["target_duration_seconds"], int)
                or row["target_duration_seconds"] < 1
            ))
            for row in rows
        ):
            raise HTTPException(502, detail="Invalid saved routine session items")
        result["items"] = [
            {
                **row,
                "exercise_item_id": row["saved_routine_session_item_id"],
                "user_workout_routine_item_id": row["source_routine_item_id"],
                "execution_type": "time_based" if row.get("target_duration_seconds") is not None
                else "count_based",
                "duration_minutes": ceil(row["target_duration_seconds"] / 60)
                if row.get("target_duration_seconds") is not None else None,
                "calories_burned": 0,
            }
            for row in rows
        ]
    return result


async def fetch_exercise_discomfort_logs(
    user_id: str,
    session_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    params = {
        "select": (
            "exercise_discomfort_log_id,exercise_session_id,exercise_item_id,"
            "saved_routine_session_item_id,"
            "user_id,symptom_type,severity,body_areas,detail,action_taken,"
            "occurred_at,created_at"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_session_id": f"eq.{session_id}",
        "order": "occurred_at.desc",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_discomfort_logs",
            headers=service_headers(settings),
            params=params,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise discomfort query failed",
        )
    return response.json()


async def save_exercise_session_feedback(
    user_id: str,
    session_id: str,
    body: ExerciseSessionFeedbackRequest,
    settings: Settings,
) -> dict[str, Any]:
    return await call_exercise_session_rpc(
        "save_exercise_session_feedback",
        {
            "p_user_id": user_id,
            "p_session_id": session_id,
            "p_perceived_difficulty": body.perceived_difficulty,
            "p_post_condition": body.post_condition,
            "p_uncomfortable_areas": body.uncomfortable_areas,
            "p_note": body.note,
        },
        settings,
    )


async def fetch_exercise_session_feedback(
    user_id: str,
    session_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "exercise_session_feedback_id,exercise_session_id,user_id,"
            "perceived_difficulty,post_condition,uncomfortable_areas,note,"
            "created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_session_id": f"eq.{session_id}",
        "limit": "1",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_session_feedback",
            headers=service_headers(settings),
            params=params,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise session feedback query failed",
        )
    rows = response.json()
    return rows[0] if rows else None


async def fetch_exercise_session_result(
    user_id: str,
    session_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    session_params = {
        "select": (
            "exercise_session_id,user_id,exercise_recommendation_id,"
            "user_workout_routine_id,saved_routine_goal,status,"
            "started_at,completed_at,planned_item_count,completed_item_count,"
            "skipped_item_count,total_duration_seconds,total_calories_burned,"
            "completion_rate,created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_session_id": f"eq.{session_id}",
        "limit": "1",
    }
    log_params = {
        "select": (
            "exercise_log_id,exercise_session_id,exercise_item_id,"
            "saved_routine_session_item_id,exercise_name,"
            "performed_at,duration_minutes,calories_burned,intensity,completed,"
            "completed_sets,performed_repetitions,performed_weight_kg,skipped,"
            "skip_reason,note"
        ),
        "user_id": f"eq.{user_id}",
        "exercise_session_id": f"eq.{session_id}",
        "order": "performed_at.asc",
    }
    async with client_scope() as client:
        session_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_sessions",
            headers=service_headers(settings),
            params=session_params,
        )
        if not session_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase exercise session query failed",
            )
        sessions = session_response.json()
        if not sessions:
            return None
        log_response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_logs",
            headers=service_headers(settings),
            params=log_params,
        )
    if not log_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise log query failed",
        )
    feedback = await fetch_exercise_session_feedback(user_id, session_id, settings)
    return {
        "session": sessions[0],
        "logs": log_response.json(),
        "feedback": feedback,
    }


async def fetch_exercise_recommendation_generator(
    user_id: str,
    recommendation_id: str,
    settings: Settings,
) -> str | None:
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_recommendations",
            headers=service_headers(settings),
            params={
                "select": "generator",
                "exercise_recommendation_id": f"eq.{recommendation_id}",
                "user_id": f"eq.{user_id}",
                "limit": "1",
            },
        )
    if not response.is_success:
        raise HTTPException(502, detail="Supabase exercise recommendation query failed")
    rows = response.json()
    return rows[0].get("generator") if rows else None


async def fetch_active_exercise_goal(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    params = {
        "select": (
            "exercise_goal_id,user_id,goal_type,weekly_frequency,"
            "weekly_duration_minutes,goal_period_weeks,starts_on,ends_on,"
            "status,created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "status": "eq.active",
        "order": "starts_on.desc,updated_at.desc",
        "limit": "1",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_goals",
            headers=service_headers(settings),
            params=params,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise goal query failed",
        )
    rows = response.json()
    return rows[0] if rows else None


async def save_active_exercise_goal(
    user_id: str,
    body: ExerciseGoalRequest,
    settings: Settings,
) -> dict[str, Any]:
    payload = {
        "p_user_id": user_id,
        **{f"p_{key}": value for key, value in body.model_dump(mode="json").items()},
    }
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/save_exercise_goal",
            headers=service_headers(settings),
            json=payload,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=(
                status.HTTP_422_UNPROCESSABLE_ENTITY
                if response.status_code == status.HTTP_400_BAD_REQUEST
                else status.HTTP_502_BAD_GATEWAY
            ),
            detail="Supabase exercise goal update failed",
        )
    return response.json()


async def fetch_exercise_history(
    user_id: str,
    from_date: date,
    to_date: date,
    settings: Settings,
) -> list[dict[str, Any]]:
    start = f"{from_date.isoformat()}T00:00:00+00:00"
    end = f"{(to_date + timedelta(days=1)).isoformat()}T00:00:00+00:00"
    session_params = {
        "select": (
            "exercise_session_id,user_id,exercise_recommendation_id,"
            "user_workout_routine_id,saved_routine_goal,status,"
            "started_at,completed_at,planned_item_count,completed_item_count,"
            "skipped_item_count,total_duration_seconds,total_calories_burned,"
            "completion_rate"
        ),
        "user_id": f"eq.{user_id}",
        "status": "in.(completed,stopped)",
        "started_at": f"gte.{start}",
        "and": f"(started_at.lt.{end})",
        "order": "started_at.desc",
    }
    log_params = {
        "select": (
            "exercise_log_id,exercise_session_id,exercise_item_id,"
            "saved_routine_session_item_id,exercise_name,"
            "performed_at,duration_minutes,calories_burned,intensity,completed,"
            "completed_sets,performed_repetitions,performed_weight_kg,skipped,"
            "skip_reason,note"
        ),
        "user_id": f"eq.{user_id}",
        "performed_at": f"gte.{start}",
        "and": f"(performed_at.lt.{end})",
        "order": "performed_at.asc",
    }
    feedback_params = {
        "select": (
            "exercise_session_feedback_id,exercise_session_id,"
            "perceived_difficulty,post_condition,uncomfortable_areas,note"
        ),
        "user_id": f"eq.{user_id}",
    }
    async with retry_pgrst303_scope():
        async with client_scope() as client:
            session_response, log_response, feedback_response = await asyncio.gather(
                get_with_pgrst303_retry(
                    client,
                    f"{settings.supabase_url}/rest/v1/exercise_sessions",
                    headers=service_headers(settings),
                    params=session_params,
                ),
                get_with_pgrst303_retry(
                    client,
                    f"{settings.supabase_url}/rest/v1/exercise_logs",
                    headers=service_headers(settings),
                    params=log_params,
                ),
                get_with_pgrst303_retry(
                    client,
                    f"{settings.supabase_url}/rest/v1/exercise_session_feedback",
                    headers=service_headers(settings),
                    params=feedback_params,
                ),
            )
    if not all(
        response.is_success
        for response in (session_response, log_response, feedback_response)
    ):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise history query failed",
        )

    sessions = session_response.json()
    session_ids = {row["exercise_session_id"] for row in sessions}
    logs_by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in log_response.json():
        if row["exercise_session_id"] in session_ids:
            logs_by_session[row["exercise_session_id"]].append(row)
    feedback_by_session = {
        row["exercise_session_id"]: row
        for row in feedback_response.json()
        if row["exercise_session_id"] in session_ids
    }
    return [
        {
            "session": session,
            "logs": logs_by_session[session["exercise_session_id"]],
            "feedback": feedback_by_session.get(session["exercise_session_id"]),
        }
        for session in sessions
    ]


async def enrich_exercise_history_with_recommendation_state(
    history: list[dict[str, Any]],
    user_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    """Expose recommendation state so clients can hide archived write actions."""
    recommendation_ids = sorted({
        str(row["session"]["exercise_recommendation_id"])
        for row in history
        if row["session"].get("exercise_recommendation_id")
    })
    states: dict[str, dict[str, Any]] = {}
    if recommendation_ids:
        async with client_scope() as client:
            for offset in range(0, len(recommendation_ids), 100):
                batch = recommendation_ids[offset:offset + 100]
                try:
                    response = await client.get(
                        f"{settings.supabase_url}/rest/v1/exercise_recommendations",
                        headers=service_headers(settings),
                        params={
                            "select": "exercise_recommendation_id,generator,status",
                            "exercise_recommendation_id": f"in.({','.join(batch)})",
                            "user_id": f"eq.{user_id}",
                        },
                    )
                    if not response.is_success:
                        raise ValueError("recommendation state unavailable")
                    states.update({
                        row["exercise_recommendation_id"]: row
                        for row in response.json()
                    })
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    logger.warning("Exercise history recommendation state query failed")
                    states.clear()
                    break
    enriched = []
    for entry in history:
        state = states.get(str(entry["session"].get("exercise_recommendation_id")), {})
        enriched.append({
            **entry,
            "session": {
                **entry["session"],
                "recommendation_generator": state.get("generator"),
                "recommendation_status": state.get("status"),
            },
        })
    return enriched


async def enrich_exercise_history_with_body_regions(
    history: list[dict[str, Any]],
    settings: Settings,
) -> list[dict[str, Any]]:
    """Attach the stored region snapshot to each owned session's exercise log."""
    item_ids = sorted({
        str(log["exercise_item_id"])
        for entry in history for log in entry["logs"]
        if log.get("exercise_item_id")
    })
    items: dict[str, dict[str, Any]] = {}
    if item_ids:
        async with retry_pgrst303_scope():
            async with client_scope() as client:
                for offset in range(0, len(item_ids), 100):
                    batch = item_ids[offset:offset + 100]
                    response = await get_with_pgrst303_retry(
                        client,
                        f"{settings.supabase_url}/rest/v1/exercise_items",
                        headers=service_headers(settings),
                        params={
                            "select": "exercise_item_id,exercise_recommendation_id,body_regions",
                            "exercise_item_id": f"in.({','.join(batch)})",
                        },
                    )
                    if not response.is_success:
                        raise HTTPException(502, detail="Supabase exercise body regions query failed")
                    items.update({str(row["exercise_item_id"]): row for row in response.json()})
    return [
        {
            **entry,
            "logs": [
                {
                    **log,
                    "body_regions": (
                        item.get("body_regions")
                        if (item := items.get(str(log.get("exercise_item_id"))))
                        and str(item.get("exercise_recommendation_id"))
                        == str(entry["session"].get("exercise_recommendation_id"))
                        else None
                    ),
                }
                for log in entry["logs"]
            ],
        }
        for entry in history
    ]


async def fetch_completed_exercise_sessions(
    user_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    page_size = 1000
    sessions: list[dict[str, Any]] = []
    async with client_scope() as client:
        while True:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/exercise_sessions",
                headers=service_headers(settings),
                params={
                    "select": (
                        "exercise_session_id,started_at,completed_at,"
                        "completed_item_count,total_duration_seconds,"
                        "total_calories_burned,completion_rate"
                    ),
                    "user_id": f"eq.{user_id}",
                    "status": "eq.completed",
                    "order": "completed_at.desc,exercise_session_id.desc",
                    "limit": str(page_size),
                    "offset": str(len(sessions)),
                },
            )
            if not response.is_success:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Supabase exercise summary query failed",
                )
            page = response.json()
            sessions.extend(page)
            if len(page) < page_size:
                return sessions


def build_exercise_summary(
    sessions: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    end = today or date.today()
    recent_start = end - timedelta(days=6)

    def completed_on(session: dict[str, Any]) -> date:
        value = session.get("completed_at") or session["started_at"]
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()

    def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
        completed_dates = {completed_on(row) for row in rows}
        return {
            "workout_count": len(rows),
            "exercise_count": sum(
                int(row.get("completed_item_count") or 0) for row in rows
            ),
            "duration_minutes": round(
                sum(float(row.get("total_duration_seconds") or 0) for row in rows)
                / 60,
                1,
            ),
            "calories_burned": round(
                sum(float(row.get("total_calories_burned") or 0) for row in rows),
                1,
            ),
            "active_days": len(completed_dates),
            "latest_completed_at": rows[0].get("completed_at") if rows else None,
        }

    ordered = sorted(sessions, key=completed_on, reverse=True)
    recent = [row for row in ordered if recent_start <= completed_on(row) <= end]
    first_completed_on = completed_on(ordered[-1]).isoformat() if ordered else None
    return {
        "recent_7_days": {
            "period": {"from": recent_start.isoformat(), "to": end.isoformat()},
            **aggregate(recent),
        },
        "cumulative": {
            "period": {"from": first_completed_on, "to": end.isoformat()},
            **aggregate(ordered),
        },
    }


async def fetch_exercise_category_map(
    history: list[dict[str, Any]],
    settings: Settings,
) -> dict[str, str]:
    item_ids = sorted(
        {
            log["exercise_item_id"]
            for entry in history
            for log in entry["logs"]
            if log.get("exercise_item_id")
        }
    )
    if not item_ids:
        return {}
    async with client_scope() as client:
        item_response, type_response = await asyncio.gather(
            client.get(
                f"{settings.supabase_url}/rest/v1/exercise_items",
                headers=service_headers(settings),
                params={
                    "select": "exercise_item_id,exercise_type_id",
                    "exercise_item_id": f"in.({','.join(item_ids)})",
                },
            ),
            client.get(
                f"{settings.supabase_url}/rest/v1/exercise_types",
                headers=service_headers(settings),
                params={
                    "select": "exercise_type_id,category",
                    "is_active": "eq.true",
                },
            ),
        )
    if not item_response.is_success or not type_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase exercise category query failed",
        )
    category_by_type = {
        row["exercise_type_id"]: row.get("category") or "기타"
        for row in type_response.json()
    }
    return {
        row["exercise_item_id"]: category_by_type.get(row["exercise_type_id"], "기타")
        for row in item_response.json()
    }


def build_exercise_progress(
    goal: dict[str, Any] | None,
    history: list[dict[str, Any]],
    category_by_item: dict[str, str],
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    workout_count = len(history)
    exercise_count = sum(
        int(entry["session"].get("completed_item_count") or 0) for entry in history
    )
    duration_minutes = round(
        sum(float(entry["session"].get("total_duration_seconds") or 0) for entry in history)
        / 60,
        1,
    )
    calories_burned = round(
        sum(float(entry["session"].get("total_calories_burned") or 0) for entry in history),
        1,
    )

    covered_weeks = ceil(((to_date - from_date).days + 1) / 7)
    target_workouts = (
        int(goal["weekly_frequency"]) * covered_weeks if goal else None
    )
    target_duration_minutes = (
        int(goal["weekly_duration_minutes"]) * covered_weeks if goal else None
    )
    if target_workouts and target_duration_minutes:
        workout_rate = min(workout_count / target_workouts, 1)
        duration_rate = min(duration_minutes / target_duration_minutes, 1)
        achievement_rate = round((workout_rate + duration_rate) * 50, 1)
    else:
        achievement_rate = None

    weekly: dict[date, dict[str, Any]] = {}
    workout_dates: set[date] = set()
    category_minutes: dict[str, float] = defaultdict(float)
    for entry in history:
        session = entry["session"]
        started_on = datetime.fromisoformat(session["started_at"].replace("Z", "+00:00")).date()
        workout_dates.add(started_on)
        week_start = started_on - timedelta(days=started_on.weekday())
        bucket = weekly.setdefault(
            week_start,
            {"week_start": week_start.isoformat(), "workout_count": 0, "duration_minutes": 0.0, "calories_burned": 0.0},
        )
        bucket["workout_count"] += 1
        bucket["duration_minutes"] += float(session.get("total_duration_seconds") or 0) / 60
        bucket["calories_burned"] += float(session.get("total_calories_burned") or 0)
        for log in entry["logs"]:
            if log.get("completed"):
                category = category_by_item.get(log.get("exercise_item_id"), "기타")
                category_minutes[category] += float(log.get("duration_minutes") or 0)

    weekly_trend = []
    for key in sorted(weekly):
        bucket = weekly[key]
        bucket["duration_minutes"] = round(bucket["duration_minutes"], 1)
        bucket["calories_burned"] = round(bucket["calories_burned"], 1)
        weekly_trend.append(bucket)

    total_category_minutes = sum(category_minutes.values())
    category_distribution = [
        {
            "category": category,
            "duration_minutes": round(minutes, 1),
            "percentage": round(minutes / total_category_minutes * 100, 1),
        }
        for category, minutes in sorted(
            category_minutes.items(), key=lambda item: (-item[1], item[0])
        )
        if minutes > 0
    ]

    longest_streak = 0
    current_run = 0
    previous: date | None = None
    for workout_date in sorted(workout_dates):
        current_run = current_run + 1 if previous and workout_date == previous + timedelta(days=1) else 1
        longest_streak = max(longest_streak, current_run)
        previous = workout_date

    return {
        "period": {"from": from_date.isoformat(), "to": to_date.isoformat()},
        "goal": goal,
        "summary": {
            "workout_count": workout_count,
            "exercise_count": exercise_count,
            "duration_minutes": duration_minutes,
            "calories_burned": calories_burned,
            "target_workout_count": target_workouts,
            "target_duration_minutes": target_duration_minutes,
            "goal_achievement_rate": achievement_rate,
        },
        "weekly_trend": weekly_trend,
        "category_distribution": category_distribution,
        "achievements": {
            "active_days": len(workout_dates),
            "longest_workout_streak_days": longest_streak,
        },
    }


def exercise_progress_range(period: str, today: date | None = None) -> tuple[date, date]:
    end = today or date.today()
    if period == "week":
        start = end - timedelta(days=end.weekday())
    elif period == "month":
        start = end.replace(day=1)
    else:
        month_index = end.year * 12 + end.month - 3
        start = date(month_index // 12, month_index % 12 + 1, 1)
    return start, end


async def fetch_food_inventory(
    user_id: str,
    settings: Settings,
) -> list[dict[str, Any]]:
    params = {
        "select": (
            "user_food_inventory_id,user_id,food_item_id,custom_name,quantity,"
            "unit,purchased_on,expires_on,freshness_status,is_available,"
            "created_at,updated_at"
        ),
        "user_id": f"eq.{user_id}",
        "is_available": "eq.true",
        "order": "expires_on.asc.nullslast,created_at.asc",
    }
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/user_food_inventory",
            headers=service_headers(settings),
            params=params,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food inventory query failed",
        )
    return response.json()


async def create_food_inventory_item(
    user_id: str,
    body: FoodInventoryCreateRequest,
    settings: Settings,
) -> dict[str, Any]:
    freshness = "unknown"
    if body.expires_on:
        remaining_days = (body.expires_on - datetime.now(KST).date()).days
        freshness = (
            "expired"
            if remaining_days < 0
            else "expiring_soon"
            if remaining_days <= 3
            else "fresh"
        )
    payload = {
        "user_id": user_id,
        "custom_name": body.name,
        "quantity": str(body.quantity) if body.quantity is not None else None,
        "unit": body.unit,
        "purchased_on": body.purchased_on.isoformat() if body.purchased_on else None,
        "expires_on": body.expires_on.isoformat() if body.expires_on else None,
        "freshness_status": freshness,
        "is_available": True,
    }
    params = {
        "select": (
            "user_food_inventory_id,user_id,food_item_id,custom_name,quantity,"
            "unit,purchased_on,expires_on,freshness_status,is_available,"
            "created_at,updated_at"
        )
    }
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/user_food_inventory",
            headers=service_headers(settings, return_representation=True),
            params=params,
            json=payload,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food inventory creation failed",
        )
    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food inventory creation returned no data",
        )
    return rows[0]


def inventory_freshness(
    expires_on: date | None,
    reference_date: date | None = None,
) -> str:
    if expires_on is None:
        return "unknown"
    today = reference_date or datetime.now(KST).date()
    remaining_days = (expires_on - today).days
    if remaining_days < 0:
        return "expired"
    if remaining_days <= 3:
        return "expiring_soon"
    return "fresh"


def usable_food_inventory(
    inventory: list[dict[str, Any]],
    reference_date: date | None = None,
) -> list[dict[str, Any]]:
    """Return only inventory that can be used by a recommendation today."""
    today = reference_date or datetime.now(KST).date()
    usable: list[dict[str, Any]] = []
    for row in inventory:
        if row.get("is_available") is False:
            continue
        quantity = row.get("quantity")
        if quantity is not None and Decimal(str(quantity)) <= 0:
            continue
        expires_on = row.get("expires_on")
        if isinstance(expires_on, str):
            try:
                expires_on = date.fromisoformat(expires_on)
            except ValueError:
                continue
        freshness = inventory_freshness(expires_on, today)
        if freshness == "expired":
            continue
        usable.append({**row, "expires_on": expires_on, "freshness_status": freshness})
    return usable


async def update_food_inventory_item(
    user_id: str,
    inventory_id: str,
    body: FoodInventoryUpdateRequest,
    settings: Settings,
) -> dict[str, Any]:
    updates = body.model_dump(mode="json", exclude_unset=True)
    if "name" in updates:
        updates["custom_name"] = updates.pop("name")
    if "expires_on" in body.model_fields_set:
        updates["freshness_status"] = inventory_freshness(body.expires_on)
    params = {
        "user_food_inventory_id": f"eq.{inventory_id}",
        "user_id": f"eq.{user_id}",
        "is_available": "eq.true",
        "select": (
            "user_food_inventory_id,user_id,food_item_id,custom_name,quantity,"
            "unit,purchased_on,expires_on,freshness_status,is_available,"
            "created_at,updated_at"
        ),
    }
    async with client_scope() as client:
        response = await client.patch(
            f"{settings.supabase_url}/rest/v1/user_food_inventory",
            headers=service_headers(settings, return_representation=True),
            params=params,
            json=updates,
        )
    if response.status_code == status.HTTP_400_BAD_REQUEST:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid food inventory update",
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food inventory update failed",
        )
    rows = response.json()
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Food inventory item not found",
        )
    return rows[0]


async def delete_food_inventory_item(
    user_id: str,
    inventory_id: str,
    settings: Settings,
) -> None:
    params = {
        "user_food_inventory_id": f"eq.{inventory_id}",
        "user_id": f"eq.{user_id}",
        "is_available": "eq.true",
        "select": "user_food_inventory_id",
    }
    async with client_scope() as client:
        response = await client.patch(
            f"{settings.supabase_url}/rest/v1/user_food_inventory",
            headers=service_headers(settings, return_representation=True),
            params=params,
            json={"is_available": False},
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food inventory deletion failed",
        )


def build_diet_recommendation_plan(
    inventory: list[dict[str, Any]],
    allergy_names: list[str] | None = None,
    reference_date: date | None = None,
) -> dict[str, Any]:
    inventory = usable_food_inventory(inventory, reference_date)
    inventory_names = [
        row["custom_name"] for row in inventory if row.get("custom_name")
    ]
    reflected = ", ".join(inventory_names[:3]) or "등록된 냉장고 재료 없음"
    normalized_allergies = {
        name.strip().casefold() for name in (allergy_names or []) if name.strip()
    }

    allergy_aliases = {
        "우유": {"그릭요거트"},
        "유제품": {"그릭요거트"},
        "milk": {"그릭요거트"},
        "dairy": {"그릭요거트"},
        "대두": {"두부구이"},
        "콩": {"두부구이"},
        "soy": {"두부구이"},
        "견과류": {"호두"},
        "견과": {"호두"},
        "호두": {"호두"},
        "nut": {"호두"},
        "생선": {"연어구이"},
        "어류": {"연어구이"},
        "fish": {"연어구이"},
        "닭": {"닭가슴살"},
        "chicken": {"닭가슴살"},
    }

    def conflicts(food_name: str) -> bool:
        normalized_food = food_name.casefold()
        for allergy in normalized_allergies:
            if allergy in normalized_food or normalized_food in allergy:
                return True
            if normalized_food in allergy_aliases.get(allergy, set()):
                return True
        return False

    safe_replacements = [
        {"food_name": "고구마", "quantity": 115, "unit": "g", "calories": 150, "carbohydrates": 36, "protein": 2, "fat": 0},
        {"food_name": "브로콜리", "quantity": 150, "unit": "g", "calories": 53, "carbohydrates": 11, "protein": 5, "fat": 1},
        {"food_name": "현미밥", "quantity": 100, "unit": "g", "calories": 147, "carbohydrates": 31, "protein": 3, "fat": 1},
        {"food_name": "블루베리", "quantity": 100, "unit": "g", "calories": 60, "carbohydrates": 14, "protein": 1, "fat": 0},
    ]

    meals = [
        {
            "meal_type": "breakfast",
            "meal_order": 1,
            "recommended_calories": 400,
            "recommendation_note": f"균형 잡힌 아침 식사 · 냉장고 반영: {reflected}",
            "foods": [
                {"food_name": "현미밥", "quantity": 150, "unit": "g", "calories": 220, "carbohydrates": 46, "protein": 4, "fat": 2},
                {"food_name": "닭가슴살", "quantity": 90, "unit": "g", "calories": 145, "carbohydrates": 0, "protein": 28, "fat": 3},
                {"food_name": "브로콜리", "quantity": 100, "unit": "g", "calories": 35, "carbohydrates": 7, "protein": 3, "fat": 0},
            ],
        },
        {
            "meal_type": "lunch",
            "meal_order": 2,
            "recommended_calories": 480,
            "recommendation_note": "단백질과 채소를 충분히 구성한 점심 식사",
            "foods": [
                {"food_name": "현미밥", "quantity": 180, "unit": "g", "calories": 264, "carbohydrates": 55, "protein": 5, "fat": 2},
                {"food_name": "두부구이", "quantity": 180, "unit": "g", "calories": 150, "carbohydrates": 5, "protein": 16, "fat": 8},
                {"food_name": "시금치무침", "quantity": 100, "unit": "g", "calories": 66, "carbohydrates": 7, "protein": 4, "fat": 3},
            ],
        },
        {
            "meal_type": "dinner",
            "meal_order": 3,
            "recommended_calories": 480,
            "recommendation_note": "지방은 낮추고 포만감을 유지하는 저녁 식사",
            "foods": [
                {"food_name": "고구마", "quantity": 200, "unit": "g", "calories": 260, "carbohydrates": 62, "protein": 3, "fat": 0},
                {"food_name": "연어구이", "quantity": 100, "unit": "g", "calories": 190, "carbohydrates": 0, "protein": 22, "fat": 11},
                {"food_name": "채소샐러드", "quantity": 120, "unit": "g", "calories": 30, "carbohydrates": 6, "protein": 2, "fat": 0},
            ],
        },
        {
            "meal_type": "snack",
            "meal_order": 4,
            "recommended_calories": 290,
            "recommendation_note": "과식을 막기 위한 단백질 간식",
            "foods": [
                {"food_name": "그릭요거트", "quantity": 150, "unit": "g", "calories": 150, "carbohydrates": 10, "protein": 15, "fat": 5},
                {"food_name": "블루베리", "quantity": 100, "unit": "g", "calories": 60, "carbohydrates": 14, "protein": 1, "fat": 0},
                {"food_name": "호두", "quantity": 12, "unit": "g", "calories": 80, "carbohydrates": 2, "protein": 2, "fat": 8},
            ],
        },
    ]
    excluded_foods: list[str] = []
    for meal in meals:
        safe_foods: list[dict[str, Any]] = []
        for food in meal["foods"]:
            if not conflicts(food["food_name"]):
                safe_foods.append(food)
                continue
            excluded_foods.append(food["food_name"])
            replacement = next(
                (
                    candidate
                    for candidate in safe_replacements
                    if not conflicts(candidate["food_name"])
                ),
                None,
            )
            if replacement is None:
                raise ValueError("No allergy-safe replacement food is available")
            safe_foods.append(replacement.copy())
        meal["foods"] = safe_foods
        meal["recommended_calories"] = sum(
            int(food["calories"]) for food in safe_foods
        )

    normalized_inventory = {
        "".join(name.split()).casefold(): name for name in inventory_names
    }
    used_inventory_names: list[str] = []
    for meal in meals:
        matched = []
        for food in meal["foods"]:
            food_key = "".join(food["food_name"].split()).casefold()
            for inventory_key, inventory_name in normalized_inventory.items():
                if inventory_key == food_key or inventory_key in food_key or food_key in inventory_key:
                    matched.append(inventory_name)
                    if inventory_name not in used_inventory_names:
                        used_inventory_names.append(inventory_name)
        if matched:
            meal["recommendation_note"] += f" · 냉장고 사용: {', '.join(dict.fromkeys(matched))}"

    allergy_note = (
        f" 알레르기 제외 식재료: {', '.join(dict.fromkeys(excluded_foods))}."
        if excluded_foods
        else ""
    )
    return {
        "recommendation": {
            "recommendation_date": datetime.now(KST).date().isoformat(),
            "target_calories": 1650,
            "target_carbohydrates": 210,
            "target_protein": 85,
            "target_fat": 45,
            "recommendation_summary": "체지방 감량 목표를 위한 균형 식단",
            "ai_reason": (
                "운동 목표, 사용 가능한 냉장고 재료와 알레르기 정보를 반영한 "
                "규칙 기반 테스트 식단입니다."
                + (f" 실제 메뉴에 반영된 냉장고 재료: {', '.join(used_inventory_names)}." if used_inventory_names else "")
                + allergy_note
            ),
        },
        "meals": meals,
    }


MENU_TAG_ALIASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("닭가슴살", ("닭가슴살",)),
    ("닭다리살", ("닭다리살",)),
    ("닭고기", ("닭볶음탕", "닭개장",)),
    ("연어", ("연어",)),
    ("흰살생선", ("흰살생선",)),
    ("고등어", ("고등어",)),
    ("새우", ("새우",)),
    ("소고기", ("소고기", "불고기")),
    ("돼지고기", ("돼지고기", "제육", "수육")),
    ("두부", ("순두부", "두부",)),
    ("달걀", ("달걀", "계란")),
    ("그릭요거트", ("그릭요거트",)),
    ("리코타치즈", ("리코타치즈",)),
    ("병아리콩", ("병아리콩",)),
    ("단백질쉐이크", ("단백질 쉐이크", "단백질쉐이크")),
    ("현미밥", ("현미밥", "현미 밥")),
    ("잡곡밥", ("잡곡밥", "잡곡 밥")),
    ("볶음밥", ("볶음밥",)),
    ("비빔밥", ("비빔밥",)),
    ("고구마", ("고구마",)),
    ("통밀빵", ("통밀", "토스트", "샌드위치")),
    ("파스타", ("파스타",)),
    ("메밀면", ("메밀면",)),
    ("또띠아", ("또띠아",)),
    ("오트밀", ("오트밀",)),
    ("채소", ("채소", "브로콜리", "시금치", "샐러드")),
    ("샐러드", ("샐러드",)),
    ("아보카도", ("아보카도",)),
    ("버섯", ("버섯",)),
    ("과일", ("과일", "바나나", "블루베리", "키위")),
    ("견과", ("호두", "아몬드", "견과")),
    ("찌개", ("찌개",)),
    ("국", ("미역국", "닭개장")),
    ("포케", ("포케",)),
    ("덮밥", ("덮밥",)),
    ("랩", (" 랩",)),
    ("볼", (" 볼",)),
    ("정식", ("정식",)),
    ("도시락", ("도시락",)),
)

MENU_PROTEIN_TAGS = {
    "닭가슴살", "닭다리살", "닭고기", "연어", "흰살생선", "고등어",
    "새우", "소고기", "돼지고기", "두부", "달걀", "그릭요거트",
    "리코타치즈", "병아리콩", "단백질쉐이크",
}
MENU_CARB_TAGS = {
    "현미밥", "잡곡밥", "볶음밥", "비빔밥", "고구마", "통밀빵",
    "파스타", "메밀면", "또띠아", "오트밀",
}


def extract_menu_tags(food_names: list[str]) -> list[str]:
    combined = " ".join(name.strip().casefold() for name in food_names if name.strip())
    canonical_tags = {
        tag
        for tag, aliases in MENU_TAG_ALIASES
        if any(alias.casefold() in combined for alias in aliases)
    }
    ingredient_tags = {
        f"재료:{normalized}"
        for name in food_names
        if (normalized := "".join(character for character in name.casefold() if character.isalnum()))
    }
    return sorted(canonical_tags | ingredient_tags)


def build_menu_image_key(food_tags: list[str]) -> str:
    signature = "|".join(sorted(set(food_tags)))
    digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:24]
    return f"foods:{digest}"


def select_cached_menu_image(
    food_tags: list[str],
    images: list[dict[str, Any]],
    *,
    meal_type: str | None = None,
    food_names: list[str] | None = None,
) -> dict[str, Any] | None:
    requested = set(food_tags)
    requested_proteins = requested & MENU_PROTEIN_TAGS
    requested_carbs = requested & MENU_CARB_TAGS
    requested_foods = {
        "".join(character for character in name.casefold() if character.isalnum())
        for name in (food_names or [])
        if name.strip()
    }
    ranked: list[tuple[int, str, dict[str, Any]]] = []
    for image in images:
        if image.get("generation_status") != "completed" or not image.get("storage_path"):
            continue
        metadata = image.get("metadata") if isinstance(image.get("metadata"), dict) else {}
        if metadata.get("quality_status") not in (None, "approved"):
            continue
        candidate = set(image.get("food_tags") or [])
        candidate_proteins = candidate & MENU_PROTEIN_TAGS
        candidate_carbs = candidate & MENU_CARB_TAGS
        if requested_proteins and candidate_proteins and not (requested_proteins & candidate_proteins):
            continue
        if requested_carbs and candidate_carbs and not (requested_carbs & candidate_carbs):
            continue
        overlap = requested & candidate
        score = sum(
            40 if tag in MENU_PROTEIN_TAGS else 30 if tag in MENU_CARB_TAGS else 10
            for tag in overlap
        )
        candidate_meal_type = image.get("meal_type") or metadata.get("meal_type")
        if meal_type and candidate_meal_type == meal_type:
            score += 10
        candidate_foods = {
            "".join(
                character
                for character in str(food.get("food_name") or "").casefold()
                if character.isalnum()
            )
            for food in metadata.get("foods", [])
            if isinstance(food, dict) and food.get("food_name")
        }
        score += 10 * len(requested_foods & candidate_foods)
        if score >= 50:
            ranked.append((score, str(image.get("image_key") or ""), image))
    return max(ranked, default=(0, "", None), key=lambda item: (item[0], item[1]))[2]


async def assign_menu_images(
    meals: list[dict[str, Any]],
    settings: Settings,
) -> None:
    catalog: list[dict[str, Any]] = []
    page_size = 1000
    async with client_scope() as client:
        while True:
            response = await client.get(
                f"{settings.supabase_url}/rest/v1/menu_images",
                headers=service_headers(settings),
                params={
                    "select": (
                        "image_key,menu_name,food_tags,storage_path,source_type,"
                        "generation_status,meal_type,metadata"
                    ),
                    "order": "image_key.asc",
                    "limit": str(page_size),
                    "offset": str(len(catalog)),
                },
            )
            if not response.is_success:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Supabase menu image catalog query failed",
                )
            page = response.json()
            catalog.extend(page)
            if len(page) < page_size:
                break
    by_key = {image["image_key"]: image for image in catalog}

    for meal in meals:
        food_names = [
            str(food.get("food_name") or "") for food in meal.get("foods") or []
        ]
        food_tags = extract_menu_tags(food_names)
        meal["food_tags"] = food_tags
        image_key = build_menu_image_key(food_tags)
        image = by_key.get(image_key) or select_cached_menu_image(
            food_tags,
            catalog,
            meal_type=meal.get("meal_type"),
            food_names=food_names,
        )
        if image is None:
            async with client_scope() as client:
                claim_response = await client.post(
                    f"{settings.supabase_url}/rest/v1/rpc/claim_menu_image",
                    headers=service_headers(settings),
                    json={
                        "p_image_key": image_key,
                        "p_menu_name": ", ".join(food_names),
                        "p_food_tags": food_tags,
                        "p_meal_type": meal.get("meal_type"),
                    },
                )
            if not claim_response.is_success:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Supabase menu image claim failed",
                )
            image = claim_response.json()
            catalog.append(image)
            by_key[image_key] = image
        meal["menu_image_key"] = image["image_key"]
        meal["image_storage_path"] = image.get("storage_path")
        meal["image_source"] = image.get("source_type")
        meal["image_generation_status"] = image.get("generation_status")
        meal["image_generation_required"] = bool(
            image.get("generation_status") != "completed"
            or not image.get("storage_path")
        )


async def create_diet_recommendation(
    user_id: str,
    plan: dict[str, Any],
    settings: Settings,
) -> dict[str, Any]:
    allergy_context = plan.get("allergy_context")
    if not isinstance(allergy_context, list):
        raise HTTPException(500, detail="Daily diet allergy context is missing")
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/create_checked_diet_recommendation",
            headers=service_headers(settings),
            json={
                "p_user_id": user_id,
                "p_recommendation": plan["recommendation"],
                "p_meals": plan["meals"],
                "p_food_allergens": allergy_context,
            },
        )
    if not response.is_success:
        try:
            error = response.json()
        except ValueError:
            error = None
        if (isinstance(error, dict) and error.get("code") == "P0001"
                and error.get("message") == "DIET_ALLERGY_CONTEXT_CHANGED"):
            raise HTTPException(409, detail={
                "code": "DIET_ALLERGY_CONTEXT_CHANGED",
                "message": "알레르기 설정이 변경되었습니다. 식단을 다시 생성해 주세요.",
            })
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet recommendation creation failed",
        )
    return response.json()


async def fetch_food_catalog(settings: Settings) -> list[dict[str, Any]]:
    async with client_scope() as client:
        response = await get_with_pgrst303_retry(
            client,
            f"{settings.supabase_url}/rest/v1/food_items",
            headers=service_headers(settings),
            params={
                "select": (
                    "food_item_id,name,serving_size,serving_unit,calories,"
                    "carbohydrates,protein,fat,source_type"
                ),
                "order": "name.asc",
                "source_type": "neq.dummy",
                "limit": "500",
            },
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase food catalog query failed",
        )
    return response.json()


def resolve_safe_inventory_items(
    inventory: list[dict[str, Any]],
    food_catalog: list[dict[str, Any]],
    allergy_names: list[str],
    reference_date: date | None = None,
) -> list[dict[str, Any]]:
    catalog_names_by_id = {
        str(row.get("food_item_id")): str(row["name"])
        for row in food_catalog
        if row.get("food_item_id") and row.get("name")
    }
    resolved: list[dict[str, Any]] = []
    for row in usable_food_inventory(inventory, reference_date):
        name = row.get("custom_name") or catalog_names_by_id.get(
            str(row.get("food_item_id"))
        )
        if name and not conflicts_allergy(str(name), allergy_names):
            resolved.append({**row, "custom_name": str(name)})
    return resolved


async def build_daily_diet_recommendation_plan(
    user_id: str,
    inventory: list[dict[str, Any]],
    allergy_names: list[str],
    food_catalog: list[dict[str, Any]],
    target_date: date | None = None,
    all_ai: bool = False,
    avoid_food_names: list[str] | None = None,
    avoid_meal_food_names: list[list[str]] | None = None,
) -> dict[str, Any]:
    recommendation_date = target_date or datetime.now(KST).date()
    resolved_inventory = resolve_safe_inventory_items(
        inventory, food_catalog, allergy_names, recommendation_date
    )
    inventory_names = list(
        dict.fromkeys(row["custom_name"] for row in resolved_inventory)
    )
    plan = build_diet_recommendation_plan(
        resolved_inventory, allergy_names, recommendation_date
    )
    plan["recommendation"]["recommendation_date"] = recommendation_date.isoformat()
    ai_slots = (
        plan["meals"]
        if all_ai
        else select_ai_slots(plan["meals"], user_id, recommendation_date)
    )
    ai_meals = await generate_ai_meals(
        ai_slots,
        allergy_names,
        request_model,
        avoid_food_names,
        avoid_meal_food_names,
        available_ingredients=inventory_names,
    )
    plan["meals"] = (
        sorted(ai_meals, key=lambda meal: int(meal["meal_order"]))
        if all_ai
        else mix_meals(
            plan["meals"],
            ai_meals,
            food_catalog,
            allergy_names,
            inventory_names,
        )
    )
    plan["meals"] = apply_inventory_to_ai_meals(
        plan["meals"],
        resolved_inventory,
        food_catalog,
        allergy_names,
    )
    used_inventory_names = find_used_inventory_names(
        plan["meals"], inventory_names
    )
    for meal in plan["meals"]:
        meal["used_ingredients"] = find_used_inventory_items(
            [meal], resolved_inventory
        )
        if meal["used_ingredients"]:
            meal["recommendation_note"] += (
                " · 냉장고 사용: "
                + ", ".join(item["name"] for item in meal["used_ingredients"])
            )
    ai_count = sum(
        meal.get("source_type") == "ai_generated" for meal in plan["meals"]
    )
    plan["recommendation"]["ai_reason"] = (
        (
            "4식을 모두 AI로 생성한 뒤 서버의 음식 카탈로그로 냉장고 재료를 반영했습니다. "
            if food_catalog
            else "DB 음식 카탈로그 조회 없이 4식을 모두 AI로 생성했습니다. "
        )
        + (
            f"실제 메뉴에 반영된 냉장고 재료: {', '.join(used_inventory_names)}. "
            if used_inventory_names
            else (
                "냉장고 재료 중 음식 카탈로그와 일치하는 항목이 없어 "
                "일반 식재료로 구성했습니다. "
                if inventory_names
                else "사용 가능한 냉장고 재료가 없어 일반 식재료로 구성했습니다. "
            )
        )
        + "알레르기 제외 조건은 서버에서 검증했습니다."
        if all_ai
        else (
            (
                f"DB 음식 영양정보와 AI 생성 식단 {ai_count}개를 혼합했습니다. "
                if any(meal.get("source_type") == "db_catalog" for meal in plan["meals"])
                else f"규칙 기반 식단과 AI 생성 식단 {ai_count}개를 혼합했습니다. "
            )
            + (
                f"실제 메뉴에 반영된 냉장고 재료: {', '.join(used_inventory_names)}. "
                if used_inventory_names
                else (
                    "냉장고 재료 중 음식 카탈로그와 일치하는 항목이 없어 "
                    "일반 식재료로 구성했습니다. "
                    if inventory_names
                    else "사용 가능한 냉장고 재료가 없어 일반 식재료로 구성했습니다. "
                )
            )
            + "알레르기 제외 조건을 반영했습니다."
        )
    )
    plan["recommendation"]["target_calories"] = sum(
        int(meal["recommended_calories"]) for meal in plan["meals"]
    )
    plan["recommendation"]["target_carbohydrates"] = sum(
        int(food.get("carbohydrates") or 0)
        for meal in plan["meals"]
        for food in meal["foods"]
    )
    plan["recommendation"]["target_protein"] = sum(
        int(food.get("protein") or 0)
        for meal in plan["meals"]
        for food in meal["foods"]
    )
    plan["recommendation"]["target_fat"] = sum(
        int(food.get("fat") or 0)
        for meal in plan["meals"]
        for food in meal["foods"]
    )
    return plan


async def fetch_diet_recommendation(
    user_id: str,
    settings: Settings,
    recommendation_date: date | None = None,
    *,
    client: httpx.AsyncClient | None = None,
    include_details: bool = True,
    latest_date: date | None = None,
) -> dict[str, Any] | None:
    recommendation_params = {
        "select": (
            "diet_recommendation_id,user_id,recommendation_date,target_calories,"
            "target_carbohydrates,target_protein,target_fat,"
            "recommendation_summary,ai_reason,status,created_at"
            ",allergy_context"
        ),
        "user_id": f"eq.{user_id}",
        "order": (
            "created_at.desc"
            if recommendation_date
            else "recommendation_date.desc,created_at.desc"
        ),
        "limit": "1",
    }
    if not include_details:
        recommendation_params["select"] = (
            "target_calories,target_carbohydrates,target_protein,target_fat"
        )
    if recommendation_date is None:
        recommendation_params["status"] = "eq.active"
        recommendation_params["recommendation_date"] = (
            f"lte.{(latest_date or datetime.now(KST).date()).isoformat()}"
        )
    else:
        recommendation_params["recommendation_date"] = f"eq.{recommendation_date.isoformat()}"
    shared_client = client
    async with timed_http_client("recommendation", shared_client) as client:
        recommendation_response = await client.get(
            f"{settings.supabase_url}/rest/v1/diet_recommendations",
            headers=service_headers(settings),
            params=recommendation_params,
        )
    if not recommendation_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet recommendation query failed",
        )
    recommendations = recommendation_response.json()
    if not recommendations:
        return None
    recommendation = recommendations[0]
    if not include_details:
        return {"recommendation": recommendation, "meals": []}
    meal_params = {
        "select": (
            "diet_meal_id,diet_recommendation_id,meal_type,meal_order,"
            "recommended_calories,recommendation_note,image_storage_path,"
            "menu_image_key,source_type,status,used_ingredients,created_at"
        ),
        "diet_recommendation_id": f"eq.{recommendation['diet_recommendation_id']}",
        "order": "meal_order.asc",
    }
    async with timed_http_client("meals", shared_client) as client:
        meal_response = await client.get(
            f"{settings.supabase_url}/rest/v1/diet_meals",
            headers=service_headers(settings),
            params=meal_params,
        )
    if not meal_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet meal query failed",
        )
    meals = meal_response.json()
    meal_ids = [row["diet_meal_id"] for row in meals]
    foods_by_meal: dict[str, list[dict[str, Any]]] = defaultdict(list)
    async def load_foods():
        if not meal_ids:
            return
        async with timed_http_client("foods", shared_client) as client:
            food_response = await client.get(
                f"{settings.supabase_url}/rest/v1/diet_meal_foods",
                headers=service_headers(settings),
                params={
                    "select": (
                        "diet_meal_food_id,diet_meal_id,food_item_id,food_name,"
                        "quantity,unit,calories,carbohydrates,protein,fat"
                    ),
                    "diet_meal_id": f"in.({','.join(meal_ids)})",
                    "order": "food_order.asc,diet_meal_food_id.asc",
                },
            )
        if not food_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase diet meal food query failed",
            )
        for food in food_response.json():
            foods_by_meal[food["diet_meal_id"]].extend(
                normalize_recommended_foods([food])
            )
    menu_image_keys = sorted(
        {meal["menu_image_key"] for meal in meals if meal.get("menu_image_key")}
    )
    cached_images: dict[str, dict[str, Any]] = {}
    feedback_by_meal: dict[str, dict[str, Any]] = {}
    inventory_for_usage: list[dict[str, Any]] = []

    async def load_images():
        if not menu_image_keys:
            return
        async with timed_http_client("menu_images", shared_client) as client:
            image_response = await client.get(
                f"{settings.supabase_url}/rest/v1/menu_images",
                headers=service_headers(settings),
                params={
                    "select": "image_key,storage_path,source_type,generation_status",
                    "image_key": f"in.({','.join(menu_image_keys)})",
                },
            )
        if not image_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase menu image cache query failed",
            )
        cached_images.update({
            image["image_key"]: image for image in image_response.json()
        })

    async def load_feedback():
        if not meal_ids:
            return
        async with timed_http_client("feedback", shared_client) as client:
            feedback_response = await client.get(
                f"{settings.supabase_url}/rest/v1/diet_feedback",
                headers=service_headers(settings),
                params={
                    "select": (
                        "diet_feedback_id,diet_meal_id,meal_log_id,feedback_type,"
                        "actual_food_name,feedback_note,recorded_at"
                    ),
                    "user_id": f"eq.{user_id}",
                    "diet_meal_id": f"in.({','.join(meal_ids)})",
                },
            )
        if not feedback_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase diet feedback query failed",
            )
        feedback_by_meal.update({
            feedback["diet_meal_id"]: feedback
            for feedback in feedback_response.json()
        })

    async def load_inventory_usage():
        if all(meal.get("used_ingredients") is not None for meal in meals):
            return
        async with timed_http_client("inventory_usage", shared_client) as client:
            inventory_response = await client.get(
                f"{settings.supabase_url}/rest/v1/user_food_inventory",
                headers=service_headers(settings),
                params={
                    "select": (
                        "user_food_inventory_id,food_item_id,custom_name,quantity,"
                        "unit,purchased_on,expires_on,is_available"
                    ),
                    "user_id": f"eq.{user_id}",
                    "is_available": "eq.true",
                    "order": "created_at.asc,user_food_inventory_id.asc",
                    "limit": "500",
                },
            )
        if not inventory_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase food inventory query failed",
            )
        usage_date = recommendation_date
        if usage_date is None and recommendation.get("recommendation_date"):
            usage_date = date.fromisoformat(str(recommendation["recommendation_date"]))
        inventory_rows = usable_food_inventory(
            inventory_response.json(), usage_date
        )
        linked_food_ids = sorted({
            str(item["food_item_id"])
            for item in inventory_rows
            if not item.get("custom_name") and item.get("food_item_id")
        })
        catalog_names: dict[str, str] = {}
        if linked_food_ids:
            async with timed_http_client("inventory_usage", shared_client) as client:
                catalog_response = await client.get(
                    f"{settings.supabase_url}/rest/v1/food_items",
                    headers=service_headers(settings),
                    params={
                        "select": "food_item_id,name",
                        "food_item_id": f"in.({','.join(linked_food_ids)})",
                        "limit": "500",
                    },
                )
            if not catalog_response.is_success:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Supabase food catalog query failed",
                )
            catalog_names = {
                str(food["food_item_id"]): str(food["name"])
                for food in catalog_response.json()
                if food.get("food_item_id") and food.get("name")
            }
        for inventory_item in inventory_rows:
            name = inventory_item.get("custom_name") or catalog_names.get(
                str(inventory_item.get("food_item_id"))
            )
            if name:
                inventory_for_usage.append({
                    **inventory_item,
                    "custom_name": str(name),
                })

    # Wait for all probes even on failure so no child outlives the request/client.
    results = await asyncio.gather(
        load_foods(), load_images(), load_feedback(), load_inventory_usage(),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException):
            raise result

    for meal in meals:
        image_key = meal.get("menu_image_key")
        cached_image = cached_images.get(image_key) if image_key else None
        image_storage_path = (
            cached_image.get("storage_path")
            if cached_image
            else meal.get("image_storage_path")
        )
        meal["image_storage_path"] = image_storage_path
        meal["image_url"] = (
            f"{settings.supabase_url}/storage/v1/object/public/menu-images/"
            f"{image_storage_path}"
            if image_storage_path
            else None
        )
        meal["image_source"] = (
            cached_image.get("source_type") if cached_image else None
        )
        meal["image_generation_status"] = (
            cached_image.get("generation_status") if cached_image else None
        )
        meal["image_generation_required"] = bool(
            image_key
            and (
                not cached_image
                or cached_image.get("generation_status") != "completed"
                or not image_storage_path
            )
        )
    return {
        "recommendation": recommendation,
        "meals": [
            {
                **meal,
                "foods": foods_by_meal[meal["diet_meal_id"]],
                "feedback": feedback_by_meal.get(meal["diet_meal_id"]),
                "used_ingredients": (
                    meal["used_ingredients"]
                    if meal.get("used_ingredients") is not None
                    else find_used_inventory_items(
                        [{"foods": foods_by_meal[meal["diet_meal_id"]]}],
                        inventory_for_usage,
                    )
                ),
            }
            for meal in meals
        ],
    }


async def fetch_latest_diet_recommendation(
    user_id: str,
    settings: Settings,
) -> dict[str, Any] | None:
    return await fetch_diet_recommendation(user_id, settings)


async def regenerate_diet_meal(
    user_id: str,
    diet_meal_id: str,
    meal: dict[str, Any],
    settings: Settings,
    allergy_names: list[str],
) -> dict[str, Any]:
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/replace_checked_diet_meal",
            headers=service_headers(settings),
            json={
                "p_user_id": user_id,
                "p_diet_meal_id": diet_meal_id,
                "p_meal": meal,
                "p_food_allergens": allergy_names,
            },
        )
    if response.status_code == status.HTTP_400_BAD_REQUEST:
        try:
            error = response.json()
        except ValueError:
            error = None
        check_saved_meal_allergy_rpc_error(error)
        if (isinstance(error, dict) and error.get("code") == "P0001"
                and error.get("message") == "DIET_ALLERGY_CONTEXT_CHANGED"):
            raise HTTPException(409, detail={
                "code": "DIET_ALLERGY_CONTEXT_CHANGED",
                "message": "알레르기 설정이 변경되었습니다. 식단 전체를 다시 생성해 주세요.",
            })
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Diet meal cannot be regenerated",
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet meal regeneration failed",
        )
    regenerated = response.json()
    persisted_foods = regenerated.get("foods") or []
    persisted_foods.sort(
        key=lambda food: (
            food.get("food_order") is None,
            food.get("food_order") or 0,
            str(food.get("diet_meal_food_id") or ""),
        )
    )
    for food in persisted_foods:
        food.pop("food_order", None)
    regenerated["foods"] = normalize_recommended_foods(persisted_foods)
    image_storage_path = regenerated.get("image_storage_path")
    regenerated["image_url"] = (
        f"{settings.supabase_url}/storage/v1/object/public/menu-images/"
        f"{image_storage_path}"
        if image_storage_path
        else None
    )
    return regenerated


async def fetch_diet_meal_context(
    user_id: str,
    diet_meal_id: str,
    settings: Settings,
) -> dict[str, Any]:
    async with client_scope() as client:
        meal_response = await client.get(
            f"{settings.supabase_url}/rest/v1/diet_meals",
            headers=service_headers(settings),
            params={
                "select": (
                    "diet_meal_id,diet_recommendation_id,meal_type,meal_order,"
                    "recommended_calories,recommendation_note,image_storage_path,"
                    "menu_image_key,source_type,status"
                ),
                "diet_meal_id": f"eq.{diet_meal_id}",
                "limit": "1",
            },
        )
    if not meal_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet meal query failed",
        )
    meals = meal_response.json()
    if not meals:
        raise HTTPException(status_code=404, detail="Diet meal not found")
    meal = meals[0]
    async with client_scope() as client:
        recommendation_response = await client.get(
            f"{settings.supabase_url}/rest/v1/diet_recommendations",
            headers=service_headers(settings),
            params={
                "select": "diet_recommendation_id,user_id,recommendation_date,status,allergy_context",
                "diet_recommendation_id": f"eq.{meal['diet_recommendation_id']}",
                "user_id": f"eq.{user_id}",
                "limit": "1",
            },
        )
    if not recommendation_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet recommendation query failed",
        )
    recommendations = recommendation_response.json()
    if not recommendations:
        raise HTTPException(status_code=404, detail="Diet meal not found")
    async with client_scope() as client:
        food_response = await client.get(
            f"{settings.supabase_url}/rest/v1/diet_meal_foods",
            headers=service_headers(settings),
            params={
                "select": (
                    "diet_meal_food_id,diet_meal_id,food_item_id,food_name,"
                    "quantity,unit,calories,carbohydrates,protein,fat"
                ),
                "diet_meal_id": f"eq.{diet_meal_id}",
                "order": "food_order.asc,diet_meal_food_id.asc",
            },
        )
    if not food_response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase diet meal food query failed",
        )
    return {
        "meal": {
            **meal,
            "foods": normalize_recommended_foods(food_response.json()),
        },
        "recommendation": recommendations[0],
    }


def build_regenerated_meal(
    current_meal: dict[str, Any],
    inventory: list[dict[str, Any]],
    allergy_names: list[str],
) -> dict[str, Any]:
    plan = build_diet_recommendation_plan(inventory, allergy_names)
    meals = plan["meals"]
    meal_type = current_meal["meal_type"]
    current_foods = current_meal.get("foods") or []
    current_representative = (
        str(current_foods[0].get("food_name") or "").strip().casefold()
        if current_foods
        else ""
    )
    alternative = next(
        (
            meal.copy()
            for meal in meals
            if meal["meal_type"] != meal_type
            and str(meal["foods"][0]["food_name"]).strip().casefold()
            != current_representative
        ),
        None,
    )
    if alternative is None:
        raise ValueError("No alternative meal is available")

    target_calories = float(
        current_meal.get("recommended_calories")
        or next(
            meal["recommended_calories"]
            for meal in meals
            if meal["meal_type"] == meal_type
        )
    )
    source_calories = sum(
        float(food.get("calories") or 0) for food in alternative["foods"]
    )
    if source_calories <= 0:
        raise ValueError("Alternative meal calories must be positive")
    ratio = target_calories / source_calories
    scaled_foods: list[dict[str, Any]] = []
    for food in alternative["foods"]:
        scaled = food.copy()
        scaled["quantity"] = int(
            (Decimal(str(food["quantity"])) * Decimal(str(ratio))).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        for nutrient in ("calories", "carbohydrates", "protein", "fat"):
            value = food.get(nutrient)
            scaled[nutrient] = (
                round(float(value) * ratio, 2) if value is not None else None
            )
        scaled_foods.append(scaled)

    alternative["meal_type"] = meal_type
    alternative["meal_order"] = current_meal["meal_order"]
    alternative["recommendation_note"] = (
        f"{meal_type} 식단을 냉장고 재료와 알레르기에 맞춰 다시 추천"
    )
    alternative["foods"] = scaled_foods
    alternative["recommended_calories"] = round(
        sum(float(food.get("calories") or 0) for food in scaled_foods),
        2,
    )
    return alternative


async def update_recommended_meal(
    user_id: str,
    diet_meal_id: str,
    body: DietMealFeedbackUpdateRequest,
    settings: Settings,
) -> dict[str, Any]:
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/update_recommended_meal",
            headers=service_headers(settings),
            json={
                "p_user_id": user_id,
                "p_diet_meal_id": diet_meal_id,
                "p_feedback_type": body.feedback_type,
                "p_eaten_at": body.eaten_at.isoformat() if body.eaten_at else None,
                "p_actual_items": [item.model_dump(mode="json") for item in body.actual_items],
            },
        )
    if not response.is_success:
        try:
            error = response.json()
        except ValueError:
            error = {}
        check_saved_meal_allergy_rpc_error(error)
        if (isinstance(error, dict) and error.get("code") == "23505"
                and error.get("message") == "DIET_WEEKLY_RECORD_EXISTS"):
            raise HTTPException(409, detail={"code": "DIET_WEEKLY_RECORD_EXISTS"})
        missing = (
            response.status_code == 400
            and isinstance(error, dict)
            and error.get("code") == "P0002"
        )
        raise HTTPException(
            status_code=404 if missing else 502,
            detail="Diet meal feedback not found" if missing else "Supabase meal feedback update failed",
        )
    return response.json()


async def record_recommended_meal(
    user_id: str,
    diet_meal_id: str,
    body: DietMealFeedbackRequest,
    settings: Settings,
) -> dict[str, Any]:
    payload = {
        "p_user_id": user_id,
        "p_diet_meal_id": diet_meal_id,
        "p_feedback_type": body.feedback_type,
        "p_eaten_at": body.eaten_at.isoformat(),
        "p_actual_items": [
            item.model_dump(mode="json") for item in body.actual_items
        ],
    }
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/rpc/record_recommended_meal",
            headers=service_headers(settings),
            json=payload,
        )
    if not response.is_success:
        try:
            error = response.json()
        except ValueError:
            error = {}
        if not isinstance(error, dict):
            error = {}
        check_saved_meal_allergy_rpc_error(error)
        code = error.get("code")
        message = error.get("message")
        if code == "23505" and message == "DIET_WEEKLY_RECORD_EXISTS":
            raise HTTPException(409, detail={"code": "DIET_WEEKLY_RECORD_EXISTS"})
        duplicate = (
            response.status_code == 400
            and code == "P0001"
            and message == "meal feedback already recorded"
        ) or (
            response.status_code == 409
            and code == "23505"
            and isinstance(message, str)
            and '"uk_diet_feedback_user_meal"' in message
        )
        if duplicate:
            # Support clients that POST again when changing an existing feedback.
            # Only an explicitly supplied timestamp should replace the original.
            update_body = DietMealFeedbackUpdateRequest(
                feedback_type=body.feedback_type,
                eaten_at=body.eaten_at if "eaten_at" in body.model_fields_set else None,
                actual_items=body.actual_items,
            )
            return await update_recommended_meal(
                user_id, diet_meal_id, update_body, settings
            )
        if response.status_code == 400 and code == "P0001":
            if message == "diet meal not found for user":
                raise HTTPException(status_code=404, detail="Diet meal not found")
            if message in {
                "user_id and diet_meal_id are required",
                "invalid feedback_type",
                "eaten_at is required",
                "actual_items must be an array",
                "different_food requires actual_items",
                "actual food name and positive quantity are required",
            }:
                raise HTTPException(status_code=422, detail=message)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase recommended meal recording failed",
        )
    return response.json()


async def fetch_meal_logs(
    user_id: str,
    from_date: date,
    to_date: date,
    settings: Settings,
    *,
    client: httpx.AsyncClient | None = None,
    include_photos: bool = True,
) -> list[dict[str, Any]]:
    start = datetime(
        from_date.year,
        from_date.month,
        from_date.day,
        tzinfo=KST,
    ).astimezone(UTC)
    end_date = to_date + timedelta(days=1)
    end = datetime(
        end_date.year,
        end_date.month,
        end_date.day,
        tzinfo=KST,
    ).astimezone(UTC)
    params = {
        "select": (
            "meal_log_id,user_id,diet_meal_id,meal_type,source_type,eaten_at,"
            "status,note,created_at,updated_at,photo_storage_path"
        ),
        "user_id": f"eq.{user_id}",
        "status": "eq.recorded",
        "eaten_at": f"gte.{start.isoformat()}",
        "and": f"(eaten_at.lt.{end.isoformat()})",
        "order": "eaten_at.desc",
    }
    shared_client = client
    async with timed_http_client("meal_logs", shared_client) as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/meal_logs",
            headers=service_headers(settings),
            params=params,
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Supabase meal log query failed",
        )
    logs = response.json()
    log_ids = [row["meal_log_id"] for row in logs]
    items_by_log: dict[str, list[dict[str, Any]]] = defaultdict(list)
    async def load_items():
        if not log_ids:
            return
        async with timed_http_client("meal_log_items", shared_client) as client:
            item_response = await client.get(
                f"{settings.supabase_url}/rest/v1/meal_log_items",
                headers=service_headers(settings),
                params={
                    "select": (
                        "meal_log_item_id,meal_log_id,food_item_id,food_name,"
                        "brand_name,quantity,unit,calories,carbohydrates,protein,"
                        "fat,sequence_order"
                    ),
                    "meal_log_id": f"in.({','.join(log_ids)})",
                    "order": "sequence_order.asc",
                },
            )
        if not item_response.is_success:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Supabase meal log item query failed",
            )
        for item in item_response.json():
            items_by_log[item["meal_log_id"]].append(item)
    tasks = [load_items()]
    if include_photos:
        tasks.append(attach_photos(logs, user_id, settings, client=shared_client))
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return [{**log, "items": items_by_log[log["meal_log_id"]]} for log in logs]


def build_daily_nutrition_summary(
    target_date: date,
    recommendation: dict[str, Any] | None,
    logs: list[dict[str, Any]],
) -> dict[str, Any]:
    target = (recommendation or {}).get("recommendation") or {}
    consumed = {
        "calories": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "protein": Decimal("0"),
        "fat": Decimal("0"),
    }
    has_unknown_items = False
    for log in logs:
        for item in log.get("items", []):
            if any(item.get(key) is None for key in consumed):
                has_unknown_items = True
            for key in consumed:
                value = item.get(key)
                if value is not None:
                    consumed[key] += Decimal(str(value))

    def metric(key: str, target_key: str, unit: str) -> dict[str, Any]:
        target_value = target.get(target_key)
        return {
            "consumed": float(consumed[key]),
            "target": float(target_value) if target_value is not None else None,
            "unit": unit,
        }

    return {
        "date": target_date.isoformat(),
        "has_recommendation": recommendation is not None,
        "has_unknown_items": has_unknown_items,
        "recorded_meal_count": len(logs),
        "calories": metric("calories", "target_calories", "kcal"),
        "carbohydrates": metric("carbohydrates", "target_carbohydrates", "g"),
        "protein": metric("protein", "target_protein", "g"),
        "fat": metric("fat", "target_fat", "g"),
    }


def build_weekly_nutrition_summaries(
    week_start: date,
    recommendations_by_date: dict[date, dict[str, Any] | None],
    logs: list[dict[str, Any]],
) -> dict[date, dict[str, Any]]:
    """Apply the existing daily totals to seven Korean calendar days."""
    if week_start.weekday() != 0:
        raise ValueError("A nutrition week must start on Monday")
    logs_by_day = {week_start + timedelta(days=offset): [] for offset in range(7)}
    for log in logs:
        timestamp = log.get("eaten_at")
        if isinstance(timestamp, str):
            try:
                timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("Invalid meal log timestamp") from exc
        if not isinstance(timestamp, datetime) or timestamp.tzinfo is None:
            raise ValueError("Meal log timestamp requires a timezone")
        local_day = timestamp.astimezone(KST).date()
        if local_day in logs_by_day:
            logs_by_day[local_day].append(log)
    return {
        day: build_daily_nutrition_summary(
            day, recommendations_by_date.get(day), logs_by_day[day],
        )
        for day in logs_by_day
    }




async def health_document_purge_loop() -> None:
    offset = 0
    while True:
        await asyncio.sleep(60)
        try:
            result = await purge_pending_health_document_sources(get_settings(), offset=offset)
            offset = result["next_offset"]
        except Exception as exc:
            logger.warning("Health document purge queue unavailable: %s", type(exc).__name__)


async def health_score_refresh_loop() -> None:
    after_user_id = None
    while True:
        await asyncio.sleep(300)
        try:
            result = await refresh_deferred_health_assessments(
                get_settings(), after_user_id=after_user_id,
                weekly_diet_loader=load_health_score_weekly_diet,
            )
            after_user_id = result["next_after"]
        except Exception as exc:
            logger.warning("Deferred health assessment sweep unavailable: %s", type(exc).__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_model_config()  # Fail early on invalid opt-in configuration; no network call.
    get_food_image_settings()  # Validate optional generator config without calling it.
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        app.state.supabase_http_client = client
        posture_cleanup_task = None
        health_purge_task = None
        health_score_task = None
        cleanup_enabled = environment_flag(
            os.getenv("POSTURE_ANALYSIS_CLEANUP_ENABLED"),
            default=environment_flag(
                os.getenv("POSTURE_ANALYSIS_WRITE_ENABLED"), default=False),
        )
        if cleanup_enabled:
            posture_cleanup_task = asyncio.create_task(
                posture_cleanup_loop(client, get_settings()))
        if environment_flag(os.getenv("HEALTH_DOCUMENT_PURGE_RETRY_ENABLED"), default=True):
            health_purge_task = asyncio.create_task(health_document_purge_loop())
        if environment_flag(os.getenv("HEALTH_SCORE_REFRESH_ENABLED"), default=True):
            health_score_task = asyncio.create_task(health_score_refresh_loop())
        try:
            yield
        finally:
            if posture_cleanup_task is not None:
                posture_cleanup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await posture_cleanup_task
            if health_purge_task is not None:
                health_purge_task.cancel()
                with suppress(asyncio.CancelledError):
                    await health_purge_task
            if health_score_task is not None:
                health_score_task.cancel()
                with suppress(asyncio.CancelledError):
                    await health_score_task
            del app.state.supabase_http_client


api_docs_enabled = environment_flag(os.getenv("API_DOCS_ENABLED"), default=True)
app = FastAPI(
    title="Auto-Fit API",
    version="0.1.0",
    openapi_tags=[
        {"name": "Profile", "description": "프로필, 알레르기 및 온보딩"},
        {"name": "Health Analysis", "description": "종합 건강 분석 결과, 지표, 판정 기준 및 출처"},
        {"name": "health-documents", "description": "건강검진·인바디 파일 업로드, 동기 OCR, 결과 수정 및 확정 저장"},
        {"name": "Exercise", "description": "운동 선호도, 추천, 세션, 목표 및 진행 현황"},
        {"name": "Posture Analysis", "description": "자세 분석 진행 상태 및 완료 결과"},
        {"name": "Running", "description": "러닝 코스 검색, 경로 생성, GPS 세션 및 페이스"},
        {"name": "Community", "description": "피드, 클럽, 챌린지, 메시지 및 마일리지"},
        {"name": "Diet", "description": "식재료, 식단 추천, 영양 요약 및 식사 기록"},
        {"name": "Chat", "description": "건강 상담 채팅 및 답변·점수 미리보기"},
        {"name": "System", "description": "서버 상태 및 개발용 연동 테스트"},
    ],
    lifespan=lifespan,
    docs_url="/docs" if api_docs_enabled else None,
    redoc_url="/redoc" if api_docs_enabled else None,
    openapi_url="/openapi.json" if api_docs_enabled else None,
)


@app.exception_handler(HTTPException)
async def chat_http_error(request, exc):
    if request.url.path.startswith(("/api/chats", "/api/community")) and not isinstance(exc.detail, dict):
        code = "AUTH_REQUIRED" if exc.status_code == 401 else "DATA_SOURCE_ERROR"
        message = "로그인이 필요하거나 세션이 만료되었습니다." if exc.status_code == 401 else "요청을 처리하지 못했습니다."
        return JSONResponse(status_code=exc.status_code, content={"detail": {"code": code, "message": message, "fields": None}})
    if request.url.path.startswith("/api/health-documents"):
        codes = {401: "AUTH_REQUIRED", 404: "DOCUMENT_NOT_FOUND", 409: "OCR_NOT_READY", 413: "FILE_TOO_LARGE", 415: "UNSUPPORTED_FILE_TYPE", 422: "VALIDATION_ERROR", 502: "DATA_SOURCE_ERROR"}
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": exc.detail}
        return JSONResponse(status_code=exc.status_code, headers=exc.headers, content={"detail": {
            "code": detail.get("code", codes.get(exc.status_code, "REQUEST_FAILED")),
            "message": detail.get("message", "Request failed"), "fields": detail.get("fields"),
        }})
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def chat_validation_error(request, exc):
    # Never echo question text, tokens, health data, or arbitrary input.
    fields = [".".join(map(str, error["loc"])) for error in exc.errors()]
    if request.url.path.startswith(("/api/chats", "/api/health-documents", "/api/community")):
        return JSONResponse(status_code=422, content={"detail": {
            "code": "VALIDATION_ERROR", "message": "입력값을 확인해 주세요.",
            "fields": fields,
        }})
    return JSONResponse(
        status_code=422,
        content={"detail": {"message": "Invalid request", "fields": fields}},
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        os.getenv("FRONTEND_ORIGIN", "http://localhost:3000"),
        "http://localhost:8081",  # Approved Expo Web origin for the shared dev API.
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-AutoFit-Character"],
)
app.add_middleware(
    RequestBodyLimitMiddleware,
    max_bytes=parse_request_body_limit(os.getenv("MAX_REQUEST_BODY_BYTES")),
)
test_endpoints_enabled = environment_flag(os.getenv("ENABLE_TEST_ENDPOINTS"), default=True)
app.add_middleware(
    BlockedPathMiddleware,
    prefixes=() if test_endpoints_enabled else ("/api/test",),
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=parse_allowed_hosts(os.getenv("BACKEND_ALLOWED_HOSTS")),
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(DietTimingMiddleware)
app.add_middleware(SharedHttpClientMiddleware)
async def load_weekly_diet_context(user_id: str, settings: Settings) -> dict:
    """Use stored restrictions; never infer missing diagnoses or health statuses."""
    catalog, selected, preferences = await asyncio.gather(
        fetch_allergy_catalog(settings), fetch_user_allergies(user_id, settings),
        fetch_exercise_preferences(user_id, settings),
    )
    names = {row["allergy_type_id"]: row["name"] for row in catalog}
    allergens = []
    for row in selected:
        name = row.get("custom_name") or names.get(row.get("allergy_type_id"))
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(502, detail="Stored allergy could not be resolved")
        allergens.append(name.strip())
    return {
        "food_allergens": sorted(set(allergens)),
        "goal_type": preferences.get("goal_type") if preferences else None,
        "metric_statuses": {},
    }


async def load_weekly_diet_ai_context(user_id: str, settings: Settings) -> dict:
    """Add confirmed KDRI inputs only after the matching AI deployment is enabled."""
    context = await load_weekly_diet_context(user_id, settings)
    if not environment_flag(os.getenv("DIET_KDRI_ENABLED"), default=False):
        return context

    profile, (checkup, body), goal, diet_preferences = await asyncio.gather(
        fetch_profile(user_id, settings),
        fetch_latest_diet_measurements(user_id, settings),
        UserSettingsStore(settings, user_id).get_health_goal(),
        UserSettingsStore(settings, user_id).get_diet_preferences(),
    )
    try:
        nutrition_profile = build_nutrition_profile(profile, checkup, body)
    except ValueError:
        nutrition_profile = None
    context.update({
        "nutrition_profile": nutrition_profile,
        "reference_standard": "KDRI_2025",
        "health_goal": (
            {"goal_type": goal["goal_type"], "goal_text": goal.get("goal_text")}
            if goal else None
        ),
        "menu_style_preference": diet_preferences["menu_style_preference"] or "balanced",
        "metric_statuses": await fetch_diet_metric_statuses(user_id, settings, checkup, body),
    })
    return context


app.include_router(create_weekly_diet_router(
    get_current_user, get_settings, load_weekly_diet_context,
    load_weekly_diet_ai_context, require_adult_diet_profile,
))
app.include_router(create_weekly_feedback_router(
    get_current_user, get_settings, load_weekly_diet_context,
))
app.include_router(create_diet_rebalance_router(
    get_current_user, get_settings, load_weekly_diet_context,
))
app.include_router(create_weekly_rebalance_router(
    get_current_user, get_settings, load_weekly_diet_context,
    load_weekly_diet_ai_context, require_adult_diet_profile,
))
app.include_router(create_running_router(get_current_user, get_settings))
app.include_router(create_meal_photos_router(get_current_user, get_settings))
app.include_router(create_food_shots_router(get_current_user, get_settings))
app.include_router(create_account_deletion_router(get_current_user, get_settings))
app.include_router(create_community_router(get_current_user, get_settings))
app.include_router(create_user_settings_router(get_current_user, get_settings))
app.include_router(create_diet_preferences_router(get_current_user, get_settings))
app.include_router(create_health_report_router(get_current_user, get_settings))
app.include_router(create_habit_tier_router(get_current_user, get_settings))
app.include_router(create_analysis_popups_router(get_current_user, get_settings))
app.include_router(create_analysis_summary_router(get_current_user, get_settings))
app.include_router(create_posture_analysis_router(get_current_user, get_settings))
app.include_router(create_saved_workout_router(
    get_current_user, get_settings, enrich_saved_routine_items,
))
app.include_router(create_running_sessions_router(get_current_user, get_settings))


async def load_health_score_weekly_diet(user_id: str, settings: Settings) -> dict[str, Any] | None:
    today = datetime.now(KST).date()
    start = today - timedelta(days=today.weekday())
    days = [start + timedelta(days=offset) for offset in range(7)]
    results = await asyncio.gather(
        *(fetch_diet_recommendation(user_id, settings, day, include_details=False) for day in days),
        fetch_meal_logs(user_id, start, days[-1], settings, include_photos=False),
        return_exceptions=True,
    )
    if any(isinstance(result, BaseException) for result in results):
        return None
    try:
        summaries = build_weekly_nutrition_summaries(
            start, dict(zip(days, results[:-1])), results[-1],
        )
    except (ValueError, TypeError, ArithmeticError):
        return None
    return weekly_diet_score_context(list(summaries.values()))


async def generate_health_assessment_after_confirmation(user_id: str, settings: Settings) -> dict[str, Any]:
    return await generate_confirmed_health_assessment(
        user_id, settings, weekly_diet_loader=load_health_score_weekly_diet,
    )


app.include_router(
    create_health_documents_router(
        current_user_dependency=get_current_user,
        settings_dependency=get_settings,
        analysis_generator=generate_health_assessment_after_confirmation,
    )
)


@app.get("/health", tags=["System"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/internal/diet-refresh", tags=["System"], include_in_schema=False)
async def trigger_daily_diet_refresh(
    x_cron_token: Annotated[str | None, Header()] = None,
) -> dict[str, int | bool]:
    expected_token = os.getenv("DIET_REFRESH_CRON_TOKEN", "")
    if not expected_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Diet refresh scheduler is not configured",
        )
    if not x_cron_token or not secrets.compare_digest(x_cron_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid scheduler credentials",
        )

    # Import lazily because the CLI entry point reuses functions from this module.
    from backend.app.diet_refresh import refresh_daily_diets

    succeeded, failed = await refresh_daily_diets()
    # The run finished, so a 5xx would only make the scheduler repeat it. The body reports failures.
    return {"ok": failed == 0, "succeeded": succeeded, "failed": failed}


@app.post("/api/test/roundtrip", tags=["System"])
async def roundtrip(
    body: RoundtripRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    profile = await fetch_profile(user.id, settings)
    return {
        "ok": True,
        "message": body.message,
        "received_at": datetime.now(UTC).isoformat(),
        "user_id": user.id,
        "profile": profile,
    }


@app.get("/api/home", tags=["Profile"], response_model=HomeResponse)
async def get_home(
    request: Request,
    response: Response,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> HomeResponse:
    response.headers["Cache-Control"] = "no-store"
    shared_client = getattr(request.app.state, "supabase_http_client", None)
    async with client_scope(shared_client) as client:
        profile, rows = await asyncio.gather(
            fetch_profile(user.id, settings, client),
            fetch_scores(settings.supabase_url, service_headers(settings), user.id, client),
        )
    return build_home_response(profile, rows)


@app.get("/api/health/scores/history", tags=["Health Analysis"],
         response_model=list[HealthScoreHistoryItem])
async def get_health_score_history(
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=50)] = 12,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> list[HealthScoreHistoryItem]:
    response.headers["Cache-Control"] = "no-store"
    client = getattr(request.app.state, "supabase_http_client", None)
    rows = await fetch_scores(
        settings.supabase_url, service_headers(settings), user.id, client, limit=limit,
    )
    return [HealthScoreHistoryItem(
        health_assessment_id=row.health_assessment_id,
        assessed_at=row.assessed_at,
        measured_on=row.assessed_at.astimezone(KST).date(),
        score=float(row.overall_score),
    ) for row in rows]


@app.get("/api/profile", tags=["Profile"])
async def get_profile(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    profile, exercise_preferences = await asyncio.gather(
        fetch_profile(user.id, settings),
        fetch_exercise_preferences(user.id, settings),
    )
    return {
        "profile": profile,
        "exercise_preferences": exercise_preferences,
    }


@app.patch("/api/profile", tags=["Profile"])
async def save_profile(
    body: ProfileUpdateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    updates = body.model_dump(mode="json", exclude_unset=True)
    profile = await update_profile(user.id, updates, settings)
    return {"ok": True, "profile": profile}


@app.get("/api/allergies", tags=["Profile"])
async def get_allergies(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    catalog, selected = await asyncio.gather(
        fetch_allergy_catalog(settings),
        fetch_user_allergies(user.id, settings),
    )
    return {"catalog": catalog, "selected": selected}


@app.put("/api/allergies", tags=["Profile"])
async def save_allergies(
    body: AllergySelectionRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    selected = await replace_user_allergies(user.id, body, settings)
    return {"ok": True, "selected": selected}


@app.get("/api/onboarding/status", tags=["Profile"], response_model=OnboardingStatusResponse)
async def get_onboarding_status(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> OnboardingStatusResponse:
    try:
        profile = await fetch_profile(user.id, settings)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
        return OnboardingStatusResponse(completed=False)
    return OnboardingStatusResponse(completed=bool(profile.get("onboarding_completed_at")))


@app.post("/api/onboarding/complete", tags=["Profile"])
async def complete_onboarding(
    body: CompleteOnboardingRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    profile = await fetch_profile(user.id, settings)
    if profile.get("onboarding_completed_at"):
        return {"ok": True, "already_completed": True, "profile": profile}

    required_fields = ("name", "birth_date", "gender")
    missing_fields = [field for field in required_fields if not profile.get(field)]
    if missing_fields:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Required profile fields are missing",
                "fields": missing_fields,
            },
        )

    if not await fetch_exercise_preferences(user.id, settings):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Required exercise preferences are missing",
                "fields": ["exercise_preferences"],
            },
        )

    completed_at = datetime.now(UTC).isoformat()
    completed_profile = await update_profile(
        user.id,
        {"onboarding_completed_at": completed_at},
        settings,
    )
    return {
        "ok": True,
        "already_completed": False,
        "profile": completed_profile,
    }


@app.get("/api/exercise/preferences", tags=["Exercise"])
async def get_exercise_preferences(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    preferences = await fetch_exercise_preferences(user.id, settings)
    return {"preferences": preferences}


@app.put("/api/exercise/preferences", tags=["Exercise"])
async def save_exercise_preferences(
    body: ExercisePreferencesRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    preferences = await upsert_exercise_preferences(user.id, body, settings)
    return {"ok": True, "preferences": preferences}


@app.get("/api/exercise/recommendation-contexts/latest", tags=["Exercise"])
async def get_latest_exercise_recommendation_context(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    context = await fetch_latest_exercise_context(user.id, settings)
    return {"context": context}


@app.post("/api/exercise/recommendation-contexts", tags=["Exercise"])
async def save_exercise_recommendation_context(
    body: ExerciseRecommendationContextRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    context = await create_exercise_context(user.id, body, settings)
    return {"ok": True, "context": context}


@app.get("/api/exercise/recommendations/latest", tags=["Exercise"])
async def get_latest_exercise_recommendation(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await fetch_latest_exercise_recommendation(user.id, settings)
    if result:
        recommendation_id = result["recommendation"]["exercise_recommendation_id"]
        if (os.getenv("EXERCISE_GIF_BASE_URL", "").strip()
                or os.getenv("EXERCISE_GIF_BUCKET", "").strip()):
            context, profile = await asyncio.gather(
                fetch_exercise_context_for_recommendation(user.id, recommendation_id, settings),
                fetch_profile(user.id, settings),
            )
        else:
            context = await fetch_exercise_context_for_recommendation(
                user.id, recommendation_id, settings,
            )
            profile = None
        result["context"] = context
        result = await attach_exercise_gif_urls(result, context or {}, profile if context else None)
    return {"generator": result["recommendation"].get("generator") if result else None,
            "result": result}


@app.post("/api/exercise/recommendations/generate", tags=["Exercise"])
async def generate_exercise_recommendation(
    body: GenerateExerciseRecommendationRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    outcome = await prepare_exercise_routine(user.id, settings, generate=True)
    if "exercise_preferences" in outcome["missing"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Exercise preferences are required before generating a recommendation",
        )
    if "recommendation_context" in outcome["missing"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A new exercise recommendation context is required",
        )
    return {"ok": True, "generator": outcome["generator"], "result": outcome["result"]}


@app.post("/api/exercise/sessions/start", tags=["Exercise"])
async def start_ai_exercise_session(
    body: StartExerciseSessionRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    latest = await fetch_latest_exercise_recommendation(user.id, settings)
    if (not latest or latest["recommendation"].get("generator") != "auto-fit-ai"
            or latest["recommendation"]["status"] != "active"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active exercise recommendation is required",
        )
    payload = {
        "p_user_id": user.id,
        "p_recommendation_id": latest["recommendation"]["exercise_recommendation_id"],
    }
    plan_sessions = latest.get("plan_sessions") or []
    requested_id = str(body.plan_session_id) if body.plan_session_id else None
    selected = next(
        (plan for plan in plan_sessions if plan["exercise_plan_session_id"] == requested_id),
        None,
    ) if requested_id else next(
        (plan for plan in plan_sessions if plan["status"] not in {"completed", "stopped", "skipped"}),
        None,
    )
    if not selected or selected["status"] in {"completed", "stopped", "skipped"}:
        raise HTTPException(409, detail="An available exercise plan session is required")
    payload["p_plan_session_id"] = selected["exercise_plan_session_id"]
    result = await call_exercise_session_rpc("start_exercise_plan_session", payload, settings)
    if not result.get("items"):
        return {"ok": True, "result": result}
    try:
        context, profile = await asyncio.gather(
            fetch_exercise_context_for_recommendation(user.id, payload["p_recommendation_id"], settings),
            fetch_profile(user.id, settings),
        )
        await attach_exercise_gif_urls(result, context or {}, profile)
    except Exception:
        # Starting the session already succeeded; a missing voice asset must not
        # make the client retry a state-changing request.
        logger.warning("Exercise session started without a voice asset")
        mark_voice_guides_unavailable(result.get("items") or [])
    return {"ok": True, "result": result}


@app.post("/api/exercise/sessions/{session_id}/items/{item_id}", tags=["Exercise"])
async def record_exercise_item_result(
    session_id: UUID,
    item_id: UUID,
    body: ExerciseItemResultRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    source = await fetch_owned_exercise_session_source(user.id, str(session_id), settings)
    rpc_name = ("record_saved_routine_item_result"
                if source.get("user_workout_routine_id") else "record_exercise_item_result")
    result = await call_exercise_session_rpc(
        rpc_name,
        {
            "p_user_id": user.id,
            "p_session_id": str(session_id),
            "p_item_id": str(item_id),
            **{
                f"p_{key}": value
                for key, value in body.model_dump(mode="json").items()
            },
        },
        settings,
    )
    return {"ok": True, "result": result}


@app.post("/api/exercise/sessions/{session_id}/complete", tags=["Exercise"])
async def complete_exercise_session(
    session_id: UUID,
    body: CompleteExerciseSessionRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await call_exercise_session_rpc(
        "complete_exercise_session",
        {"p_user_id": user.id, "p_session_id": str(session_id)},
        settings,
    )
    return {"ok": True, "result": result}


@app.post("/api/exercise/sessions/{session_id}/stop", tags=["Exercise"])
async def stop_exercise_session(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await call_stop_exercise_session_rpc(user.id, str(session_id), settings)
    return {"ok": True, "result": result}


@app.get("/api/exercise/sessions/latest", tags=["Exercise"])
async def get_latest_exercise_session(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await fetch_latest_exercise_session(user.id, settings)
    return {"result": result}


@app.get("/api/exercise/saved-routines/sessions/latest", tags=["Exercise"])
async def get_latest_saved_routine_session(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await fetch_latest_exercise_session(user.id, settings, source="saved_routine")
    if result:
        await enrich_saved_routine_items(user.id, settings, result, True)
    return {"result": result}


@app.post("/api/exercise/sessions/{session_id}/discomfort", tags=["Exercise"])
async def record_exercise_discomfort(
    session_id: UUID,
    body: ExerciseDiscomfortRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    source = await fetch_owned_exercise_session_source(user.id, str(session_id), settings)
    saved_routine = bool(source.get("user_workout_routine_id"))
    if saved_routine and body.action_taken == "adjust":
        raise HTTPException(409, detail={"code": "SAVED_ROUTINE_ADJUSTMENT_UNAVAILABLE"})
    result = await call_exercise_session_rpc(
        "record_saved_routine_discomfort" if saved_routine else "record_exercise_discomfort",
        {
            "p_user_id": user.id,
            "p_session_id": str(session_id),
            "p_item_id": str(body.exercise_item_id) if body.exercise_item_id else None,
            "p_symptom_type": body.symptom_type,
            "p_severity": body.severity,
            "p_body_areas": body.body_areas,
            "p_detail": body.detail,
            "p_action_taken": body.action_taken,
        },
        settings,
    )
    return {"ok": True, "result": result}


@app.get("/api/exercise/sessions/{session_id}/discomfort", tags=["Exercise"])
async def get_exercise_discomfort(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    logs = await fetch_exercise_discomfort_logs(user.id, str(session_id), settings)
    return {"logs": logs}


@app.put("/api/exercise/sessions/{session_id}/feedback", tags=["Exercise"])
async def put_exercise_session_feedback(
    session_id: UUID,
    body: ExerciseSessionFeedbackRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    feedback = await save_exercise_session_feedback(
        user.id, str(session_id), body, settings
    )
    return {"ok": True, "feedback": feedback}


@app.get("/api/exercise/sessions/{session_id}/feedback", tags=["Exercise"])
async def get_exercise_session_feedback(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    feedback = await fetch_exercise_session_feedback(
        user.id, str(session_id), settings
    )
    return {"feedback": feedback}


def get_exercise_analysis_limiter(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ChatRateLimiter:
    return ChatRateLimiter(settings.supabase_url, service_headers(settings), user.id)


@app.get("/api/exercise/sessions/{session_id}/analysis", tags=["Exercise"])
async def get_exercise_session_analysis(
    session_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    limiter: ChatRateLimiter = Depends(get_exercise_analysis_limiter),
) -> dict[str, Any]:
    result = await fetch_exercise_session_result(user.id, str(session_id), settings)
    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exercise session not found",
        )
    if result["session"].get("user_workout_routine_id"):
        raise HTTPException(409, detail={"code": "SAVED_ROUTINE_ANALYSIS_UNAVAILABLE"})
    require_exercise_ai_access(user.id)
    recommendation_id = result["session"].get("exercise_recommendation_id")
    generator = await fetch_exercise_recommendation_generator(
        user.id, recommendation_id, settings,
    ) if recommendation_id else None
    if generator != "auto-fit-ai":
        raise HTTPException(409, detail="Archived exercise sessions are read-only")
    try:
        ai_payload, metrics, feedback_summary = build_analysis_input(result)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        ) from error
    input_hash = analysis_input_hash(ai_payload)
    async with EXERCISE_ANALYSIS_LOCKS[(user.id, str(session_id))]:
        analysis = await fetch_cached_exercise_analysis(
            user.id, str(session_id), input_hash, settings,
        )
        if analysis is None:
            try:
                config = get_ai_server_config()
            except ValueError:
                raise HTTPException(503, detail={"code": "AI_CONFIGURATION_ERROR"}) from None
            if config is None:
                raise HTTPException(503, detail={"code": "AI_DISABLED"})
            await limiter.check("answers")
            try:
                ai_response = await AIServerClient(config).post(
                    AIEndpoint.EXERCISE_ANALYSIS, ai_payload,
                )
            except AIServerError as exc:
                error_status = 503 if exc.code in {
                    "AI_UNAVAILABLE", "AI_TIMEOUT", "AI_CONNECTION_ERROR"
                } else 502
                raise HTTPException(error_status, detail={"code": exc.code}) from None
            try:
                analysis = build_public_analysis(
                    ai_response, metrics, feedback_summary,
                    has_discomfort_event=bool(result.get("discomfort_logs")),
                )
            except ValueError:
                raise HTTPException(502, detail={"code": "AI_EXERCISE_ANALYSIS_INVALID_RESPONSE"}) from None
            await save_cached_exercise_analysis(
                user.id, str(session_id), input_hash, analysis, settings,
            )
    return {"analysis": analysis, "result": result}


@app.get("/api/exercise/goals/active", tags=["Exercise"])
async def get_active_exercise_goal(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    goal = await fetch_active_exercise_goal(user.id, settings)
    return {"goal": goal}


@app.put("/api/exercise/goals/active", tags=["Exercise"])
async def put_active_exercise_goal(
    body: ExerciseGoalRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    goal = await save_active_exercise_goal(user.id, body, settings)
    return {"ok": True, "goal": goal}


@app.get("/api/exercise/history", tags=["Exercise"])
async def get_exercise_history(
    from_date: date,
    to_date: date,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if from_date > to_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="from_date must be on or before to_date",
        )
    if (to_date - from_date).days > 366:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Exercise history range cannot exceed 367 days",
        )
    history = await fetch_exercise_history(user.id, from_date, to_date, settings)
    history = await enrich_exercise_history_with_recommendation_state(
        history, user.id, settings,
    )
    history = await enrich_exercise_history_with_body_regions(history, settings)
    return {
        "period": {"from": from_date.isoformat(), "to": to_date.isoformat()},
        "count": len(history),
        "history": history,
    }


@app.get("/api/exercise/progress", tags=["Exercise"])
async def get_exercise_progress(
    period: Literal["week", "month", "three_months"] = Query(default="month"),
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    from_date, to_date = exercise_progress_range(period)
    goal, history = await asyncio.gather(
        fetch_active_exercise_goal(user.id, settings),
        fetch_exercise_history(user.id, from_date, to_date, settings),
    )
    category_map = await fetch_exercise_category_map(history, settings)
    return {
        "progress": build_exercise_progress(
            goal, history, category_map, from_date, to_date
        )
    }


@app.get("/api/exercise/summary", tags=["Exercise"])
async def get_exercise_summary(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    sessions = await fetch_completed_exercise_sessions(user.id, settings)
    return {"summary": build_exercise_summary(sessions)}


@app.get("/api/diet/inventory", tags=["Diet"])
async def get_diet_inventory(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    inventory = await fetch_food_inventory(user.id, settings)
    return {"count": len(inventory), "inventory": inventory}


@app.post(
    "/api/diet/inventory",
    status_code=status.HTTP_201_CREATED,
    tags=["Diet"],
)
async def post_diet_inventory(
    body: FoodInventoryCreateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    item = await create_food_inventory_item(user.id, body, settings)
    return {"ok": True, "item": item}


@app.patch("/api/diet/inventory/{inventory_id}", tags=["Diet"])
async def patch_diet_inventory(
    inventory_id: UUID,
    body: FoodInventoryUpdateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    item = await update_food_inventory_item(
        user.id,
        str(inventory_id),
        body,
        settings,
    )
    return {"ok": True, "item": item}


@app.delete(
    "/api/diet/inventory/{inventory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Diet"],
)
async def delete_diet_inventory(
    inventory_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    await delete_food_inventory_item(user.id, str(inventory_id), settings)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def current_allergy_names(user_id: str, settings: Settings) -> list[str]:
    catalog, selected = await asyncio.gather(
        fetch_allergy_catalog(settings),
        fetch_user_allergies(user_id, settings),
    )
    return resolve_daily_allergy_names(selected, catalog)


def annotate_saved_diet_allergies(
    result: dict[str, Any] | None, allergies: list[str]
) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        **result,
        "meals": [
            {**meal, "allergy_safety": meal_safety(
                meal, allergies, result.get("recommendation", {}).get("allergy_context")
            )}
            for meal in result.get("meals") or []
        ],
    }


def raise_saved_meal_allergy_conflict() -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "DIET_MEAL_ALLERGY_CONFLICT",
            "message": "현재 알레르기와 충돌하는 추천 식단입니다.",
        },
    )


def raise_saved_meal_allergy_unverified() -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "DIET_MEAL_ALLERGY_UNVERIFIED",
            "message": "저장된 식단의 알레르기 정보를 확인할 수 없습니다.",
        },
    )


def check_saved_meal_allergy_rpc_error(error: Any) -> None:
    if not isinstance(error, dict) or error.get("code") != "P0001":
        return
    if error.get("message") == "DIET_MEAL_ALLERGY_CONFLICT":
        raise_saved_meal_allergy_conflict()
    if error.get("message") == "DIET_MEAL_ALLERGY_UNVERIFIED":
        raise_saved_meal_allergy_unverified()


def reject_conflicting_saved_meal(
    meal: dict[str, Any], allergies: list[str], saved_allergies: list[str] | None = None
) -> None:
    state = meal_safety(meal, allergies, saved_allergies)["status"]
    if state in {"conflict", "context_changed"}:
        raise_saved_meal_allergy_conflict()
    if state == "context_unverified":
        raise_saved_meal_allergy_unverified()


async def reject_conflicting_eaten_feedback(
    user_id: str, diet_meal_id: str, settings: Settings
) -> None:
    context = await fetch_diet_meal_context(user_id, diet_meal_id, settings)
    reject_conflicting_saved_meal(
        context["meal"], await current_allergy_names(user_id, settings),
        context["recommendation"].get("allergy_context"),
    )


@app.get("/api/diet/recommendations", tags=["Diet"])
async def get_diet_recommendation_by_date(
    recommendation_date: Annotated[date, Query(alias="date")],
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    request: Request = None,
) -> dict[str, Any]:
    result = await fetch_diet_recommendation(
        user.id,
        settings,
        recommendation_date,
        client=getattr(request.app.state, "supabase_http_client", None) if request else None,
    )
    if result and result.get("meals"):
        result = annotate_saved_diet_allergies(
            result, await current_allergy_names(user.id, settings)
        )
    return {"result": result}


@app.get("/api/diet/recommendations/latest", tags=["Diet"])
async def get_latest_diet_recommendation(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    result = await fetch_latest_diet_recommendation(user.id, settings)
    if result and result.get("meals"):
        result = annotate_saved_diet_allergies(
            result, await current_allergy_names(user.id, settings)
        )
    return {"result": result}


@app.get("/api/diet/meals/{diet_meal_id}/recipe", tags=["Diet"])
async def get_diet_meal_recipe(
    diet_meal_id: UUID,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    request: Request = None,
) -> dict[str, Any]:
    """Generate and save an owned daily meal's recipe on first read."""
    context = await fetch_diet_meal_context(user.id, str(diet_meal_id), settings)
    latest = await load_weekly_diet_context(user.id, settings)
    reject_conflicting_saved_meal(
        context["meal"], latest["food_allergens"],
        context["recommendation"].get("allergy_context"),
    )
    payload = daily_recipe_request(context, latest["food_allergens"])
    fingerprint = daily_source_fingerprint(payload)
    client = getattr(request.app.state, "supabase_http_client", None) if request else None

    def public_safe_recipe(row: dict) -> dict | None:
        if recipe_conflicts(row, latest["food_allergens"]):
            raise_saved_meal_allergy_conflict()
        if not recipe_ingredients_complete(row, latest["food_allergens"]):
            raise HTTPException(409, detail={
                "code": "DIET_RECIPE_INGREDIENTS_UNVERIFIED",
                "message": "레시피의 전체 재료를 확인할 수 없어 제공하지 않습니다.",
            })
        return _public_diet_recipe(row)

    async def read_snapshot() -> dict | None:
        async with timed_http_client("recipe", client) as http_client:
            response = await http_client.get(
                f"{settings.supabase_url}/rest/v1/diet_recipe_snapshots",
                headers=service_headers(settings),
                params={
                    "select": "diet_recipe_snapshot_id,diet_meal_id,title,description,servings,prep_minutes,ingredients,steps,generator,created_at,source_fingerprint,recipe_response",
                    "user_id": f"eq.{user.id}",
                    "diet_meal_id": f"eq.{diet_meal_id}",
                    "limit": "1",
                },
            )
        if not response.is_success:
            raise HTTPException(502, detail="Supabase diet recipe query failed")
        try:
            rows = response.json()
        except ValueError:
            rows = None
        if not isinstance(rows, list) or len(rows) > 1:
            raise HTTPException(502, detail="Invalid diet recipe response")
        return rows[0] if rows else None

    existing = await read_snapshot()
    if (existing and existing.get("source_fingerprint") == fingerprint
            and not has_unavailable_recipe(existing.get("recipe_response"))):
        return {"recipe": public_safe_recipe(existing)}

    ai = get_weekly_ai_client()
    await ChatRateLimiter(
        settings.supabase_url, service_headers(settings), user.id
    ).check("answers")
    reply = await call_ai(ai, AIEndpoint.RECIPE, payload, RecipeReply)
    validate_recipe_reply(payload, reply)
    current_context = await fetch_diet_meal_context(user.id, str(diet_meal_id), settings)
    current_latest = await load_weekly_diet_context(user.id, settings)
    if daily_source_fingerprint(
        daily_recipe_request(current_context, current_latest["food_allergens"])
    ) != fingerprint:
        raise HTTPException(409, detail="Diet meal changed while generating its recipe")

    # A failed item must remain retryable when recipe generation recovers.
    if has_unavailable_recipe(reply):
        return {"recipe": None}

    snapshot_data = {
        "source_fingerprint": fingerprint,
        **snapshot_fields(reply),
    }
    if recipe_conflicts(snapshot_data, latest["food_allergens"]):
        raise_saved_meal_allergy_conflict()
    async with timed_http_client("recipe", client) as http_client:
        if existing:
            params = {"user_id": f"eq.{user.id}", "select": "*"}
            params["diet_recipe_snapshot_id"] = f"eq.{existing['diet_recipe_snapshot_id']}"
            old_fingerprint = existing.get("source_fingerprint")
            params["source_fingerprint"] = (
                f"eq.{old_fingerprint}" if old_fingerprint else "is.null"
            )
            response = await http_client.patch(
                f"{settings.supabase_url}/rest/v1/diet_recipe_snapshots",
                headers=service_headers(settings, return_representation=True),
                params=params,
                json=snapshot_data,
            )
        else:
            response = await http_client.post(
                f"{settings.supabase_url}/rest/v1/diet_recipe_snapshots",
                headers=service_headers(settings, return_representation=True),
                params={"select": "*"},
                json={"user_id": user.id, "diet_meal_id": str(diet_meal_id), **snapshot_data},
            )
    if not response.is_success:
        try:
            error = response.json()
        except ValueError:
            error = None
        if not isinstance(error, dict) or error.get("code") != "23505":
            raise HTTPException(502, detail="Supabase diet recipe save failed")
        saved = await read_snapshot()
        if (saved and saved.get("source_fingerprint") == fingerprint
                and not has_unavailable_recipe(saved.get("recipe_response"))):
            return {"recipe": public_safe_recipe(saved)}
        raise HTTPException(409, detail="Diet recipe changed while saving")
    try:
        saved_rows = response.json()
    except ValueError:
        saved_rows = None
    if not isinstance(saved_rows, list) or len(saved_rows) > 1:
        raise HTTPException(502, detail="Invalid diet recipe save response")
    if not saved_rows:
        saved = await read_snapshot()
        if (saved and saved.get("source_fingerprint") == fingerprint
                and not has_unavailable_recipe(saved.get("recipe_response"))):
            return {"recipe": public_safe_recipe(saved)}
        raise HTTPException(409, detail="Diet recipe changed while saving")
    return {"recipe": public_safe_recipe(saved_rows[0])}


def _public_diet_recipe(row: dict) -> dict | None:
    if not row.get("ingredients") and not row.get("steps"):
        return None
    return {key: row.get(key) for key in (
        "diet_recipe_snapshot_id", "diet_meal_id", "title", "description", "servings",
        "prep_minutes", "ingredients", "steps", "generator", "created_at",
    )}


async def weekly_target_recommendation(user_id: str, settings: Settings,
                                       week_start: date) -> dict[str, Any]:
    plan = await WeeklyDietStore(settings, user_id).get(week_start=week_start)
    if plan is None:
        raise HTTPException(404, detail={"code": "WEEKLY_DIET_NOT_FOUND"})
    target = plan["result"].get("daily_target")
    if target is None:
        raise HTTPException(409, detail={"code": "DIET_TARGET_UNAVAILABLE"})
    return {"recommendation": {
        "target_calories": target["calories_kcal"],
        "target_carbohydrates": target["carbohydrate_g"],
        "target_protein": target["protein_g"],
        "target_fat": target["fat_g"],
    }}


@app.get("/api/diet/nutrition-summary", tags=["Diet"],
         response_model=DailyNutritionSummaryResponse)
async def get_diet_nutrition_summary(
    target_date: Annotated[date, Query(alias="date")],
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    request: Request = None,
    source: Literal["daily", "weekly"] = "daily",
) -> dict[str, Any]:
    client = getattr(request.app.state, "supabase_http_client", None) if request else None
    results = await asyncio.gather(
        (weekly_target_recommendation(
            user.id, settings, target_date - timedelta(days=target_date.weekday()),
        ) if source == "weekly" else fetch_diet_recommendation(
            user.id, settings, target_date, client=client, include_details=False,
        )),
        fetch_meal_logs(user.id, target_date, target_date, settings,
                        client=client, include_photos=False),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException):
            raise result
    recommendation, logs = results
    return {
        "summary": build_daily_nutrition_summary(
            target_date,
            recommendation,
            logs,
        )
    }


@app.get("/api/diet/summary/weekly", tags=["Diet"],
         response_model=WeeklyNutritionSummaryResponse)
async def get_weekly_diet_summary(
    start: date,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    request: Request = None,
    source: Literal["daily", "weekly"] = "daily",
) -> dict[str, Any]:
    if start.weekday() != 0:
        raise HTTPException(422, detail={"code": "INVALID_WEEK_START"})
    try:
        next_monday = start + timedelta(days=7)
        days = [start + timedelta(days=offset) for offset in range(7)]
    except OverflowError:
        raise HTTPException(422, detail={"code": "INVALID_WEEK_START"}) from None
    client = getattr(request.app.state, "supabase_http_client", None) if request else None
    recommendations = (
        await weekly_target_recommendation(user.id, settings, start)
        if source == "weekly" else None
    )
    daily_calls = (
        [fetch_diet_recommendation(user.id, settings, day,
                                   client=client, include_details=False) for day in days]
        if source == "daily" else []
    )
    results = await asyncio.gather(
        *daily_calls,
        fetch_meal_logs(user.id, start, next_monday - timedelta(days=1), settings,
                        client=client, include_photos=False),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException):
            raise result
    by_date = ({day: recommendations for day in days} if source == "weekly"
               else dict(zip(days, results[:-1])))
    summaries = build_weekly_nutrition_summaries(start, by_date, results[-1])
    return {"days": list(summaries.values())}


@app.post("/api/diet/recommendations/generate", tags=["Diet"])
async def generate_diet_recommendation(
    body: GenerateDietRecommendationRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    await require_adult_diet_profile(user.id, settings)
    target_date = datetime.now(KST).date()
    observed = await fetch_diet_recommendation(user.id, settings, target_date)
    lock = DIET_GENERATION_LOCKS[(user.id, target_date)]
    async with lock:
        previous = await fetch_diet_recommendation(user.id, settings, target_date)
        observed_id = (
            observed["recommendation"]["diet_recommendation_id"] if observed else None
        )
        previous_id = (
            previous["recommendation"]["diet_recommendation_id"] if previous else None
        )
        if previous_id != observed_id:
            if previous and previous.get("meals"):
                previous = annotate_saved_diet_allergies(
                    previous, await current_allergy_names(user.id, settings)
                )
            return {
                "ok": True,
                "generator": "mixed_ai_v1",
                "reused_concurrent_result": True,
                "result": previous,
            }

        inventory, catalog, selected, food_catalog, previous_before = await asyncio.gather(
            fetch_food_inventory(user.id, settings),
            fetch_allergy_catalog(settings),
            fetch_user_allergies(user.id, settings),
            fetch_food_catalog(settings),
            fetch_diet_recommendation(
                user.id, settings, None,
                latest_date=target_date - timedelta(days=1),
            ),
        )
        allergy_names = resolve_daily_allergy_names(selected, catalog)
        try:
            plan = await build_daily_diet_recommendation_plan(
                user.id,
                inventory,
                allergy_names,
                food_catalog,
                target_date=target_date,
                avoid_food_names=(
                    representative_food_names(previous)
                    + representative_food_names(previous_before)
                ),
                avoid_meal_food_names=meal_food_name_groups(
                    previous, previous_before
                ),
            )
        except DietAIUnavailable as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI diet generator is temporarily unavailable",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Food catalog cannot build a mixed diet recommendation",
            ) from exc
        await assign_menu_images(plan["meals"], settings)
        await generate_missing_menu_images(plan["meals"], settings)
        plan["allergy_context"] = allergy_names
        await create_diet_recommendation(user.id, plan, settings)
        result = await fetch_diet_recommendation(user.id, settings, target_date)
        return {
            "ok": True,
            "generator": "mixed_ai_v1",
            "reused_concurrent_result": False,
            "result": annotate_saved_diet_allergies(result, allergy_names),
        }


@app.post(
    "/api/diet/meals/{diet_meal_id}/regenerate",
    tags=["Diet"],
    response_model=RegenerateDietMealResponse,
)
async def regenerate_recommended_diet_meal(
    diet_meal_id: UUID,
    body: RegenerateDietMealRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> RegenerateDietMealResponse:
    await require_adult_diet_profile(user.id, settings)
    context = await fetch_diet_meal_context(user.id, str(diet_meal_id), settings)
    if (
        context["recommendation"].get("status") != "active"
        or context["meal"].get("status") != "recommended"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Diet meal cannot be regenerated in its current state",
        )

    inventory, catalog, selected, food_catalog = await asyncio.gather(
        fetch_food_inventory(user.id, settings),
        fetch_allergy_catalog(settings),
        fetch_user_allergies(user.id, settings),
        fetch_food_catalog(settings),
    )
    allergy_names = resolve_daily_allergy_names(selected, catalog)
    saved_allergies = context["recommendation"].get("allergy_context")
    if allergy_names and saved_allergies is None:
        raise_saved_meal_allergy_unverified()
    if saved_allergies is not None and not set(allergy_names).issubset(saved_allergies):
        raise_saved_meal_allergy_conflict()
    resolved_inventory = resolve_safe_inventory_items(
        inventory, food_catalog, allergy_names
    )
    inventory_names = list(
        dict.fromkeys(row["custom_name"] for row in resolved_inventory)
    )
    try:
        replacement = await generate_regenerated_meal(
            context["meal"],
            allergy_names,
            request_model,
            inventory_names,
        )
        used_ingredients = find_used_inventory_items(
            [replacement], resolved_inventory
        )
        if resolved_inventory and not used_ingredients:
            raise DietAIUnavailable(
                "AI diet generator did not use available inventory"
            )
        replacement["used_ingredients"] = used_ingredients
    except DietAIUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI diet generator is temporarily unavailable",
        ) from exc

    await assign_menu_images([replacement], settings)
    await generate_missing_menu_images([replacement], settings)
    meal = await regenerate_diet_meal(
        user.id,
        str(diet_meal_id),
        replacement,
        settings,
        allergy_names,
    )
    meal["image_source"] = replacement.get("image_source")
    meal["image_generation_status"] = replacement.get("image_generation_status")
    meal["image_generation_required"] = replacement.get(
        "image_generation_required", False
    )
    return RegenerateDietMealResponse(
        ok=True,
        generator="ai_v1",
        meal=meal,
        used_ingredients=used_ingredients,
    )


@app.post("/api/diet/meals/{diet_meal_id}/feedback", tags=["Diet"])
async def post_diet_meal_feedback(
    diet_meal_id: UUID,
    body: DietMealFeedbackRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.feedback_type == "eaten":
        await reject_conflicting_eaten_feedback(
            user.id, str(diet_meal_id), settings
        )
    result = await record_recommended_meal(
        user.id, str(diet_meal_id), body, settings
    )
    return {"ok": True, "result": result}


@app.patch("/api/diet/meals/{diet_meal_id}/feedback", tags=["Diet"])
async def patch_diet_meal_feedback(
    diet_meal_id: UUID,
    body: DietMealFeedbackUpdateRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.feedback_type == "eaten":
        await reject_conflicting_eaten_feedback(
            user.id, str(diet_meal_id), settings
        )
    result = await update_recommended_meal(user.id, str(diet_meal_id), body, settings)
    return {"ok": True, "result": result}


@app.get("/api/diet/meal-logs", tags=["Diet"])
async def get_diet_meal_logs(
    from_date: date,
    to_date: date,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    request: Request = None,
) -> dict[str, Any]:
    if from_date > to_date:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="from_date must be on or before to_date",
        )
    if (to_date - from_date).days > 366:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Meal log range cannot exceed 367 days",
        )
    logs = await fetch_meal_logs(
        user.id, from_date, to_date, settings,
        client=getattr(request.app.state, "supabase_http_client", None) if request else None,
    )
    return {
        "period": {"from": from_date.isoformat(), "to": to_date.isoformat()},
        "count": len(logs),
        "logs": logs,
    }


def get_chat_limiter(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> ChatRateLimiter:
    return ChatRateLimiter(settings.supabase_url, service_headers(settings), user.id)


async def get_chat_access(limiter: ChatRateLimiter = Depends(get_chat_limiter)):
    await limiter.check("requests")
    return limiter


@app.post("/api/chats/health-score-preview", tags=["Chat"])
async def preview_health_score_answer(
    body: HealthScorePreviewRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    limiter: ChatRateLimiter = Depends(get_chat_access),
) -> dict[str, Any]:
    await limiter.check("answers")
    rows = await fetch_scores(settings.supabase_url, service_headers(settings), user.id)
    items = (
        await fetch_assessment_items(
            settings.supabase_url, service_headers(settings), rows,
        )
        if body.explain else {}
    )
    return {"answer": build_score_answer(rows, body.mode, body.explain, items)}


@app.post("/api/chats/answer-preview", tags=["Chat"])
async def preview_chat_answer(
    body: ChatAnswerPreviewRequest,
    request: Request,
    character_id: ChatCharacterId | None = Header(default=None, alias="X-AutoFit-Character"),
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    limiter: ChatRateLimiter = Depends(get_chat_access),
) -> dict[str, Any]:
    await limiter.check("answers")
    if should_route_exercise_message(body.content):
        stop = fallback_stop_response(body.content, None)
        return {"answer": answer_from_exercise_response(stop) if stop else unavailable_exercise_answer()}
    async def load_scores():
        return await fetch_scores(settings.supabase_url, service_headers(settings), user.id)

    async def load_records(intent, period):
        return await answer_records(intent, period, settings.supabase_url, service_headers(settings), user.id)

    async def load_score_items(rows):
        return await fetch_assessment_items(
            settings.supabase_url, service_headers(settings), rows,
        )

    async def load_catalog():
        return await load_exercise_types(settings.supabase_url, service_headers(settings))

    async def preview_routine():
        return await prepare_exercise_routine(user.id, settings, generate=False)

    async def lookup_running_courses(region, distance):
        return await search_running_courses(region, distance, settings, user.id)

    async def read_service(query: ServiceQuery):
        return await read_chat_service(request, query)

    async with chat_trace_scope():
        answer = await answer_question(
            body.content,
            load_scores,
            load_records,
            load_catalog,
            prepare_routine=preview_routine,
            load_score_items=load_score_items,
            lookup_running_courses=lookup_running_courses,
            read_service=read_service,
            character_id=character_id,
        )
    return {"answer": answer}


def get_chat_store(
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    limiter: ChatRateLimiter = Depends(get_chat_access),
) -> ChatStore:
    return ChatStore(settings.supabase_url, service_headers(settings), user.id)


@app.post("/api/chats", status_code=201, tags=["Chat"])
async def create_chat(body: CreateChatRequest | None = None, store: ChatStore = Depends(get_chat_store)):
    return await store.create(body.title if body else None)


@app.get("/api/chats", tags=["Chat"])
async def list_chats(
    status: Literal["active", "archived"] | None = None,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=1000),
    store: ChatStore = Depends(get_chat_store),
):
    return await store.list_chats(status, limit, cursor)


@app.patch("/api/chats/{chat_id}", tags=["Chat"])
async def update_chat(chat_id: UUID, body: UpdateChatRequest, store: ChatStore = Depends(get_chat_store)):
    return await store.update(str(chat_id), body.model_dump(exclude_unset=True))


@app.get("/api/chats/{chat_id}/messages", tags=["Chat"])
async def list_chat_messages(
    chat_id: UUID, limit: int = Query(default=30, ge=1, le=100),
    before: str | None = Query(default=None, max_length=1000),
    store: ChatStore = Depends(get_chat_store),
):
    return await store.messages(str(chat_id), limit, before)


async def exercise_chat_followup_history(
    store: ChatStore, chat_id: UUID,
) -> tuple[str | None, list[dict[str, str]]]:
    rows = (await store.messages(str(chat_id), 3, None))["messages"]
    previous = next((row for row in reversed(rows) if row["sender_type"] == "assistant"), None)
    action = previous.get("action") if previous else None
    if action not in {"need_exercise_symptom_details", "need_exercise_session_context"}:
        return None, []
    history = [
        {"role": "user" if row["sender_type"] == "user" else "assistant",
         "content": row["content"]}
        for row in rows
        if row.get("sender_type") in {"user", "assistant"}
           and isinstance(row.get("content"), str)
    ]
    return action, history


async def exercise_chat_answer(
    chat_id: UUID, body: ChatMessageRequest, store: ChatStore,
    settings: Settings, history: list[dict[str, str]],
    character_id: ChatCharacterId | None,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    persistence = ExerciseChatStore(settings.supabase_url, service_headers(settings), store.user_id)
    snapshot = None
    try:
        snapshot = await persistence.active_snapshot()
        try:
            config = get_ai_server_config()
        except ValueError:
            raise HTTPException(503, detail="Exercise chat AI unavailable") from None
        if config is None:
            raise AIServerError("AI_UNAVAILABLE")
        ai_response = await call_exercise_orchestrator(
            config, body.content, snapshot, history=history,
            character_id=character_id,
        )
        validate_exercise_response(ai_response, snapshot)
    except (AIServerError, InvalidExerciseChatResponse, ValueError, HTTPException) as exc:
        logger.warning("Exercise chat unavailable: %s", type(exc).__name__)
        ai_response = fallback_stop_response(body.content, snapshot)
        if ai_response is None:
            return unavailable_exercise_answer(), None, None

    action = ai_response["action"]
    pending_id = None
    session_state = None
    if action == "confirm_exercise_adjustment":
        pending_id = str(uuid4())
    elif action == "need_exercise_session_context":
        try:
            session_state = await persistence.latest_session_state()
        except HTTPException as exc:
            logger.error("Exercise chat session refresh failed: %s", exc.status_code)
    elif action == "exercise_session_stop":
        event = ai_response["data"]["discomfort_event"]
        event_recorded = False
        session_applied = False
        try:
            await persistence.record_stop_event(chat_id, body.client_message_id, snapshot, event)
            event_recorded = True
        except HTTPException as exc:
            logger.error("Exercise chat stop event save failed: %s", exc.status_code)
        if ai_response["requires_backend_apply"]:
            try:
                await persistence.stop_session(body.client_message_id, snapshot)
                session_applied = True
            except HTTPException as exc:
                logger.error("Exercise chat session stop failed: %s", exc.status_code)
        if not session_applied:
            ai_response = {**ai_response, "action_status": "unable_to_apply",
                           "requires_backend_apply": False}
        try:
            session_state = await persistence.latest_session_state()
        except HTTPException as exc:
            logger.error("Exercise chat session refresh failed: %s", exc.status_code)
        answer = answer_from_exercise_response(ai_response)
        answer["action_data"] = {
            **ai_response["data"],
            "backend_apply_status": "applied" if session_applied else "unable_to_apply",
            "backend_event_recorded": event_recorded,
        }
        return answer, session_state, None
    return (
        answer_from_exercise_response(ai_response, pending_id),
        session_state,
        ai_response["pending_action"] if pending_id else None,
    )


async def resolve_exercise_pending_action(
    chat_id: UUID, pending_action_id: UUID, body: ExercisePendingDecisionRequest,
    decision: Literal["confirm", "cancel"], store: ChatStore,
    limiter: ChatRateLimiter, settings: Settings,
    character_id: ChatCharacterId | None,
) -> dict[str, Any]:
    persistence = ExerciseChatStore(settings.supabase_url, service_headers(settings), store.user_id)
    await store.get(str(chat_id))
    pending = await persistence.pending(chat_id, pending_action_id)
    if pending["consumed_at"] is not None:
        expected_decision = "confirmed" if decision == "confirm" else "cancelled"
        if (pending["idempotency_key"] == str(body.idempotency_key)
                and pending["decision"] == expected_decision
                and isinstance(pending["result"], dict)):
            result = pending["result"]
        else:
            raise HTTPException(409, detail="PENDING_ACTION_CONSUMED")
    else:
        expires_at = datetime.fromisoformat(pending["expires_at"])
        if expires_at <= datetime.now(UTC):
            raise HTTPException(409, detail="PENDING_ACTION_EXPIRED")
        snapshot = await persistence.active_snapshot()
        if (snapshot is None
                or snapshot["session_id"] != pending["session_id"]
                or snapshot["plan_session_id"] != pending["plan_session_id"]
                or snapshot["version"] != pending["session_version"]):
            raise HTTPException(409, detail={
                "code": "SESSION_VERSION_CONFLICT",
                "latest_session": await persistence.latest_session_state(),
            })
        await limiter.check("answers")
        try:
            config = get_ai_server_config()
        except ValueError:
            raise HTTPException(503, detail="Exercise chat AI unavailable") from None
        if config is None:
            raise HTTPException(503, detail="Exercise chat AI unavailable")
        try:
            next_attempt = partial(
                persistence.begin_decision_ai_attempt,
                chat_id, pending_action_id, body.idempotency_key, decision,
            )
            async with chat_trace_scope(next_attempt):
                ai_response = await call_exercise_orchestrator(
                    config, "네" if decision == "confirm" else "취소",
                    snapshot, pending_action=pending["payload"],
                    character_id=character_id,
                )
            if isinstance(ai_response, dict) and ai_response.get("action") == "need_exercise_session_context":
                raise HTTPException(409, detail={
                    "code": "SESSION_VERSION_CONFLICT",
                    "latest_session": await persistence.latest_session_state(),
                })
            validate_exercise_response(ai_response, snapshot, decision=decision)
        except AIServerError as exc:
            logger.warning("Exercise pending action AI failed: %s", exc.code)
            raise HTTPException(502, detail="Exercise chat AI unavailable") from None
        except InvalidExerciseChatResponse:
            raise HTTPException(502, detail="Invalid exercise chat AI action") from None
        answer = answer_from_exercise_response(ai_response, str(pending_action_id))
        if decision == "confirm":
            answer["action_data"] = {**(ai_response.get("data") or {}),
                                     "backend_apply_status": "applied"}
        try:
            result = await persistence.resolve_pending(
                chat_id, pending_action_id, body.idempotency_key,
                decision, ai_response, answer,
            )
        except HTTPException as exc:
            if exc.status_code == 409 and exc.detail == "SESSION_VERSION_CONFLICT":
                raise HTTPException(409, detail={
                    "code": "SESSION_VERSION_CONFLICT",
                    "latest_session": await persistence.latest_session_state(),
                }) from None
            raise
    response = {
        "is_replay": result.get("is_replay", False),
        "chat": project(result["chat"], CHAT_FIELDS),
        "user_message": project(result["user_message"], MESSAGE_FIELDS),
        "assistant_message": project(result["assistant_message"], MESSAGE_FIELDS),
        "adjusted_items": result.get("adjusted_items") or [],
    }
    session = result.get("session")
    items = result.get("items")
    if not isinstance(session, dict) or not isinstance(items, list) or any(
        not isinstance(item, dict) for item in items
    ):
        raise HTTPException(502, detail="Invalid exercise chat action result")
    response["exercise_session"] = {
        "session": project(session, SESSION_FIELDS),
        "items": [project(item, ITEM_FIELDS) for item in items],
    }
    return response


@app.post(
    "/api/chats/{chat_id}/pending-actions/{pending_action_id}/confirm",
    tags=["Chat"],
)
async def confirm_exercise_pending_action(
    chat_id: UUID, pending_action_id: UUID, body: ExercisePendingDecisionRequest,
    character_id: ChatCharacterId | None = Header(default=None, alias="X-AutoFit-Character"),
    store: ChatStore = Depends(get_chat_store),
    limiter: ChatRateLimiter = Depends(get_chat_access),
    settings: Settings = Depends(get_settings),
):
    return await resolve_exercise_pending_action(
        chat_id, pending_action_id, body, "confirm", store, limiter, settings,
        character_id,
    )


@app.post(
    "/api/chats/{chat_id}/pending-actions/{pending_action_id}/cancel",
    tags=["Chat"],
)
async def cancel_exercise_pending_action(
    chat_id: UUID, pending_action_id: UUID, body: ExercisePendingDecisionRequest,
    character_id: ChatCharacterId | None = Header(default=None, alias="X-AutoFit-Character"),
    store: ChatStore = Depends(get_chat_store),
    limiter: ChatRateLimiter = Depends(get_chat_access),
    settings: Settings = Depends(get_settings),
):
    return await resolve_exercise_pending_action(
        chat_id, pending_action_id, body, "cancel", store, limiter, settings,
        character_id,
    )


@app.post("/api/chats/{chat_id}/messages", status_code=201, tags=["Chat"])
async def send_chat_message(
    chat_id: UUID, body: ChatMessageRequest, response: Response, request: Request,
    character_id: ChatCharacterId | None = Header(default=None, alias="X-AutoFit-Character"),
    store: ChatStore = Depends(get_chat_store),
    limiter: ChatRateLimiter = Depends(get_chat_access),
    settings: Settings = Depends(get_settings),
):
    async def load_scores():
        return await fetch_scores(store.url, store.headers, store.user_id)

    async def load_records(intent, period):
        return await answer_records(intent, period, store.url, store.headers, store.user_id)

    async def load_score_items(rows):
        return await fetch_assessment_items(store.url, store.headers, rows)

    session_state = None
    pending_payload = None
    try:
        async with asyncio.timeout(CHAT_REQUEST_TIMEOUT_SECONDS), chat_trace_scope(store.ai_trace.next_attempt):
            result = await store.exchange(chat_id, body.client_message_id, body.content)
            if result is None:
                async def load_catalog():
                    return await load_exercise_types(store.url, store.headers)

                async def generate_routine():
                    return await prepare_exercise_routine(
                        store.user_id, settings, generate=True
                    )

                async def lookup_running_courses(region, distance):
                    return await search_running_courses(region, distance, settings, store.user_id)

                async def read_service(query: ServiceQuery):
                    return await read_chat_service(request, query)

                previous_action, exercise_history = await exercise_chat_followup_history(
                    store, chat_id,
                )
                if should_route_exercise_message(body.content, previous_action):
                    answer, session_state, pending_payload = await exercise_chat_answer(
                        chat_id, body, store, settings, exercise_history,
                        character_id,
                    )
                else:
                    action_answer = None
                    region_reply = re.fullmatch(r"[가-힣]{2,20}(?:동|구|시|군|읍|면)", body.content.strip())
                    if region_reply:
                        history = await store.messages(chat_id, 1, None)
                        previous = history["messages"][-1] if history["messages"] else None
                        previous = previous if previous and previous["sender_type"] == "assistant" else None

                        if region_reply and previous and "running_region" in (previous.get("required_data") or []):
                            action_answer = await answer_running_course(
                                f"{body.content} 러닝 코스", lookup_running_courses,
                            )
                    answer = action_answer or await answer_question(
                        body.content,
                        load_scores,
                        load_records,
                        load_catalog,
                        prepare_routine=generate_routine,
                        load_score_items=load_score_items,
                        lookup_running_courses=lookup_running_courses,
                        read_service=read_service,
                        character_id=character_id,
                    )
                if pending_payload is not None:
                    result = await store.exchange_proposal(
                        chat_id, body.client_message_id, body.content,
                        answer, pending_payload,
                    )
                else:
                    result = await store.exchange(chat_id, body.client_message_id, body.content, answer)
    except TimeoutError:
        chat_fail("DATA_SOURCE_ERROR")
    if result is None:
        chat_fail("DATA_SOURCE_ERROR")
    if result["is_replay"] and result["assistant_message"].get("action") in {
        "exercise_session_adjust", "exercise_session_stop",
    }:
        persistence = ExerciseChatStore(settings.supabase_url, service_headers(settings), store.user_id)
        try:
            session_state = await persistence.latest_session_state()
        except HTTPException:
            pass
    if session_state is not None:
        result["exercise_session"] = session_state
    response.status_code = 200 if result["is_replay"] else 201
    return result


def representative_food_names(
    recommendation: dict[str, Any] | None,
) -> list[str]:
    if not recommendation:
        return []
    return [
        str(meal["foods"][0]["food_name"])
        for meal in recommendation.get("meals") or []
        if meal.get("foods") and meal["foods"][0].get("food_name")
    ]


def meal_food_name_groups(
    *recommendations: dict[str, Any] | None,
) -> list[list[str]]:
    return [
        [str(food["food_name"]) for food in meal.get("foods") or []]
        for recommendation in recommendations
        if recommendation
        for meal in recommendation.get("meals") or []
        if meal.get("foods")
    ]


def resolve_daily_allergy_names(
    selected: list[dict[str, Any]], catalog: list[dict[str, Any]]
) -> list[str]:
    names_by_id = {row["allergy_type_id"]: row["name"] for row in catalog}
    names: list[str] = []
    for row in selected:
        name = row.get("custom_name") or names_by_id.get(row.get("allergy_type_id"))
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(502, detail="Stored allergy could not be resolved")
        names.append(name.strip())
    return list(dict.fromkeys(names))


@app.post("/api/diet/recommendations/generate-preview", tags=["Diet"])
async def preview_all_ai_diet_recommendation(
    body: GenerateDietRecommendationRequest,
    user: AuthenticatedUser = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    await require_adult_diet_profile(user.id, settings)
    target_date = datetime.now(KST).date()
    inventory, catalog, selected, food_catalog, previous, previous_before = await asyncio.gather(
        fetch_food_inventory(user.id, settings),
        fetch_allergy_catalog(settings),
        fetch_user_allergies(user.id, settings),
        fetch_food_catalog(settings),
        fetch_diet_recommendation(user.id, settings, target_date),
        fetch_diet_recommendation(
            user.id, settings, None,
            latest_date=target_date - timedelta(days=1),
        ),
    )
    allergy_names = resolve_daily_allergy_names(selected, catalog)
    try:
        plan = await build_daily_diet_recommendation_plan(
            user.id,
            inventory,
            allergy_names,
            food_catalog,
            target_date=target_date,
            all_ai=True,
            avoid_food_names=(
                representative_food_names(previous)
                + representative_food_names(previous_before)
            ),
            avoid_meal_food_names=meal_food_name_groups(previous, previous_before),
        )
    except DietAIUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI diet generator is temporarily unavailable",
        ) from exc
    return {
        "ok": True,
        "generator": "all_ai_preview_v1",
        "persisted": False,
        "result": plan,
    }


async def read_chat_service(request: Request, query: ServiceQuery) -> dict | None:
    """Reuse authenticated GET routes; the model and user cannot choose a path."""
    if query.path not in CHAT_READ_PATHS or (
        query.secondary_path is not None and query.secondary_path not in CHAT_READ_PATHS
    ):
        raise ValueError("Chat service read is not allowlisted")
    authorization = request.headers.get("authorization", "")
    try:
        transport = httpx.ASGITransport(app=request.app)
        async with httpx.AsyncClient(transport=transport, base_url=str(request.base_url),
                                     timeout=30) as client:
            headers = {"Authorization": authorization} if authorization else {}
            result = await client.get(query.path, params=dict(query.params), headers=headers)
            secondary = (await client.get(query.secondary_path, headers=headers)
                         if query.secondary_path else None)
        if result.status_code == 404:
            return None
        if result.is_error or len(result.content) > 512_000 or (
            secondary is not None and (secondary.is_error or len(secondary.content) > 512_000)
        ):
            chat_fail("DATA_SOURCE_ERROR")
        data = result.json()
        if not isinstance(data, dict):
            chat_fail("DATA_SOURCE_ERROR")
        if secondary is not None:
            secondary_data = secondary.json()
            if not isinstance(secondary_data, dict):
                chat_fail("DATA_SOURCE_ERROR")
            return {"home": data, "report": secondary_data}
        return data
    except (httpx.HTTPError, ValueError):
        chat_fail("DATA_SOURCE_ERROR")



CHAT_READ_PATHS = frozenset({
    "/api/community/mileage", "/api/community/mileage/history", "/api/tier/progress",
    "/api/running/saved-courses", "/api/running/sessions/history",
    "/api/running/sessions/active", "/api/running/pace", "/api/allergies",
    "/api/diet/inventory", "/api/diet/nutrition-summary", "/api/diet/meal-logs",
    "/api/diet/weekly-recommendations", "/api/diet/recommendations/latest",
    "/api/diet/recommendations",
    "/api/exercise/saved-routines", "/api/exercise/history",
    "/api/exercise/progress", "/api/exercise/goals/active",
    "/api/exercise/recommendations/latest", "/api/exercise/summary",
    "/api/health-report", "/api/health-documents",
    "/api/health-assessments/latest", "/api/profile",
    "/api/health/goals/active", "/api/app/preferences",
    "/api/home",
})


async def fetch_cached_exercise_analysis(
    user_id: str, session_id: str, input_hash: str, settings: Settings,
) -> dict[str, Any] | None:
    async with client_scope() as client:
        response = await client.get(
            f"{settings.supabase_url}/rest/v1/exercise_session_analyses",
            headers=service_headers(settings),
            params={
                "select": "analysis", "user_id": f"eq.{user_id}",
                "exercise_session_id": f"eq.{session_id}",
                "input_hash": f"eq.{input_hash}", "limit": "1",
            },
        )
    if not response.is_success:
        raise HTTPException(502, detail="Supabase exercise analysis cache query failed")
    rows = response.json()
    analysis = rows[0].get("analysis") if rows else None
    return analysis if isinstance(analysis, dict) and analysis.get("generator") == "auto-fit-ai" else None


async def save_cached_exercise_analysis(
    user_id: str, session_id: str, input_hash: str, analysis: dict[str, Any],
    settings: Settings,
) -> None:
    async with client_scope() as client:
        response = await client.post(
            f"{settings.supabase_url}/rest/v1/exercise_session_analyses",
            headers={
                **service_headers(settings),
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
            params={"on_conflict": "exercise_session_id"},
            json={
                "exercise_session_id": session_id,
                "user_id": user_id,
                "input_hash": input_hash,
                "analysis": analysis,
                "updated_at": datetime.now(UTC).isoformat(),
            },
        )
    if not response.is_success:
        raise HTTPException(502, detail="Supabase exercise analysis cache save failed")
