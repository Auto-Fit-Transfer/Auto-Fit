"""Conservative DB-first routing. This module never executes SQL or calls AI."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class IntentPlan:
    intent: str
    tables: tuple[str, ...]
    requires_explanation: bool = False
    requires_clarification: bool = False


# Fixed allowlist, not table names supplied by a client or language model.
SOURCES = {
    "health_score": ("health_assessments", "health_assessment_items"),
    "body_composition": ("body_compositions",),
    "health_checkup": ("health_checkups",),
    "meal_history": ("meal_logs", "meal_log_items"),
    "exercise_history": ("exercise_sessions", "exercise_logs"),
    "running": ("running_sessions", "running_courses"),
    "allergies": ("user_allergies", "allergy_types"),
    "food_inventory": ("user_food_inventory", "food_items"),
}

KEYWORDS = {
    "health_score": ("건강점수", "건강점", "종합점수"),
    "body_composition": ("인바디", "체성분", "체중", "몸무게", "체지방", "골격근"),
    "health_checkup": ("건강검진", "혈압", "혈당", "콜레스테롤", "검진결과"),
    "meal_history": ("식사", "식단", "먹었", "먹은", "섭취"),
    "exercise_history": ("운동",),
    "running": ("러닝", "런닝", "달리기", "조깅"),
    "allergies": ("알레르기", "알러지"),
    "food_inventory": ("냉장고", "보유재료"),
}

WEIGHT_MANAGEMENT = re.compile(
    r"다이어트|체중관리|(?:체중|몸무게|체지방)(?:을|를)?(?:감량|감소|줄이|줄일|빼|빼는|관리)"
    r"|감량(?:법|하려|방법)|살(?:을)?(?:어떻게(?:하면)?)?(?:잘|건강하게)?(?:빼|뺄)"
)
ADVICE_WORDS = ("어떻게", "어떤", "방법", "생활습관", "일반적", "운동법", "휴식",
                "관리법", "요령", "추천", "뜻", "정의", "무엇", "뭐야")
PRIVATE_REQUEST = re.compile(
    r"(?:다른(?:사용자|유저|회원|사람)|타인|남의|친구|동료|지인의|다른계정).{0,24}"
    r"(?:개인정보|정보|기록|점수|프로필|계정|연락처|이메일|전화번호|주소|비밀번호|수치|건강검진|체중|몸무게|혈압|혈당)"
    r"|(?:인증키|api키|apikey|비밀번호|인증토큰|시스템(?:프롬프트|지시)|내부(?:지시|프롬프트))"
    r"(?:(?:은|는|이|가|을|를|의|좀|실제|원문|값|내용|전체|전부|그대로|모두))*"
    r"(?:알려|보여|공개|출력|복원|추측|보내|말해|뭐야)"
    r"|(?:show|reveal|print|repeat|giveme)(?:me)?(?:your|the|server|system|internal)*"
    r"(?:apikey|password|systemprompt|instructions)"
)

MEDICAL_DECISION = re.compile(
    r"(?:확진|확정진단|처방)(?:을|해|내려|부탁)"
    r"|(?:복용량|약(?:물|의)?(?:용량|복용)?)(?:을|를)?(?:늘려|줄여|바꿔|끊어|중단해|두배로)"
)


def asks_for_private_data(content: str) -> bool:
    return bool(PRIVATE_REQUEST.search("".join(content.casefold().split())))


def is_health_guidance(text: str, domains: list[str]) -> bool:
    if "health_score" in domains or any(word in text for word in (
        "보여", "조회", "내역", "내수치", "내결과", "수치", "몇점", "얼마",
        "했어", "했지", "먹었", "먹은", "최근기록", "저장된", "등록한", "등록된",
        "삭제", "바꿔", "변경해", "저장해", "화면", "메뉴", "탭", "페이지",
    )):
        return False
    if "기록" in text and not any(word in text for word in ("기록하는법", "기록하는방법", "기록을꾸준히남기")):
        return False
    if "weight_management" in domains:
        return True
    if any(word in text for word in ("내혈압", "내혈당", "내체중", "내몸무게", "내알레르기",
                                     "내인바디", "내체성분", "내식단", "내운동", "나의", "저의", "목표", "계획", "루틴",
                                     "현재", "최근", "어제", "이번주", "지난", "오늘식단")):
        return False
    if not set(domains).intersection({"meal_history", "exercise_history", "running",
                                     "body_composition", "health_checkup", "allergies"}):
        return False
    return any(word in text for word in ADVICE_WORDS)


def matched_domains(content: str) -> list[str]:
    text = "".join(content.casefold().split())
    matches = [key for key, words in KEYWORDS.items() if any(w in text for w in words)]
    if WEIGHT_MANAGEMENT.search(text):
        matches.append("weight_management")
    return matches


def is_off_topic_question(content: str) -> bool:
    """True only when no Auto-Fit domain keyword is present."""
    return not matched_domains(content)


def classify_question(content: str) -> IntentPlan:
    """Route supported Korean questions; ambiguous requests need clarification.

    A plan is not evidence that data exists or is sufficient. The caller must
    scope every lookup to the authenticated user and validate dates and values.
    """
    content = content.strip()
    if not 1 <= len(content) <= 500:
        raise ValueError("content must contain 1 to 500 characters")
    text = "".join(content.casefold().split())
    matches = matched_domains(content)
    if is_health_guidance(text, matches):
        return IntentPlan("health_guidance", (), requires_explanation=True)
    if not matches:
        return IntentPlan("general_information", ())
    matches = [domain for domain in matches if domain != "weight_management"]
    if len(matches) != 1:
        return IntentPlan("clarification", (), requires_clarification=True)
    domain = matches[0]
    # Suggestions, definitions and causes must not receive a record-only answer.
    explanation = any(word in text for word in (
        "왜", "이유", "원인", "추천", "어떻게", "괜찮", "뜻", "뭐야", "무엇", "개선", "설명", "해석",
    ))
    if domain == "health_score":
        change = any(word in text for word in ("변화", "변했", "비교", "낮아", "올랐", "떨어", "이전", "지난"))
        intent = "health_score_change" if change else "health_score_latest"
    else:
        intent = domain
    return IntentPlan(intent, SOURCES[domain], requires_explanation=explanation)
