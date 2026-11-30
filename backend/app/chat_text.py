"""Free-text boundaries shared by the two chat AI transports."""

import re


LENGTH_NOTICE = "답변이 300자 제한을 넘어 표시할 수 없습니다. 질문 범위를 좁혀 다시 질문해 주세요."

# Only free text crosses this filter. Action IDs in the structured contract
# must remain intact so the backend can validate them against the owned session.
_IDENTIFIERS = re.compile(
    r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"
    r"|(?<!\d)(?:\+82[- .]?10|01[016789])[- .]?\d{3,4}[- .]?\d{4}(?!\d)"
    r"|(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)"
    r"|\bBearer\s+[A-Z0-9._~+/=-]+"
    r"|(?<![\w-])sk-[A-Z0-9_-]{10,}"
    r"|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
    r"|(?:api[_ -]?key|access[_ -]?token|password|인증키|비밀번호)(?:은|는)?"
    r"(?:\s*[:=]\s*\S+|\s+[A-Z0-9._~+/=@#$%!-]{3,})",
    re.IGNORECASE | re.ASCII,
)


def redact_chat_text(text: str) -> str:
    return _IDENTIFIERS.sub("[비공개]", text)


def display_ai_text(text: str) -> str:
    if sum(not char.isspace() for char in text) > 300:
        return LENGTH_NOTICE
    return redact_chat_text(text.strip())
