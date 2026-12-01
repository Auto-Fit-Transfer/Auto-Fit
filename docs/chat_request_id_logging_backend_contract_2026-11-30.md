# 챗봇 요청 ID와 수신 로그 — Backend 연동 계약

작성일: 2026-11-30 (KST)

대상: Backend 개발자, 서버 관리자. Frontend는 참고용

상태: AI Server 로컬 구현 계약. 운영 배포·실제 서버 간 연동·운영 수신 건수는 아직 확인하지 않음. 적용 커밋은 별도 전달

**기존 요청 본문은 유지하고 `X-Request-ID`를 추가해 주세요. 같은 사용자 메시지의 재시도에는 같은 ID를 사용하며, Backend 송신 로그와 AI 응답 ID도 함께 기록해야 요청 건수를 대조할 수 있습니다.** 헤더만 추가하고 Backend 기록을 남기지 않으면 어느 요청이 AI에 도착했는지 끝까지 추적할 수 없습니다.

## 1. 적용 범위

- `POST /chat`
- `POST /chat/orchestrate`

정확히 위 두 POST 경로만 기록합니다. `/chat/`처럼 끝에 슬래시가 붙은 리디렉션, 다른 경로·메서드, `/chat/intent-test`, `/health/chat`은 이번 전용 집계 대상이 아닙니다. Backend는 리디렉션 없이 정확한 경로로 호출해 주세요.

이 기능은 HTTP 요청 관측 기능입니다. 새 재시도, 중복 차단, 멱등 처리, 사용자 상태 저장 기능을 제공하지 않습니다. 기존 인증·사용량 제한·`client_message_id` 중복 처리와 pending action의 확인·적용 절차는 Backend가 계속 담당합니다.

## 2. 요청·응답 헤더

| 구분 | 헤더 | 계약 |
|---|---|---|
| Backend → AI | `X-Request-ID` | 선택 입력. Backend가 생성한 표준 UUIDv4 문자열 하나 |
| AI → Backend | `X-Request-ID` | AI가 검증·정규화한 요청 ID. 없거나 잘못된 경우 AI가 새로 만든 값 |
| AI → Backend | `X-AutoFit-Call-ID` | AI가 실제 수신마다 새로 생성하는 UUIDv4 |

### `X-Request-ID` 생성·검증

1. Backend는 새 사용자 메시지 또는 하나의 논리 요청을 처리하기 시작할 때 `uuid4()`로 ID를 한 번 생성합니다.
2. 같은 논리 요청을 재시도한다면 최초 ID를 보존합니다. 다른 새 메시지에는 새 ID를 생성합니다.
3. 사용자 ID·전화번호·이메일·질문 본문·건강 수치를 ID로 사용하지 않습니다. 모든 대화에 하나의 공통 ID를 재사용하지 않습니다.
4. 형식은 하이픈을 포함한 36자 UUIDv4입니다. 대문자 16진수는 허용하고 AI 응답·로그에서는 소문자로 정규화합니다.
5. 헤더가 없으면 AI가 UUIDv4를 생성합니다. 형식·버전이 다르거나 공백·쉼표가 섞이거나 같은 헤더가 중복되면 새 UUIDv4를 생성합니다. 동일한 값으로 중복된 경우도 허용하지 않습니다.
6. AI는 잘못된 헤더 원문을 로그나 응답에 복사하지 않습니다. 잘못된 추적 ID만으로 기존 요청을 거절하지는 않습니다.

`request_id_source`의 값:

| 값 | 의미 |
|---|---|
| `backend` | 유효한 요청 헤더를 사용 |
| `generated_missing` | 헤더가 없어 AI가 생성 |
| `generated_invalid` | 유효하지 않거나 중복된 헤더를 대신해 AI가 생성 |

### 두 ID의 차이

같은 사용자 메시지가 AI에 두 번 도착하면 `request_id`는 같고 `call_id`는 서로 달라야 합니다. 같은 ID를 전달해도 AI는 요청을 자동으로 합치거나 두 번째 호출을 생략하지 않습니다.

```text
사용자 메시지 1개
  ├─ Backend 시도 1 → request_id=A → AI call_id=X
  └─ Backend 시도 2 → request_id=A → AI call_id=Y

다음 새 메시지
  └─ Backend 시도 1 → request_id=B → AI call_id=Z
```

## 3. Backend 구현 예시

### 기존 `client_message_id`와의 연결

Backend 담당자 공유 기준으로 앱은 JSON의 `client_message_id`를 재전송에도 유지하고, Backend는 `(user_id, client_message_id)` 조합으로 중복을 구분합니다. 현재 AI 호출에는 이 ID가 전달되지 않습니다.

- 앱 JSON과 기존 중복 검사·캐시 응답 정책은 그대로 유지합니다. 이번 계약 때문에 Frontend가 새 헤더를 AI에 직접 보내거나 앱 ID를 바꿀 필요는 없습니다.
- Backend가 기존 `(user_id, client_message_id)` 처리 상태에 별도 UUIDv4 `ai_request_id`를 한 번 연결하여 보존하고, AI에는 이 값만 `X-Request-ID`로 전달하는 방식을 권장합니다. 기존 상태를 다시 읽는 재시도에서도 같은 값을 사용하며, 사용자 ID나 두 값을 합친 문자열을 헤더로 보내지 않습니다.
- Backend 내부에서 기존 메시지 기록과 `ai_request_id`를 대조할 수 있게 합니다. 개인정보가 포함된 키 조합을 운영 로그에 추가할 필요는 없습니다.
- 기존 중복 처리로 저장된 답변을 반환하고 AI를 호출하지 않았다면 그 재전송의 AI 수신은 0건이 정상입니다. 앱 표시 개수와 AI 수신 횟수가 항상 같아야 하는 것은 아닙니다.

### 서버 간 전송 예시

아래는 기존 HTTP 요청에 추적 정보를 붙이는 예시입니다. 별도 자동 재시도 루프를 추가하는 예시는 아닙니다. 기존 요청 본문·타임아웃·인증키 관리 방식을 유지하고, 로그 포맷은 Backend의 기존 구조에 맞춰 적용합니다.

```python
import json
from time import perf_counter
from uuid import UUID, uuid4

def safe_uuid4(value):
    if not isinstance(value, str) or len(value) != 36:
        return None
    try:
        parsed = UUID(value)
    except ValueError:
        return None
    if parsed.version != 4 or str(parsed) != value.lower():
        return None
    return str(parsed)

# 새 사용자 메시지를 처리할 때 한 번 생성하고 기존 요청 상태에 보존합니다.
# 재시도 처리에서는 이 줄을 다시 실행하지 않고 보존한 값을 꺼내 사용합니다.
request_id = str(uuid4())

async def send_chat_attempt(
    client, *, ai_base_url, api_key, path, payload,
    request_id, attempt_number, logger,
):
    # path와 payload는 기존 계약에 맞춰 Backend가 선택합니다.
    assert path in {"/chat", "/chat/orchestrate"}
    started = perf_counter()
    response = None
    logger.info(json.dumps({
        "event": "ai_chat_outbound_started",
        "request_id": request_id,
        "attempt_number": attempt_number,
        "path": path,
    }))
    try:
        response = await client.post(
            ai_base_url.rstrip("/") + path,
            headers={
                "Authorization": f"Bearer {api_key}",
                "X-Request-ID": request_id,
            },
            json=payload,
        )
        response.raise_for_status()
        return response
    finally:
        logger.info(json.dumps({
            "event": "ai_chat_outbound_finished",
            "request_id": request_id,
            "attempt_number": attempt_number,
            "path": path,
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
            "status_code": response.status_code if response is not None else None,
            "ai_request_id": safe_uuid4(response.headers.get("X-Request-ID"))
                if response is not None else None,
            "ai_call_id": safe_uuid4(response.headers.get("X-AutoFit-Call-ID"))
                if response is not None else None,
        }))
```

응답의 두 ID도 예시처럼 UUIDv4인지 검증한 값만 로그에 남겨 주세요. 예시의 `payload`, 인증 헤더, 응답 본문, 예외 원문은 로그에 출력하지 않습니다. 연결 실패·타임아웃으로 응답이 없으면 반환 헤더도 없으므로 Backend가 보존한 `request_id`와 송신 시각으로 AI 수신 로그를 찾습니다.

Backend 로그에는 UTC 시각을 포함하도록 기존 로거를 설정합니다. `attempt_number`는 Backend가 한 논리 요청에서 보낸 시도 번호이며, AI의 `call_id`를 대신하지 않습니다.

## 4. AI 로그 계약

구현 위치: `app/core/chat_request_logging.py`

로거: `uvicorn.error.autofit.chat_requests`

Uvicorn의 INFO 콘솔 핸들러를 상속하며, 기본 출력은 stderr이고 메시지 부분은 JSON입니다. 운영 수집기는 stdout과 stderr를 모두 수집해야 하며, 사용자 정의 로그 설정에서는 해당 로거의 INFO가 활성화돼 있는지 확인합니다. 이 기능 자체가 별도 파일·DB에 기록하거나 로그 보관 기간을 설정하지는 않습니다. 일반 로그 포맷의 접두사가 붙는 환경에서는 수집기가 메시지 부분의 JSON을 파싱해야 합니다.

AI가 관측한 HTTP 요청마다 다음 이벤트를 기록합니다.

| 이벤트 | 시점 | 용도 |
|---|---|---|
| `chat_http_received` | 인증·입력 검증을 포함한 앱 처리 시작 전 | 실제 AI 수신 건수 집계 |
| `chat_http_completed` | 응답 완료·예외·취소 등 해당 처리 종료 시 | 처리 시간과 종료 상태 분석 |

### 공통 필드

| 필드 | 값 |
|---|---|
| `event` | 위 두 이벤트 중 하나 |
| `request_id` | 검증·정규화 또는 새로 생성한 UUIDv4 |
| `call_id` | 이번 실제 수신을 식별하는 UUIDv4 |
| `request_id_source` | `backend`, `generated_missing`, `generated_invalid` |
| `received_at` | UTC ISO 8601, 밀리초, 끝에 `Z` |
| `method` | `POST` |
| `path` | `/chat` 또는 `/chat/orchestrate`; 쿼리 문자열 제외 |
| `worker_pid` | 이 요청을 처리한 AI 워커 PID |
| `status_code` | 수신 이벤트는 `null`; 종료 이벤트는 미들웨어가 실제 관측한 HTTP 상태 |
| `outcome` | 수신 이벤트는 `received`; 종료 이벤트는 아래 상태 |

종료 이벤트에 추가되는 필드:

| 필드 | 값 |
|---|---|
| `completed_at` | UTC ISO 8601 종료 시각 |
| `duration_ms` | 단조 시계로 계산한 처리 경과 밀리초 |
| `response_complete` | ASGI 응답 본문의 마지막 전송이 완료됐는지 나타내는 bool |

### 종료 상태 해석

| `outcome` | 의미 |
|---|---|
| `completed` | ASGI 응답 전송 종료를 관측함. HTTP 200이나 정상 AI 내용이라는 뜻은 아님 |
| `exception` | 처리 중 예외가 전파됨 |
| `cancelled` | 처리 task가 취소됨 |
| `incomplete` | 예외·취소 없이 앱 처리가 끝났지만 응답 본문 전송 완료를 관측하지 못함 |

- `response_complete=true`도 실제 스마트폰 화면 표시나 클라이언트 수신을 보장하지 않습니다.
- 응답 시작 전에 처리되지 않은 예외가 나면 `status_code=null`입니다. 외부 ServerErrorMiddleware가 이후 보낸 500은 이 관측 범위 밖이므로 Uvicorn/proxy 접근 로그와 함께 확인합니다.
- 200 헤더를 보낸 뒤 예외가 나면 관측 상태는 200을 유지하고 `outcome=exception`, 본문 미완료 시 `response_complete=false`를 기록합니다. 임의로 500으로 바꾸어 기록하지 않습니다.
- 일반적인 401·422·Router에서 처리한 500에도 응답 시작이 미들웨어를 통과하면 두 ID 헤더가 붙습니다. 외부 오류 처리나 proxy가 만든 응답은 헤더가 없을 수 있습니다.
- 여기서 `incomplete`는 HTTP 처리 상태입니다. OpenAI `response.status=incomplete` 또는 답변 품질과 같은 지표가 아닙니다.
- 프로세스 강제 종료 시 수신 이벤트만 남고 종료 이벤트가 없을 수 있습니다. 로그 수집 손실과 처리 중단을 운영 시각·프로세스 상태와 함께 구분합니다.

이 전용 로그에는 질문·응답 원문, 건강정보, 인증키, 헤더 원문, 쿼리 문자열, IP를 남기지 않습니다. 기존 proxy·접근 로그의 별도 수집 정책도 서버 관리자가 확인해야 합니다.

## 5. 호출 수 집계 방법

**AI 수신 건수는 모든 워커의 `chat_http_received`에서 서로 다른 `call_id` 개수로 계산합니다.** 수신과 종료 이벤트를 더하면 두 배로 집계됩니다.

1. 같은 UTC 시간 범위·서비스·배포 환경의 모든 워커 로그를 모읍니다.
2. `event=chat_http_received`만 선택합니다.
3. 수집·전송 과정에서 같은 로그가 중복 유입되면 `call_id`로 중복 제거합니다.
4. 서로 다른 `call_id` 수를 HTTP 수신 횟수로 셉니다.
5. `request_id`로 묶으면 같은 논리 요청의 재수신 횟수를 확인할 수 있습니다. 헤더가 빠져 AI가 ID를 생성한 요청끼리는 같은 사용자 메시지였는지 자동 연결할 수 없습니다.

다음 네 수는 별도로 기록해야 합니다.

| 수치 | 측정 위치 | 차이가 생기는 예 |
|---|---|---|
| 앱에서 사용자가 요청하거나 답변을 표시한 수 | Frontend/Backend 메시지 기록 | 답변 저장과 실제 화면 표시가 다를 수 있음 |
| Backend의 AI 송신 시도 수 | Backend outbound 시작 로그 | 연결 실패는 AI까지 도달하지 않을 수 있음 |
| AI HTTP 수신 수 | 모든 워커의 received `call_id` | 같은 요청을 재시도하면 여러 수신 발생 |
| LLM 네트워크 시도 수 | 공급자/SDK 계측 | 결정론적 응답은 0회, SDK 통신 재시도는 여러 번 가능 |

`GET /health/chat`의 LLM 성공·실패·fallback 지표를 AI HTTP 수신 수로 사용하지 않습니다. 워커별 메모리 지표이며, SDK 내부 네트워크 시도나 앱 표시 건수를 모두 의미하지도 않습니다.

### 실연동 결과 대조표

아래는 기록 양식이며 아직 측정한 결과가 아닙니다.

| 항목 | 결과 |
|---|---|
| 시험 시간 범위 (UTC / KST) | 미측정 |
| Backend / AI 배포 커밋 | 미확인 |
| 앱 새 메시지 수 / 답변 표시 수 | 미측정 / 미측정 |
| Backend outbound 시작 건수 | 미측정 |
| AI received distinct `call_id` 수 | 미측정 |
| AI distinct `request_id` 수 | 미측정 |
| 두 ID가 매칭된 Backend 응답 수 | 미측정 |
| `generated_missing` / `generated_invalid` 수 | 미측정 / 미측정 |
| `completed` / `exception` / `cancelled` / `incomplete` 수 | 미측정 |
| LLM 실제 네트워크 시도 수 | 미측정; HTTP 로그만으로 추정하지 않음 |

## 6. 기존 챗봇 계약과 관계

- 일반 질문은 기존 `/chat` 요청·`answer` 응답을 사용할 수 있습니다.
- 체중 관리 등 건강 안내·context·action 경로를 사용할 때는 Backend가 `/chat/orchestrate`로 요청하고 `message`를 앱에 매핑합니다. 이 로그 기능이 자동으로 경로를 바꾸지 않습니다.
- `/chat.answer`와 `/chat/orchestrate.message`의 공백 제외 최대 300자 규칙은 그대로입니다.
- `sources`, `data`, `pending_action`, 안전 안내, action 상태와 확인·적용 계약은 바꾸지 않습니다.
- 기존 [일반 질문 허용 Backend 수정 제안](chat_general_questions_backend_proposal_2026-11-30.md)의 주제 차단 해제는 별도 작업입니다. 요청 ID를 붙였다고 질문 허용 정책이 바뀌지는 않습니다.

## 7. 적용과 검증 요청

Backend:

1. 기존 `(user_id, client_message_id)` 처리 상태에 별도 `ai_request_id` UUIDv4를 연결할 위치와 재시도 시 보존 위치를 정합니다. 앱 요청 형식과 기존 중복 처리 기준은 유지합니다.
2. 기존 HTTP 요청에 헤더를 추가하고 outbound 시작·종료의 상관관계 로그를 남깁니다.
3. 응답 ID를 검증한 뒤 저장·로그 연결에 사용합니다. 예외 원문·본문·인증키는 남기지 않습니다.
4. 정상 요청, 같은 ID 재시도, 다음 메시지의 새 ID, 인증/검증 실패, timeout을 mock 기반으로 먼저 확인합니다.

서버 관리자:

1. AI 모든 워커의 INFO 로그가 수집되는지 확인합니다. 특정 워커 로그만 보고 누락·중복으로 판단하지 않습니다.
2. 배포 커밋·UTC 시간 동기화·로그 수집 중복 제거·보관 기간·조회 권한을 설정합니다.
3. proxy와 Backend가 두 응답 헤더를 전달하는지 확인합니다. 응답 전 연결 종료 시 헤더가 없을 수 있음을 구분합니다.
4. 승인된 시험 계정의 요청으로 위 표를 채워 Backend 송신 수와 AI 수신 수를 비교합니다. 실제 유료 호출 시험은 별도 승인 범위에서만 진행합니다.

운영 배포와 실연동 확인 전에는 요청 추적 및 수신 건수 검증이 완료됐다고 표시하지 않습니다.
