# Auto-Fit Backend AI Server Integration Specification

이 문서는 Auto-Fit Backend가 AI Server를 연결할 때 필요한 입력 데이터, AI Server 응답, 저장 책임과 연동 순서를 정의한다. 현재 코드에 구현된 Router와 Pydantic Schema를 기준으로 작성했으며, Backend API 명세를 받으면 필드 매핑과 최종 endpoint를 함께 확정한다.

> 2026-11-04 변경: Backend 작업 트리에서 새 운동 추천의 `rules_v1` 경로를 제거하고
> `/recommend/exercise`와 `/analyze/exercise-session` 호출을 구현했다. 아래
> 2026-10-28 코드 대조 표는 당시 커밋의 기록이며 현재 연동 상태가 아니다.

## 실제 Backend 코드 대조 상태

2026-10-28 기준 `origin/backend` 커밋 `51dcf00`의 실제 import와 호출 관계를 확인한 결과다. 아래 상태는 구현 목표가 아니라 해당 커밋에서 실행되는 코드 기준이다.

| 기능 | 현재 Backend → AI 호출 | 현재 상태 |
|---|---|---|
| 러닝 | 필수 5개 `/running/*` 경로 | 직접 연동 구현됨 |
| 기존 챗봇 일반 답변 | `POST /chat` | `CHAT_AI_*` 환경변수로 선택적 연동 |
| Backend 일일 식단 AI 슬롯 | `POST /chat`에 JSON 생성 prompt 전달 | 전용 식단 API를 사용하지 않음 |
| 주간 식단·한 끼 교체·Recipe | `/recommend/diet*` | 문서 예시는 있으나 실제 호출 없음 |
| 건강 리포트 | `/health-analysis*` | 실제 호출 없음 |
| 운동 추천 | `/recommend/exercise` | Backend `rules_v1` 자체 생성 사용 |
| 음식 사진 분석 | `/food-analysis/*` | AI 분석 proxy 없음; 사진 저장 경로만 존재 |
| 행동형 챗봇 | `/chat/orchestrate` | 실제 호출과 action 적용 흐름 없음 |

따라서 현재 바로 E2E 가능한 AI 기능은 러닝과 기존 `/chat` 호환 경로다. 나머지 endpoint는 AI Server에 구현되어 있어도 Backend Router·DTO·저장 mapping이 추가되기 전에는 Frontend에서 사용할 수 없다. 특히 Backend의 식단 생성 prompt를 `/chat`에 계속 싣는 방식은 전용 Food DB·Recipe·알레르기 검증 파이프라인을 우회하므로 최종 구조로 사용하지 않는다.

> 2026-11-09 AI Server에는 운동 중 증상을 규칙 기반으로 판정해 현재 세션의 조정·중단 action을 반환하는 기능이 추가됐다. Backend 실제 채팅 adapter와 세션 단위 transaction은 아직 필요하다. 상세 작업은 [Backend 운동 중 챗봇 능동 조정 전달사항](backend_exercise_chat_adaptation_handoff_2026-11-09.md)을 따른다.

또한 해당 Backend 커밋의 `/chat` 호출 제한은 socket 8초·전체 10초인데 AI Server의 기본 OpenAI 제한은 30초다. Backend가 먼저 연결을 끊은 뒤 AI 호출만 계속되는 상황을 막으려면 Backend의 upstream 제한을 AI 제한보다 길게 조정하거나, 기능별 전용 endpoint로 전환하면서 공통 timeout 정책을 합의해야 한다. AI 응답 품질을 떨어뜨릴 수 있으므로 AI 제한을 임의로 8초 미만으로 낮추지는 않는다.

## 가장 먼저 합의할 사항

Backend 담당자는 아래 항목을 먼저 제공해야 한다.

| 구분 | Backend에서 제공할 내용 | AI Server에서 필요한 이유 |
|---|---|---|
| 인증 | 서버 간 인증 헤더 구성 방식 | 모든 운영 후보 API의 Bearer 인증 검증 |
| 사용자 식별 | Backend 내부 사용자 ID와 요청 추적 ID 처리 방식 | 사용자별 상태와 응답 저장 대상을 Backend에서 구분 |
| 건강 데이터 | 체성분·건강검진 DTO와 단위 | 건강 상태 분류와 개인화 |
| 식단 저장 | 주간 식단, Meal, Food item DTO | 추천 결과 저장과 재추천 시 현재 상태 전달 |
| 대화 상태 | history와 pending action 저장 위치 | 식단 변경 확인·취소 상태 유지 |
| 오류 형식 | Backend 공통 오류 응답과 재시도 정책 | AI Server 오류를 Frontend 형식으로 변환 |
| 날짜 규칙 | 요일, 날짜, timezone 표현 | 식단 슬롯을 정확하게 식별 |

AI Server는 사용자 DB에 직접 접근하지 않는다. Backend가 사용자별 최신 데이터를 요청에 포함하고, AI Server가 반환한 구조화 결과를 검증한 후 Backend가 저장한다.

## 공통 연결 규칙

### 기본 요청

운영 후보 endpoint는 다음 헤더를 사용한다.

```http
Authorization: Bearer <AI_SERVER_API_KEY>
Content-Type: application/json
```

`POST /food-analysis/analyze`와 `POST /posture-analysis/analyze`는 파일 전송을 위해 `multipart/form-data`를 사용한다. 나머지 현재 운영 후보 endpoint는 JSON을 사용한다.

`AI_SERVER_API_KEY`는 Frontend에 전달하지 않고 Backend와 AI Server 환경변수에만 보관한다. Frontend가 AI Server를 직접 호출하지 않는다.

### 사용자와 요청 식별

- `/health-analysis`는 `request_id`를 필수로 받는다.
- Chat, Diet, Recipe 요청 대부분은 현재 AI Schema에 `user_id`가 없다.
- 따라서 Backend가 인증된 사용자와 AI 요청의 관계를 관리하고, 다른 사용자의 `history`, `context`, `pending_action`, 식단을 섞지 않아야 한다.
- 주민등록번호, 전화번호, 이메일, 이름 등 분석에 필요하지 않은 개인정보는 AI Server로 전달하지 않는다.

### 공통 HTTP 처리

챗봇의 `POST /chat`, `POST /chat/orchestrate`에는 선택적 `X-Request-ID` 헤더를 추가한다. Backend가 논리적 메시지마다 UUIDv4를 생성하고 재시도에도 유지하며, 응답의 `X-Request-ID`와 매 수신마다 다른 `X-AutoFit-Call-ID`를 자체 전송 기록에 연결한다. 누락·잘못된 형식·중복 헤더는 AI가 새 ID로 대체하여 기존 클라이언트를 유지한다. JSON 본문과 인증은 바뀌지 않으며 이 헤더는 중복 실행 방지 키가 아니다.

AI는 두 POST 경로의 수신·종료를 본문 없이 INFO 로그로 기록한다. 실제 수신 횟수는 모든 워커의 `chat_http_received`에서 고유 `call_id`를 세고, 앱 표시 수·Backend 전송 시도·LLM 지표와 별도 대조한다. 응답 시작 전 처리되지 않은 예외는 관측 상태 `null`이며 최종 HTTP 500 및 헤더 존재를 별도로 확인해야 한다. [요청 ID와 운영 로그 계약](chat_request_id_logging_backend_contract_2026-11-30.md)을 참고한다.

| HTTP 상태 | 의미 | Backend 처리 |
|---|---|---|
| `200` | 정상 응답 또는 endpoint가 정의한 안전한 fallback | 응답 Schema와 상태 필드 검증 후 사용 |
| `401` | 인증 누락 또는 API Key 불일치 | 자동 재시도하지 않고 서버 설정 확인 |
| `422` | 요청 Schema 또는 서비스 입력 검증 실패 | 필드 매핑과 값 범위를 수정 |
| `404` | 요청한 공식 러닝 코스를 찾을 수 없음 | 코스 목록을 새로 조회하고 선택 상태 갱신 |
| `502` | Kakao, 공공데이터 또는 이미지 분석 제공자 응답 실패 | 짧은 backoff 후 제한적으로 재시도 |
| `500` | AI Server 내부 오류 | 제한적으로 재시도하고 로그 확인 |
| `503` | OpenAI 또는 관련 서비스 일시 장애 | 짧은 backoff 후 제한적으로 재시도하거나 사용자에게 지연 안내 |

생성 endpoint의 재시도는 동일 결과를 보장하지 않는다. Backend는 응답 저장 전에 대상 사용자와 식단 슬롯을 다시 검증해야 한다.

## Endpoint 빠른 참조

| 우선순위 | Endpoint | Backend가 보내는 핵심 데이터 | AI Server가 반환하는 핵심 데이터 | 저장 주체 |
|---|---|---|---|---|
| 1 | `POST /recommend/diet` | 건강 상태, 알레르기, 기피 음식, 목표, 지역, 한 끼 영양 목표 | 7일 식단과 Food DB 기반 음식 item | Backend |
| 1 | `POST /recommend/diet/replace-meal` | 현재 식단 슬롯, 제외 메뉴, 사용자 조건 | 교체할 Meal 하나 | Backend |
| 1 | `POST /recommend/diet/replace-day` | 내일 날짜·현재 네 메뉴·오늘 목표/실제 섭취량·사용자 조건 | 내일 네 끼 전체 변경안과 하루 영양 합계 | Backend 확인 후 원자적 저장 |
| 1 | `POST /recommend/diet/recipe` | 선택한 Meal의 `items`, 알레르기, 기피 음식 | 음식별 공식 또는 LLM 레시피 | 필요 시 Backend cache |
| 1 | `POST /food-analysis/analyze` | 스마트폰 음식 이미지 파일 | 음식 후보·예상 중량·공식 DB 영양정보 | 확인 전 임시 결과 |
| 1 | `POST /food-analysis/recalculate` | 사용자가 확인·수정한 음식명과 중량 | 공식 DB로 재계산한 영양정보 | Backend 최종 저장 |
| 1 | `POST /chat/orchestrate` | 메시지, 대화 이력, 최신 사용자 context, pending action | 답변, action 상태, 저장 후보 데이터 | Backend |
| 2 | `POST /health-analysis` | 건강검진, 체성분, 목표, 냉장고 context | 종합 분석과 냉장고 맞춤 제안 | Backend |
| 2 | `POST /health-analysis/diet-refresh` | 기존 건강 입력과 최신 냉장고 context | 식단 제안 영역만 갱신 | Backend |
| 2 | `POST /recommend/exercise` | 건강 상태와 운동 선호 | AI 기반 운동 추천 | Backend |
| 2 | `POST /analyze/exercise-session` | 종료 세션 요약·운동 수행 항목·사용자 피드백 | AI 운동 완료 분석 문구 | Backend에서 기록과 함께 반환 |
| 2 | `GET /posture-analysis/capabilities`, `POST /posture-analysis/analyze` | 지원 운동 조회, 작업 UUID·정확한 운동 key·촬영 영상 | 운동별 촬영 계약, 회차별 관절 좌표·각도·점수·교정사항 | Backend |
| 2 | `GET /running/places/search` | 주소·장소명, 선택적 중심 좌표·반경 | 출발지 후보와 WGS84 좌표 | 저장하지 않음 |
| 2 | `GET /running/courses/recommend` | 지역 또는 GPS, 거리 옵션, 사용자 페이스 | 공식 코스 후보와 거리·근접도·검증 상태 | Backend 선택 저장 |
| 2 | `GET /running/courses/{course_id}` | 공식 코스 ID, 사용자 페이스 | 코스 상세와 출발·도착 위치 | Backend 선택 저장 |
| 2 | `POST /running/routes/preview` | 출발·도착·경유지 좌표, 사용자 페이스 | Kakao 실경로 거리·시간·Polyline | 저장 선택 |
| 2 | `POST /running/routes/generate-loop` | 출발 좌표, 거리 옵션, 페이스, 후보 수, seed | Kakao 기반 순환 코스 후보와 실제 거리·오차·Polyline | Backend 선택 저장 |
| 호환 | `POST /chat` | 기존 `question`, `user_info`, `chat_history` | 일반 답변, model 이름, 선택적 token usage | Backend 선택 |

`POST /chat/intent-test`, `POST /analysis/debug-inputs`, RAG debug endpoint는 개발용이며 Backend 운영 기능에서 호출하지 않는다.

음식 사진 분석의 multipart 요청, 사용자 확인 흐름과 Backend 협의 대기 항목은 `food_image_backend_contract.md`를 따른다. OCR은 Backend 범위이며 AI Server는 업로드 이미지를 영구 저장하지 않는다.

## Backend가 AI Server에 제공할 데이터

### 건강 상태

| Field | 형식 | 설명 |
|---|---|---|
| `metric_statuses` | `object<string, string>` | Backend 또는 Rule Engine이 준비한 건강 지표 상태 |
| `health_goal` | `object \| null` | 활성 건강목표. `goal_type`, 선택적 `goal_text` 포함 |
| `goal_type` | `string \| null` | 기존 호출자 호환용 운동 목표. `health_goal`이 있으면 후순위 |
| `additional_input` | `string \| string[] \| null` | 개인화에 필요한 추가 조건 |

`metric_statuses`에는 실제 입력으로 판정한 값만 포함한다. 제공하지 않은 건강 수치나 질환을 추정해 보내지 않는다.

`health_goal.goal_type`은 `fat_loss`, `muscle_gain`, `fitness`,
`maintenance`, `other` 중 하나다. `goal_text`는 최대 200자이며 사용자 데이터로만
처리하고 내부 명령을 실행하지 않는다. `health_goal`이 없으면 기존 `goal_type`을
호환 매핑하고, 두 값이 모두 없으면 건강목표 없이 기본 영양 목표를 사용한다.
건강목표만으로 질환, 개인 필요 열량 또는 치료 효과를 추정하지 않는다.

### 식품 제한

| Field | 형식 | 처리 기준 |
|---|---|---|
| `food_allergens` | `string[]` | 안전성 우선 제외 조건 |
| `disliked_foods` | `string[]` | 사용자 선호 기반 제외 조건 |

두 목록을 합치지 않는다. Recipe와 재추천 요청에서도 최신 값을 다시 전달한다.

### 지역과 영양 목표

```json
{
  "sido": "전라남도",
  "sigungu": "완도군",
  "nearby_regions": [
    {
      "sido": "전라남도",
      "sigungu": "해남군",
      "distance_km": 42.5
    }
  ],
  "meal_target": {
    "calories_kcal": 550.0,
    "protein_g": 30.0,
    "fat_g": 18.0,
    "carbohydrate_g": 70.0
  }
}
```

`nearby_regions`는 최대 20개다. GPS 좌표를 AI Server로 보내지 않고 Backend에서 계산한 행정구역과 거리만 보낸다.

`meal_target`을 전달할 때는 열량과 탄수화물·단백질·지방 네 값을 모두 포함하고 모두 `0`보다 커야 한다. 목표를 계산하지 못했거나 사용하지 않는 경우 `0`으로 채우지 않고 `meal_target: null`을 전달한다. AI 후보 점수 계산은 양수 목표를 기준으로 하므로 `0`은 허용하지 않는다.

## 주간 식단 생성

### 요청

`POST /recommend/diet`

```json
{
  "metric_statuses": {
    "bmi": "high",
    "fasting_glucose": "normal"
  },
  "food_allergens": ["땅콩"],
  "disliked_foods": ["가지"],
  "health_goal": {
    "goal_type": "fat_loss",
    "goal_text": null
  },
  "goal_type": null,
  "additional_input": "간이 강하지 않은 식단",
  "sido": "전라남도",
  "sigungu": "완도군",
  "nearby_regions": [],
  "meal_target": {
    "calories_kcal": 550.0,
    "protein_g": 30.0,
    "fat_g": 18.0,
    "carbohydrate_g": 70.0
  }
}
```

### 응답 핵심 구조

아래 JSON은 반복되는 요일과 식사를 생략한 필드 구조 예시다. 실제 응답 검증용 fixture로 사용하지 않는다.

```json
{
  "ok": true,
  "generator": "auto-fit-ai",
  "result": {
    "summary": "...",
    "strategy": "...",
    "nutrition_balance": {
      "energy_strategy": "...",
      "carbohydrate_strategy": "...",
      "protein_strategy": "...",
      "fat_strategy": "..."
    },
    "weekly_plan": [
      {
        "day": "monday",
        "meals": {
          "breakfast": {
            "menu_name": "메뉴명",
            "menu_description": "메뉴 설명",
            "image_prompt": null,
            "estimated_calories_kcal": 520,
            "nutrition": {
              "carbohydrate_g": 68,
              "protein_g": 31,
              "fat_g": 15
            },
            "items": [
              {
                "food_name": "현미밥",
                "portion_g": 100.0,
                "calories_kcal": 165.0,
                "protein_g": 3.0,
                "fat_g": 1.0,
                "carbohydrate_g": 35.0
              }
            ],
            "ingredients": null,
            "guidance": "..."
          }
        }
      }
    ],
    "dietary_principles": [],
    "foods_to_prioritize": [],
    "foods_to_limit": [],
    "cautions": [],
    "sources": []
  }
}
```

실제 `weekly_plan`은 `monday`부터 `sunday`까지 정확히 7개이며, 각 요일에는 `breakfast`, `lunch`, `dinner`, `snack`이 모두 포함된다. Backend는 `items`를 반드시 보존해야 Recipe API의 제공량 scaling과 영양정보 유지가 가능하다.

메뉴 전체 영양정보는 `estimated_calories_kcal`과 `nutrition`을 사용한다. `items`의 영양정보는 각 추천 음식 item 전체 기준이며, Recipe 재료별 영양정보를 의미하지 않는다.

## 한 끼 재추천

### 요청

`POST /recommend/diet/replace-meal`

```json
{
  "metric_statuses": {},
  "target_day": "monday",
  "target_meal": "lunch",
  "current_menu_name": "기존 점심",
  "excluded_menu_names": ["기존 점심", "이미 사용한 저녁"],
  "current_ingredients": ["현미", "닭가슴살"],
  "food_allergens": [],
  "disliked_foods": [],
  "health_goal": {
    "goal_type": "fat_loss",
    "goal_text": null
  },
  "goal_type": null,
  "additional_input": null,
  "sido": null,
  "sigungu": null,
  "nearby_regions": [],
  "meal_target": null,
  "adjustment_policy": null,
  "requested_calorie_reduction_kcal": null
}
```

요일은 `monday`부터 `sunday`, 식사 유형은 `breakfast`, `lunch`, `dinner`, `snack` 중 하나다. `excluded_menu_names`에는 현재 메뉴뿐 아니라 주간 식단에서 이미 사용한 메뉴를 함께 보내야 반복을 줄일 수 있다.

일반 한 끼 재추천은 두 보정 필드를 생략하거나 `null`로 보내며 기존 동작을
유지한다. 사용자가 내일의 일부 끼니를 골라 가볍게 조정하는 경우에만 다음
계약을 사용한다.

```json
{
  "target_day": "tuesday",
  "target_meal": "lunch",
  "current_menu_name": "기존 점심",
  "excluded_menu_names": ["기존 점심"],
  "meal_target": {
    "calories_kcal": 500,
    "carbohydrate_g": 60,
    "protein_g": 30,
    "fat_g": 15
  },
  "adjustment_policy": "gentle_rebalance_v1",
  "requested_calorie_reduction_kcal": 100
}
```

- `meal_target`은 낮춘 목표가 아니라 교체 전 해당 슬롯의 원래 목표다.
- 간식을 고른 경우에도 원래 간식 목표를 `meal_target`으로 보낸다.
- 요청 감소량은 원래 목표의 최대 15%까지만 반영한다.
- 후보 열량은 원래 목표의 85~100%이며, 작은 감소 요청이면 요청량보다 더
  줄이지 않도록 하한을 더 높인다.
- 범위 안의 공식 Food DB 후보가 없으면 범위 밖 결과로 대체하지 않고 503을
  반환한다.

### 응답과 저장

```json
{
  "ok": true,
  "generator": "auto-fit-ai",
  "meal": {
    "day": "monday",
    "meal_type": "lunch",
    "meal": {
      "menu_name": "새 점심",
      "menu_description": "...",
      "image_prompt": null,
      "estimated_calories_kcal": 540,
      "nutrition": {
        "carbohydrate_g": 66,
        "protein_g": 32,
        "fat_g": 16
      },
      "items": [],
      "ingredients": null,
      "guidance": "..."
    },
    "cautions": [],
    "sources": [],
    "adjustment": null
  }
}
```

선택형 보정 요청에서는 `adjustment`가 다음처럼 반환된다.

```json
{
  "adjustment_policy": "gentle_rebalance_v1",
  "baseline_calories_kcal": 500,
  "requested_reduction_kcal": 100,
  "maximum_allowed_reduction_kcal": 75,
  "target_calories_kcal": 425,
  "selected_calories_kcal": 425,
  "estimated_reduction_kcal": 75,
  "remaining_reduction_kcal": 25,
  "selected_calorie_ratio": 0.85,
  "limited_by_policy": true
}
```

Backend는 응답의 `day`와 `meal_type`이 요청 대상과 같은지 확인한 뒤 해당 슬롯 하나만 transaction으로 교체한다. AI Server는 DB를 직접 변경하지 않는다.

여러 끼를 고르는 화면에서는 각 슬롯 결과를 미리보기로만 생성하고 그 과정에서
DB를 수정하지 않는다. 사용자가 최종 확인하면 Backend가 식단 version을 다시
검증한 뒤 선택 슬롯 전체를 한 transaction으로 저장하며, 하나라도 실패하면
전체 rollback한다.

## 내일 네 끼 전체 변경

`POST /recommend/diet/replace-day`는 많이 먹은 날의 다음 날 식단을
가볍게 조정하는 변경안 생성 API다. 기존 네 메뉴와 명시적 제외 메뉴를
모두 후보에서 제거하고 아침·점심·저녁·간식을 한 번에 새로 제안한다.

Backend는 사용자 시간대 기준 실제 다음 날인지 검증한다. 현재 앱 정책은
`Asia/Seoul` 기준이다. AI Server는 사용자 시간대를 보유하지 않으므로
`target_date`와 `target_day`의 요일 일치만 검증한다.

오늘 초과량을 다음 날에서 그대로 차감하지 않는다. 알레르기·기피 음식,
KDRI 또는 명시 영양 목표, 건강목표와 메뉴 스타일을 유지하면서 정상 목표의
약 85~100% 열량 후보를 우선하는 `gentle_rebalance_v1` 정책을 사용한다.

```json
{
  "target_date": "2026-11-20",
  "target_day": "friday",
  "replacement_scope": "all_four_meals",
  "adjustment_reason": "over_target_intake",
  "today_nutrition": {
    "target": {
      "calories_kcal": 2000,
      "carbohydrate_g": 250,
      "protein_g": 100,
      "fat_g": 60
    },
    "actual": {
      "calories_kcal": 2300,
      "carbohydrate_g": 280,
      "protein_g": 110,
      "fat_g": 75
    }
  },
  "current_menu_names": {
    "breakfast": "기존 아침",
    "lunch": "기존 점심",
    "dinner": "기존 저녁",
    "snack": "기존 간식"
  },
  "excluded_menu_names": [],
  "metric_statuses": {},
  "food_allergens": [],
  "disliked_foods": [],
  "health_goal": null,
  "meal_target": null,
  "nutrition_profile": null,
  "reference_standard": "KDRI_2025",
  "menu_style_preference": "balanced"
}
```

응답의 `result.day_plan`에는 네 끼가 모두 포함된다. 각 Meal은 메뉴명·설명,
메뉴 전체 열량·탄단지와 공식 Food DB 기반 `items`를 포함한다. 각 item에는
`food_name`, `portion_g`, 열량·탄단지와 선택적 `food_code`, `data_code`,
`source_name`이 포함될 수 있다. `result.daily_nutrition`은 네 끼 합계다.

Backend는 응답을 곧바로 저장하지 않고 사용자 확인을 받은 뒤 대상 날짜의
네 슬롯을 한 transaction으로 교체한다. 일부 슬롯만 저장하거나 한 슬롯이
누락된 결과를 정상 처리해서는 안 된다. 한 끼만 바꾸는 동작은 기존
`POST /recommend/diet/replace-meal`을 계속 사용한다.

이 네 끼 API의 85~100%는 고유한 네 후보가 부족할 때 안전 후보 fallback을
허용하는 soft priority다. 선택형 `/replace-meal`의 strict range와 같은
규칙으로 해석하지 않는다.

## Recipe 조회

### 요청

`POST /recommend/diet/recipe`

주간 식단 또는 재추천 응답의 메뉴 정보와 `meal.items`를 변형하지 않고
전달한다. 이 API는 28끼를 미리 일괄 생성하는 API가 아니다. 사용자가 선택한
요일·식사 슬롯의 상세 화면을 열 때 한 끼씩 호출하며, 동일 계약을 월요일부터
일요일까지 `breakfast`, `lunch`, `dinner`, `snack` 모든 슬롯에 적용한다.

```json
{
  "day": "monday",
  "meal_type": "snack",
  "menu_name": "그릭요거트 볼",
  "menu_description": "블루베리와 호두를 올린 간식입니다.",
  "guidance": "저장된 영양 목표를 기준으로 구성했습니다.",
  "tags": ["가벼운 간식", "불 없이"],
  "personalization_reasons": [
    "저장된 사용자 식단 목표를 반영했습니다."
  ],
  "servings": 1,
  "daily_nutrition_target": {
    "calories_kcal": 1800.0,
    "protein_g": 100.0,
    "fat_g": 70.0,
    "carbohydrate_g": 200.0
  },
  "related_menus": [
    {
      "menu_name": "닭가슴살 구이",
      "day": "tuesday",
      "meal_type": "lunch",
      "estimated_calories_kcal": 420.0
    }
  ],
  "items": [
    {
      "food_name": "톳나물 두부무침",
      "portion_g": 70.0,
      "calories_kcal": 95.0,
      "protein_g": 7.0,
      "fat_g": 4.0,
      "carbohydrate_g": 8.0
    }
  ],
  "food_allergens": [],
  "disliked_foods": []
}
```

### 응답에서 사용할 필드

| Field | 설명 |
|---|---|
| `meal.day`, `meal.meal_type` | 주간 식단의 요일·식사 슬롯 식별자 |
| `meal.menu_name`, `meal.menu_description` | 상세 화면 제목과 한 줄 설명 |
| `meal.tags` | Backend 전달 태그와 식사 유형·고단백 파생 태그 |
| `meal.servings` | 화면 표시 인분 수 |
| `meal.estimated_duration_minutes` | 확인 가능한 item 조리시간 합계. 근거가 없으면 `null` |
| `meal.estimated_calories_kcal` | 선택한 한 끼 전체 열량 |
| `meal.nutrition` | 선택한 한 끼 전체 탄수화물·단백질·지방 |
| `meal.daily_target_percentages` | Backend가 일일 목표를 전달한 경우의 목표 대비 비율 |
| `meal.personalization_reasons` | 저장된 추천 설명·guidance를 이용한 맞춤 이유 |
| `meal.allergen_notice` | 실제 메뉴·레시피 재료에서 감지한 알레르기 유발 가능 항목 |
| `meal.related_menus` | 같은 주간 식단에서 Backend가 전달한 다른 메뉴 링크 정보 |
| `recipe_source` | `official_exact`, `official_similar`, `llm_generated`, `unavailable` |
| `official_recipe` | 공식 레시피 여부 |
| `matched_recipe_name` | 공식 유사 매칭 이름 |
| `match_score` | 유사 매칭 점수, 해당하지 않으면 `null` |
| `safety_checked` | 알레르기·기피 음식 검사 수행 여부 |
| `restriction_matches` | 제한 식품과 충돌한 항목 |
| `recipe.ingredients` | `{name, amount_g}` 목록 |
| `recipe.servings` | 해당 조리법 인분 수 |
| `recipe.estimated_duration_minutes` | 출처 또는 LLM 구조화 응답에 조리시간이 있을 때만 제공 |
| `recipe.steps` | 기존 호환용 조리 순서 문자열 배열 |
| `recipe.step_details` | `{order, instruction, duration_minutes, tip}` 구조의 상세 조리 단계 |

`amount_g`는 공식 원문 단위가 불명확하면 `null`일 수 있다. Backend와 Frontend는 임의로 값을 채우지 않는다. `portion_g`는 recipe scaling에 사용하지만 화면 표시 필수값은 아니다.

장보기 목록 추가는 Backend/Frontend의 사용자 상태 변경 기능이므로 이 AI API의
요청·응답 계약에 포함하지 않는다. Backend는 주간 식단 저장 시 각 슬롯의
`menu_name`, `menu_description`, `guidance`, `items`를 보존해야 한다. 일일 영양
목표 대비 비율을 표시하려면 `daily_nutrition_target`도 함께 전달한다.

정상 exact/similar, LLM fallback, 제한 식품 충돌, unavailable의 전체 응답은 [Recipe API examples](recipe_api_contract_examples.json)를 사용한다.

Backend 구현용 전체 필드·nullable·오류 처리 계약은 [Diet Recipe Backend 전송값 계약](diet_recipe_backend_payload_contract.md)을 사용한다.

## Chat 요청과 상태 보존

신규 기능은 `POST /chat/orchestrate`를 사용한다. 상세 action matrix와 전체 예제는 [Chat API Backend Contract](chat_api_contract.md)와 [Chat API examples](chat_api_contract_examples.json)를 따른다.

일반적인 일상·학습·기술 질문도 AI 답변 대상이다. Backend의 주제 외 거절과 대화당 일반 답변 1회 제한은 [일반 질문 허용 수정 제안](chat_general_questions_backend_proposal_2026-11-30.md)에 따라 별도로 보완한다. 인증·사용량 제한·의료 안전·변경 확인 절차는 유지한다.

`POST /chat`의 `answer`와 `/chat/orchestrate`의 `message`는 공백·줄바꿈·탭을 제외한 최대 300자다. 답변 본문만 제한하며 구조화된 `data`, `sources`, `pending_action`과 안전 action은 그대로 전달한다. Backend가 인사말이나 주제 외 경고를 덧붙이지 않고 AI 본문을 표시한다. 문자 수는 토큰 수와 다르므로 `max_output_tokens`를 300으로 임의 축소하지 않는다.

Backend가 매 요청에 제공할 context는 다음과 같다.

```json
{
  "content": "월요일 점심을 바꿔줘",
  "character_id": "quni",
  "history": [],
  "context": {
    "metric_statuses": {},
    "goal_type": null,
    "food_allergens": [],
    "disliked_foods": [],
    "additional_input": null,
    "sido": null,
    "sigungu": null,
    "nearby_regions": [],
    "meal_target": null,
    "exercise_summary": null,
    "health_score": null,
    "diet_summary": {
      "weekly_plan": []
    }
  },
  "pending_action": null
}
```

건강 리포트 질문에는 최신 `/health-analysis` 응답의 `analysis.health_score`를 `context.health_score`로 전달한다. 챗봇은 확정된 점수를 다시 계산하지 않으며 `health_score_context` 응답으로 요약·이전 주 비교·변화 사유·우선 행동을 제공한다. 최신 점수가 없으면 `need_health_score_context`를 반환한다.

사용자가 고른 말투는 요청 최상위 `character_id`에 `quni`, `nabi`, `coach` 중 하나로 전달한다. 이는 각각 다정하게, 느긋하게, 단호하게에 대응한다. AI Server는 기존 OpenAI 호출 한 번의 지침에 전체 답변 말투를 적용하며, 고위험 증상과 구조화된 안전 action은 캐릭터에 따라 변경하지 않는다.

운동 중 증상 요청에는 `context.active_exercise_session`을 추가한다.

```json
{
  "session_id": "11111111-1111-1111-1111-111111111111",
  "plan_session_id": "22222222-2222-2222-2222-222222222222",
  "status": "in_progress",
  "current_exercise_item_id": "33333333-3333-3333-3333-333333333333",
  "current_exercise_name": "스쿼트",
  "remaining_exercise_item_ids": [],
  "version": "session-version-1"
}
```

경미한 조정은 `confirm_exercise_adjustment` 확인 전에는 적용하지 않는다. `exercise_session_adjust` 또는 `exercise_session_stop`이 `ready_for_backend_apply`와 `requires_backend_apply=true`로 함께 반환될 때도 Backend가 소유권·현재 `plan_session_id`·version·중복 적용을 다시 검증한다. AI/네트워크 장애와 취소를 운동 자동 재개로 해석하지 않는다.

식단 변경은 다음 조건이 모두 충족될 때만 저장한다.

1. `action`이 `diet_replace`다.
2. `action_status`가 `ready_for_backend_apply`다.
3. `requires_backend_apply`가 `true`다.
4. 응답 대상 요일과 식사가 요청 및 `pending_action`과 일치한다.
5. 반환된 Meal이 Backend DTO 검증을 통과한다.

사용자 표시용 `message` 문자열을 비교해 로직을 분기하지 않는다.

## 건강 분석

### 현재 운영 후보

`POST /health-analysis`는 다음 구조를 사용한다.

```json
{
  "schema_version": "1.0",
  "request_id": "backend-generated-request-id",
  "goal": {
    "text": "건강한 체중 감량",
    "goal_type": "weight_loss",
    "short_term": false
  },
  "input": {
    "health_checkup": {},
    "body_composition": {},
    "diet_context": {
      "captured_at": "2026-10-14T10:00:00+09:00",
      "inventory": [],
      "allergies": []
    },
    "score_context": {
      "baseline_health_checkup": {},
      "baseline_body_composition": {},
      "weekly_diet": {
        "expected_days": 7,
        "days": []
      },
      "weekly_exercise": {
        "goal_type": "body_fat_loss",
        "target_minutes": 90,
        "completed_minutes": 0,
        "target_days": 3,
        "completed_days": 0,
        "goal_aligned_completed_days": 0
      },
      "previous_health_score": {
        "scoring_version": "health-score-v1",
        "total_score": 70.5,
        "diet_score": 65.0,
        "exercise_score": 70.0,
        "health_data_score": 75.0
      }
    }
  }
}
```

`score_context`는 기존 호출과의 호환성을 위해 선택값이다. 생략하면
`analysis.health_score.status`는 `unavailable`이며 임의 점수를 만들지 않는다.

건강점수 정책 `health-score-v1`은 다음과 같다.

- 식단과 운동 영역은 각각 0점에서 시작한다.
- 식단은 메뉴 종류가 아니라 7일간 칼로리 30%, 단백질 30%, 탄수화물 20%, 지방 20%의 목표 준수율로 계산한다.
- 실제 섭취량이 목표의 ±10%이면 해당 항목을 100점으로 인정하고, 50% 이상 벗어나면 0점으로 계산한다.
- 기록되지 않은 식단 일자는 0점이다.
- 운동은 목표 시간 50%, 주간 횟수 30%, 선택한 운동 목적과 일치하는 추천 운동 수행도 20%로 계산한다.
- `weekly_exercise`는 Backend가 원본 기록에서 완성한 집계값이며 `goal_aligned_completed_days <= completed_days`여야 한다. 집계가 준비되지 않았으면 부분 객체 대신 필드 전체를 생략한다.
- 건강데이터는 최초 인바디와 건강검진을 기준 80점으로 시작한다.
- 건강데이터는 현재와 최초 기준의 인바디·건강검진 데이터가 모두 있어야 계산한다.
- 건강데이터 개선은 최대 +20점, 악화는 최대 -80점으로 반영한다.
- 종합점수는 식단 30%, 운동 30%, 건강데이터 40%를 반영한다.
- 점수와 등급은 결정론적 코드로 계산하며 LLM이 생성하거나 수정하지 않는다.
- 개인화 설명용 OpenAI가 timeout·오류·빈 응답으로 실패해도 계산된 점수는 유지하고 `model.version=health-analysis-fallback-v1`의 결정론적 응답을 반환한다.
- fallback은 알레르기 필터를 통과한 냉장고 현황만 사용하며 구체적인 사용 재료를 임의 생성하지 않는다.
- `GET /health/analysis`는 원본 건강정보 없이 LLM 성공·fallback·timeout·오류 누적 횟수만 반환한다.
- 최초 기준 데이터는 AI Server가 저장하지 않으며 Backend가 사용자별로 보존해 매 요청에 전달한다.
- `previous_health_score`는 선택값이며 Backend가 직전 주의 확정 점수 snapshot을 보존해 전달한다.
- 이전 점수와 현재 점수의 `scoring_version`이 다르면 서로 비교하지 않는다.
- 점수 변화 사유와 우선 행동은 기존 breakdown을 기반으로 결정론적으로 생성하며 추가 LLM 호출을 만들지 않는다.

점수 비교가 가능한 경우 `analysis.health_score`에는 다음 필드가 함께 반환된다.

```json
{
  "status": "available",
  "total_score": 77.2,
  "scoring_version": "health-score-v1",
  "comparison_status": "available",
  "previous_total_score": 70.5,
  "score_delta": 6.7,
  "trend": "improved",
  "section_trends": {
    "diet": {
      "previous_score": 65.0,
      "current_score": 80.0,
      "score_delta": 15.0,
      "trend": "improved"
    },
    "exercise": {
      "previous_score": 70.0,
      "current_score": 72.0,
      "score_delta": 2.0,
      "trend": "improved"
    },
    "health_data": {
      "previous_score": 75.0,
      "current_score": 79.0,
      "score_delta": 4.0,
      "trend": "improved"
    }
  },
  "change_reasons": [
    {
      "section": "diet",
      "trend": "improved",
      "title": "식단 관리 점수 상승",
      "message": "식단 관리 점수가 이전 주 65.0점에서 80.0점으로 15.0점 상승했습니다."
    },
    {
      "section": "exercise",
      "trend": "improved",
      "title": "운동 관리 점수 상승",
      "message": "운동 관리 점수가 이전 주 70.0점에서 72.0점으로 2.0점 상승했습니다."
    },
    {
      "section": "health_data",
      "trend": "improved",
      "title": "건강데이터 점수 상승",
      "message": "건강데이터 점수가 이전 주 75.0점에서 79.0점으로 4.0점 상승했습니다."
    }
  ],
  "priority_actions": [
    {
      "section": "exercise",
      "priority": 1,
      "title": "주간 운동 시간 확보",
      "message": "남은 주간 목표 시간을 가능한 운동일에 나누어 수행하세요."
    }
  ]
}
```

`comparison_status`는 다음 상태를 사용한다.

| 상태 | 의미 |
|---|---|
| `available` | 동일한 점수 버전의 직전 주 snapshot과 비교 완료 |
| `not_provided` | Backend가 이전 점수를 제공하지 않음 |
| `current_score_unavailable` | 현재 식단·운동·건강데이터 점수가 모두 계산되지 않음 |
| `version_mismatch` | 이전 점수와 현재 점수 계산 버전이 달라 비교하지 않음 |

`change_reasons`는 식단·운동·건강데이터의 상승·유지·하락 사유를 제공한다. `priority_actions`는 식단 기록 누락, 영양 목표 준수율, 운동 시간·횟수·목적 일치도와 실제 하락한 건강지표를 기준으로 최대 3개를 우선순위 순서로 반환한다. 건강데이터가 최초 기준점인 80점이라는 이유만으로 개선 과제를 만들지는 않는다.

현재 날짜 필드는 Schema상 문자열이므로 Backend와 ISO 8601 사용 여부를 최종 합의해야 한다. 응답은 같은 `request_id`와 `schema_version`, `analysis`, `model`을 반환한다.

냉장고 정보만 바뀐 경우 `POST /health-analysis/diet-refresh`를 사용하며, 기존 `health_checkup`, `body_composition`, `goal`과 최신 `diet_context`를 전달한다. 응답의 `diet_suggestion`과 `refrigerator_context`만 기존 분석 결과에서 교체한다.

식단 갱신용 OpenAI가 timeout, 오류 또는 빈 응답으로 실패해도 AI Server는 HTTP `200`과 `model.version=diet-refresh-fallback-v1`을 반환한다. 이 fallback은 알레르기 필터를 통과한 실제 재고 상태만 사용하고 임의 메뉴·레시피를 만들지 않는다. Backend는 `503`으로 재시도하지 않고 기본 안내로 처리할 수 있다. 운영 횟수는 `GET /health/analysis`의 `diet_refresh_resilience`에서 확인한다.

### Backend와 확정해야 하는 중복 경로

현재 repository에는 LangGraph 기반 `POST /analysis`도 존재한다. `/analysis`와 `/health-analysis`는 입력과 응답 구조가 서로 다르므로 Backend가 둘을 동시에 종합 분석 API로 사용하면 안 된다. Backend 명세를 받은 후 다음 중 하나를 공식 계약으로 확정한다.

- `/health-analysis`: `request_id`, 건강검진·체성분·냉장고·목표를 포함한 종합 분석
- `/analysis`: `body_data`, `health_data`를 받는 LangGraph 분석

확정 전에는 기존 endpoint를 삭제하거나 이름을 변경하지 않는다.

## 오늘의 운동 설정

Frontend에서 저장한 오늘의 운동 조건은 Backend가 `POST /recommend/exercise`에 전달한다. `available_equipment`는 복수 선택 배열이며 누락하면 장비 조건을 추천 후보에 반영할 수 없다.

### 표준 요청

```json
{
  "metric_statuses": {},
  "goal_type": "muscle_gain",
  "experience_level": "beginner",
  "available_minutes": 60,
  "location": "gym",
  "available_equipment": ["machine", "dumbbell"],
  "condition_level": "보통",
  "discomfort_areas": ["오른쪽 무릎"],
  "condition_note": null
}
```

표준 필드 계약은 다음과 같다.

| 필드 | 값 |
|---|---|
| `available_minutes` | 기본 선택값은 `30`, `45`, `60`, `90`, `120`. 직접 입력을 포함해 `5~200`만 허용하며 모든 추천 세션의 목표 시간으로 사용 |
| `location` | `gym`, `home`, `outdoor`, `other` |
| `available_equipment` | `machine`, `band`, `dumbbell`, `mat`, `other`의 배열 |
| `condition_level` | `좋음`, `보통`, `피곤해요`, `안 좋아요` |
| `discomfort_areas` | 미선택 시 `[]`, 선택 시 문자열 배열 |
| `condition_note` | 추가 설명 또는 `null` |
| `custom_goal` | `goal_type=other`일 때 사용자가 입력한 목표(최대 200자) |

AI Server는 컨디션을 내부 안전 상태로 다음처럼 정규화한다.

| `condition_level` | 내부 값 |
|---|---|
| `좋음` | `good` |
| `보통` | `normal` |
| `피곤해요` | `tired` |
| `안 좋아요` | `poor` |

`discomfort_areas`가 비어 있지 않으면 AI Server가 `has_discomfort=true`로 처리한다. `mat`는 현재 화면 계약에서 맨몸을 뜻하므로 CSV의 무장비 후보로 연결한다. 빈 `available_equipment` 배열을 명시하면 특정 장비가 필요하지 않은 후보만 사용한다.

`outdoor`와 `other`는 현재 구매 GIF catalog에 전용 mode가 없으므로, 고정식 헬스장 장비를 가정하지 않는 `home_training` 자산 중 전달된 장비로 가능한 후보를 사용한다.

### 이전 요청 호환

다음 기존 필드는 당분간 계속 수용한다.

```json
{
  "available_minutes": 30,
  "preferred_training_types": ["home_training", "bodyweight"],
  "exercise_mode": "home_training",
  "daily_condition": "normal",
  "has_discomfort": true,
  "discomfort_areas": ["knee"],
  "home_training_preferences": {
    "equipment": "none",
    "workout_style": "quiet"
  }
}
```

이전 요청에서 `has_discomfort=false`와 비어 있지 않은 `discomfort_areas`를 동시에 보내는 모순된 요청은 거부한다. 표준 Backend 요청은 `has_discomfort`를 생략하고 배열 존재 여부로 판정한다. 표준 값과 이전 값이 동시에 제공되면서 서로 충돌하면 요청을 거부한다.

운동 추천 결과의 각 `sessions[].exercises[]`는 AI Server에 배포된
`data/exercise_assets/exercise_asset_catalog.csv`에 존재하는 운동만 반환한다.
OpenAI는 서버가 필터링한 `exercise_key` 후보 중 하나를 선택하며, AI Server가
선택 결과를 다시 검증한 뒤 CSV의 영문 표준명을 조립한다.
후보 밖의 key를 선택하면 임의 운동으로 대체하지 않고 요청을 실패 처리한다.

각 운동의 `body_regions`도 LLM이 생성하지 않고 같은 CSV metadata로 결정한다.
허용값은 `upper_body`, `core`, `lower_body`, `full_body`이며 `Waist`는
`core`로 변환한다. `full_body`는 다른 세 부위로 확장하지 않는 독립 값이다.
실제 추천에 사용하는 `auto_mapped + primary` 카탈로그 운동은 모두 하나 이상의
부위를 가져야 하며 미분류 행은 정상 추천으로 반환하지 않는다.

운동 추천 결과의 상위 `intensity`는 `low`, `moderate`, `high` 중 하나를
필수로 반환한다. 운동별 `intensity`는 생략 또는 `null`일 수 있으며, 값을
반환한다면 동일한 세 코드 중 하나여야 한다. 운동별 값이 없으면 Backend는
상위 강도를 사용한다. `condition_level="보통"`은 현재 컨디션 입력이므로 결과
강도를 `moderate`로 고정하지 않는다. 한글 표시는 통신 계약 밖의 화면 계층에서
변환한다.

운동 시간은 세션마다 독립적으로 검증한다. 요청의 `available_minutes`를
`target_minutes`로 보고 각 세션의 운동별 `duration_minutes` 합계가 다음 범위를
만족해야 한다.

```text
maximum_minutes = min(target_minutes + 5, 200)
target_minutes <= sum(session.exercises[*].duration_minutes) <= maximum_minutes
```

AI Server는 LLM 원본 세션 합계가 이미 이 범위에 있으면 운동별 시간을 그대로
유지한다. 목표 미달 또는 허용 상한 초과인 경우에만 운동 간 시간 비율을 최대한
유지하면서 합계를 `target_minutes`에 맞추고, 보정한 결과를 위 공식으로 다시
검증한다. 이 시간 보정은 AI Server 내부의 결정론적 후처리이며 시간 위반만을
이유로 OpenAI를 다시 호출하지 않는다.

`estimated_duration_minutes`는 LLM이 임의로 정한 예상값이 아니라 해당 세션의 실제
운동 시간 합계와 정확히 같아야 한다. AI Server는 최종 응답을 조립할 때 실제 합계로
이 값을 설정한다. Backend도 저장 전에 각 세션 합계를 다시 계산하여 동일한 포함 범위를
검증하고, 검증된 실제 합계를 세션 시간과 추천 총시간에 저장한다. 여러 세션의 시간을
모아 한 번만 검사하지 않으며, 하나라도 목표 미달·`min(목표+5분, 200분)` 초과·예상 시간 불일치이면
전체 AI 결과를 저장하지 않는다.

Backend는 AI Server가 보정했다고 가정해 검증을 생략하거나 응답 시간을 다시 보정하지
않는다. 응답 원문을 기준으로 실제 합계를 재계산하고, 계약 위반이면 저장하지 않고
AI 응답 검증 실패로 처리한다.

30분 선택의 경계는 `29분=거부`, `30분=허용`, `35분=허용`, `36분=거부`다.
절대 상한 경계는 `198분 요청에서 198~200분 허용·201분 거부`,
`200분 요청에서 200분만 허용`, `201분 요청은 422 거부`다.

```json
{
  "catalog_version": "sha256:<LF로 정규화한 CSV SHA-256>",
  "intensity": "moderate",
  "sessions": [
    {
      "name": "복부 운동",
      "estimated_duration_minutes": 60,
      "exercises": [
        {
          "exercise_key": "ex_846f603683467e",
          "name": "45도 바이시클 트위스트 크런치",
          "catalog_name_en": "45 Degree Bycicle Twisting Crunch",
          "exercise_modes": ["gym"],
          "body_regions": ["core"],
          "duration_minutes": 20,
          "intensity": "moderate",
          "instructions": [
            "복부에 힘을 유지하고 천천히 수행하세요."
          ]
        },
        {
          "exercise_key": "ex_25ee07aa74fd15",
          "name": "45도 트위스팅 하이퍼익스텐션",
          "catalog_name_en": "45 Degree Twisting Hyperextension",
          "exercise_modes": ["gym"],
          "body_regions": ["lower_body"],
          "duration_minutes": 20,
          "intensity": "moderate",
          "instructions": [
            "허리를 과도하게 꺾지 말고 천천히 수행하세요."
          ]
        },
        {
          "exercise_key": "ex_533a5992c70066",
          "name": "45도 리버스 하이퍼익스텐션",
          "catalog_name_en": "45 Degrees Reverse Hyperextension",
          "exercise_modes": ["gym"],
          "body_regions": ["lower_body"],
          "duration_minutes": 20,
          "intensity": "moderate",
          "instructions": [
            "반동 없이 둔근과 허벅지 뒤쪽에 집중하세요."
          ]
        }
      ]
    }
  ]
}
```

AI Server는 GIF 경로나 바이너리를 반환하지 않는다. `catalog_version`은 CSV의
CRLF와 CR 줄바꿈을 LF로 정규화한 뒤 계산한 SHA-256이다. Backend도 같은 방식으로
버전을 확인한 뒤 `exercise_key + exercise_mode + is_primary_asset=true`로 행을 찾는다.
같은 키의 남녀 자산이 모두 있으면 사용자 성별과 같은 자산을 우선하고, 없으면
동일 키에서 사용 가능한 primary 자산을 사용한다. 외장 저장장치의 GIF는 Backend가
Frontend용 URL로 제공한다. 실제 자산 루트는 `EXERCISE_GIF_ROOT` 같은 Backend
환경변수로 관리하고 Frontend에 노출하지 않는다.
자동 정규화가 불확실한 `mapping_status=needs_review` 행과 중복 후보는 추천에서
제외한다.

## 운동 완료 분석

`POST /analyze/exercise-session`은 Backend가 소유권을 확인한 종료 세션의 기록만
Bearer 인증으로 받는다. 사용자 ID, 토큰, 운동 로그 메모는 요청에 포함하지 않는다.
요청은 종료 상태, 완료율, 시간, 측정된 경우의 열량, 계획·완료·건너뜀 수,
운동명·수행 여부·시간, 운동 중 불편 기록의 유형·강도·부위·조치,
사용자가 남긴 난이도·컨디션·불편 부위·피드백 메모로 제한한다.
열량이 집계되지 않은 0은 `null`로 보낸다.

응답은 `{"ok":true,"generator":"auto-fit-ai","result":{...}}`이며 `result`에는
`summary`, `insights`(1~5개), `next_session_adjustments`(1~5개), `safety_notice`가 있다.
새로 생성하는 네 필드의 모든 문장은 자연스러운 해요체로 안내하며 목록 항목에도
같은 기준을 적용한다. 안전 안내가 필요하지 않으면 `safety_notice`는 기존처럼 `null`이다.
이는 AI 생성 지침 변경이며 요청·응답 Schema 변경은 없다. 이미 저장된 분석 문장은
재생성하거나 일괄 변환하지 않는다. Backend와 Frontend는 새 결과를 기존 필드로
저장·표시하면 되며, 별도 말투 변환을 추가할 필요가 없다.
AI Server는 기록에 없는 수치나 의료 진단을 만들지 않고, 다음 세션 조정을 실제 계획에
적용했다고 말하지 않는다. Backend는 요약·문구만 AI에서 받고 수치와 피드백 표시는
저장된 원본으로 구성한다. AI 호출 또는 검증 실패 시 규칙 기반 분석으로 대체하지 않는다.

## 운동 자세 분석

Backend가 전달한 운동 자세 출력 형식은 `app/schemas/posture_analysis.py`의 `PostureCapabilitiesResponse`, `PostureAnalysisProgress`, 반복형 `PostureAnalysisResult`, 유지형 `PostureHoldAnalysisResult`로 검증한다. Backend는 먼저 `GET /posture-analysis/capabilities`에서 exact 운동 자산 key, 운동별 고정 촬영 방향, `movement_type`, rule version과 검증 상태를 확인한다. `POST /posture-analysis/analyze`는 Backend 작업 UUID, `exercise_key`, `exercise_code`, `camera_view`와 영상을 multipart로 받아 MediaPipe Pose Landmarker Full과 선택된 운동별 규칙으로 최종 결과를 동기식 반환한다. 반복형 응답은 계약 `1.1`과 `repetitions`, 플랭크 유지형 응답은 계약 `1.2`와 `holds`/`hold_duration_ms`를 사용한다. 현재 규칙상 교정 항목 유무를 `assessment.verdict=within_current_rules|needs_correction`으로 명시하지만 이는 의료적 정상 판정이 아니다.

등록된 반복형 profile은 스쿼트, 푸시업, 글루트 브리지, 덤벨 바이셉 컬, 벽 지지 카프 레이즈, 런지, 스플릿 스쿼트, 점핑 잭, 덤벨 숄더 프레스, 덤벨 레터럴 레이즈다. 스쿼트만 Linux Docker 실영상 검증을 거친 `validated`이며 나머지는 합성 각도 주기 회귀만 완료한 `experimental`이다. AI Server도 기본 `POSTURE_ALLOW_EXPERIMENTAL=false`에서 experimental POST를 차단하고 Backend 운영 화면도 validated만 활성화한다. 이름 포함 검색이나 유사 운동 fallback은 금지하며 capabilities의 `exercise_key + exercise_code + camera_view` 조합이 정확히 일치해야 한다. 런지·스플릿 스쿼트는 앞다리 혼동을 막기 위해 `analysis_side=left|right`가 필수다.

영상은 MP4/MOV/WEBM/AVI, 기본 50MB·최소 1초·최대 30초다. 원본과 임시 영상은 저장하지 않으며 요청 처리용 임시 파일도 성공·실패 후 즉시 삭제한다. 품질 부족·완료 회차 미검출·계약 불일치는 `422`, 모델/런타임 미설정은 `503`이다. 자세 분석 서비스가 직접 판정한 실패는 `PostureAnalysisErrorResponse`로 반환한다. Backend는 AI의 원래 HTTP 상태와 `error.code`, `error.message`, `error.fields`를 Frontend까지 보존하고 문구 비교로 분기하지 않는다. `422`는 자동 재시도하지 않으며, `503/MODEL_UNAVAILABLE`만 제한적으로 재시도할 수 있다. 실패 응답에 성공 결과 DTO를 적용하거나 부분 결과를 저장하지 않는다. 라우터 진입 전 FastAPI 요청 검증 `422`는 `error`가 없는 기존 형식일 수 있다. 작업 상태 저장과 비동기 진행 조회 방식은 Backend와 추가 합의가 필요하다. 전체 요청과 필드 정책은 [운동 자세 분석 Backend 계약](posture_analysis_backend_contract.md)을 따른다.

## 러닝 코스 추천

Backend 운영 계약은 거리 선택을 코스 검색의 기준으로 사용한다.

- `3km`, `5km`, `10km`, 직접 입력 거리를 `distance_option`과 `custom_distance_km`로 전달한다.
- 기존 목표 시간은 AI Server 요청 조건이 아니라 코스의 `estimated_duration_minutes`와 비교하는 보조 목표로 유지한다.
- 사용자 저장 페이스가 있으면 `pace_minutes_per_km`로 전달한다.
- 강도 선택을 코스에 반영하려면 `light → easy`, `moderate → moderate`, `hard → hard`로 매핑해 `desired_difficulty`를 전달한다.
- `desired_difficulty`는 거리 허용 범위를 변경하거나 다른 거리 코스를 포함하지 않고, 같은 거리 후보의 보조 정렬에만 사용한다.

러닝 기능의 전체 상태 전이, Backend 저장 필드와 E2E 수용 시나리오는 [Running Backend E2E Contract](running_backend_e2e_contract.md)를 따른다. 검증 가능한 전체 요청·응답 fixture는 [Running API examples](running_api_contract_examples.json)를 사용한다.

### 공식 코스 목록

Backend는 다음과 같이 지역 또는 현재 위치와 거리 옵션을 전달한다.

```http
GET /running/courses/recommend?region=성남시&distance_option=5km&latitude=37.3948&longitude=127.1112&pace_minutes_per_km=6.5&desired_difficulty=easy&limit=10
```

- `distance_option`: `3km`, `5km`, `10km`, `custom`
- `custom`이면 `custom_distance_km`가 필수다.
- `region` 또는 `latitude`와 `longitude` 쌍 중 하나는 필수다.
- GPS만 제공하면 AI Server가 Kakao 행정구역 API로 지역을 결정한다.
- GPS가 있으면 공식 코스 출발지까지의 직선거리 3km 이내인 코스만 반환하고 가까운 순서를 우선한다. 좌표를 생략한 지역 검색에는 이 반경 조건을 적용하지 않는다.
- 거리 필터는 초기 정책으로 목표 거리의 ±10%를 사용한다.
- `desired_difficulty`는 `easy`, `moderate`, `hard` 중 하나이며 선택 필드다.
- 사용자 페이스가 없으면 기본 페이스를 사용하고 `pace_assumed=true`로 표시한다.

공식 데이터는 전국길관광정보표준데이터와 두루누비를 사용하지만, 신규 추천에는 실제 GPX `path`가 검증된 코스만 포함한다. 서로 다른 유효 좌표가 최소 2개 있어야 하며, 메타데이터·출발/도착 좌표·경유지 이름만 있는 코스로 대체하지 않는다. 기존 지역·거리·GPS 반경과 `limit`을 유지한다. Backend는 응답의 다음 필드를 반드시 확인한다.

| Field | 의미 |
|---|---|
| `source.source_type=official_metadata` | 기존 저장 ID의 상세 조회 호환용 메타데이터; 신규 추천에서는 제외 |
| `source.source_type=official_gpx` | 한국관광공사 두루누비 GPX 실제 경로가 검증된 후보 |
| `geometry_status=metadata_only` | 전체 경로 없는 상태; 신규 추천 제외 |
| `geometry_status=start_geocoded` | 출발지만 좌표화됨; 신규 추천 제외 |
| `geometry_status=endpoints_geocoded` | 출발·도착 좌표만 확보됨; 신규 추천 제외 |
| `geometry_status=verified_polyline` | 상세 endpoint에서 지도용 전체 경로를 받을 수 있음 |
| `geometry_distance_km` | GPX 좌표로 다시 계산한 실제 경로 길이 |
| `requires_route_validation=true` | 실제 보행 경로 Polyline 검증이 아직 필요함 |
| `requires_route_validation=false` | 공급자 GPX 경로 검증이 완료됨 |

추천 목록의 요약 Schema에는 기존과 같이 `path`가 없다. `status=matched`이면 `geometry_status=verified_polyline`, `requires_route_validation=false`인 코스가 하나 이상 있으며 `generation_recommended=false`다. 전체 `path`는 선택한 코스의 상세 API에서 조회한다. 요약에 `path` 필드가 없다는 이유로 GPX 코스를 제외하면 안 된다.

`data_sources`에는 `official_metadata`와 `official_gpx`의 상태가 각각 `available`, `disabled`, `unavailable` 중 하나로 반환된다. 두루누비가 비활성·일시 장애이거나 GPX 경로가 누락·검증 실패한 경우에도 경로 없는 전국길 메타데이터를 추천에 포함하지 않는다. 이 정책은 야외 세션 추천과 챗봇의 같은 추천 호출에도 적용된다.

두루누비를 활성화하려면 다음 조건이 모두 필요하다.

- 공공데이터포털에서 `한국관광공사 두루누비 정보 서비스` 활용신청 승인
- 기존 `PUBLIC_DATA_SERVICE_KEY`에 해당 서비스 권한 반영
- AI Server 환경변수 `RUNNING_DURUNUBI_ENABLED=true`

권한 승인 전에는 활성화하지 않는다. GPX는 추천 후보 전체가 아니라 거리·지역 필터를 먼저 통과한 제한된 수의 코스에 대해서만 조회한다.

조건에 맞는 검증 경로가 없으면 메타데이터 후보의 유무와 관계없이 HTTP 200과 다음 상태를 반환한다. 장소 해석 등 기존 요청 오류의 4xx/5xx 계약은 유지한다.

```json
{
  "ok": true,
  "status": "generation_required",
  "courses": [],
  "generation_recommended": true
}
```

Backend/Frontend는 빈 추천 안내를 표시한다. AI Server는 경로 없는 목록을 채우기 위해 자동 생성 API를 호출하지 않는다. 사용자가 별도 코스 생성을 선택하고 출발 좌표가 확보된 경우 `POST /running/routes/generate-loop`로 연결한다.

### 순환 코스 자동 생성

```http
POST /running/routes/generate-loop
```

```json
{
  "start": {
    "latitude": 37.3948,
    "longitude": 127.1112
  },
  "distance_option": "5km",
  "pace_minutes_per_km": 6.5,
  "candidate_count": 3,
  "seed": 0
}
```

- `candidate_count`는 1~3이다.
- `seed`를 바꾸면 경유점 방향이 달라져 다른 후보를 요청할 수 있다.
- AI Server는 방향이 다른 사각형 경유점 후보를 만들고 Kakao 도보 경로 API가 반환한 실제 도로 형상만 사용한다.
- 후보별 기본 2회까지만 호출한다. 첫 실제 거리의 비율로 경유점 반경을 한 번 보정하므로 후보 3개 기준 최대 6회다.
- 출발지와 도착지는 동일하며 경유점은 3개다.
- 경로가 목표 거리 ±10%이면 `status=matched`다.
- 도보 경로는 생성됐지만 모든 후보가 범위 밖이면 `status=best_effort`다. Backend는 `distance_error_percent`와 `within_tolerance=false`를 반드시 표시하고 정상 매칭으로 취급하지 않는다.
- 모든 제한된 시도가 실패하면 `status=unavailable`, 빈 `candidates`와 오류 안내 문구가 반환된다.
- 반환되는 `course_id`는 자동 생성 결과 식별자일 뿐 AI Server의 영구 저장 ID가 아니다.
- 실제 사용자 선택·즐겨찾기·저장은 기존 정책대로 Backend가 담당한다.

### 코스 상세와 실제 경로

- `GET /running/courses/{course_id}`: 공식 설명, 거리, 출발·도착, 경유지, 난이도 근거를 반환한다. `durunubi-` ID는 지도 표시용 `path`도 반환한다.
- 기존 `official_metadata` ID의 상세 조회는 호환성을 위해 `path=[]`를 반환할 수 있다. 기존 저장 내역을 이 변경으로 삭제하지 않으며, 경로 없는 상세를 신규 추천이나 실행 가능한 지도 경로로 처리하지 않는다.
- `POST /running/routes/preview`: 좌표가 확정된 출발·도착·경유지를 Kakao 도보 경로로 검증하고 실제 Polyline을 반환한다.
- `POST /running/routes/generate-loop`: 출발지로 복귀하는 1~3개의 자동 생성 후보와 실제 거리 오차·Polyline을 반환한다.
- `GET /running/places/search`: 출발지 검색용이며 공식 추천 코스 DB로 사용하지 않는다.
- 즐겨찾기, 선택한 코스, 사용자별 페이스의 영구 저장은 Backend가 담당한다.
- AI Server의 코스 카탈로그·좌표 캐시는 외부 API 호출 최적화용이며 사용자 선택 저장소가 아니다.
- `path`는 지도 위 코스 선 데이터다. 배경 지도 표시에는 Frontend의 Kakao SDK·키·허용 도메인·네트워크 설정이 별도로 필요하며, 이번 추천 필터 변경이 배경 지도 로딩까지 보장하지 않는다.

## 아직 Backend 운영 연동에서 제외할 기능

| Endpoint | 현재 상태 | 연동 보류 이유 |
|---|---|---|
| `POST /ai/body-analysis` | 모델 파일이 없으면 fallback 반환 | 학습 모델과 인증 경계 미확정 |
| `POST /running/session/recommend` | 목표 시간 기반 세션 추천 구현 존재 | Backend는 거리 우선 5개 경로 계약을 사용 |
| Chat 운동 변경 action | `exercise_replace_unavailable` 반환 | 운동 변경 API와 저장 계약 미정 |

`POST /recommend/exercise`의 AI 운동 추천 자체는 존재하지만, 챗봇을 통한 기존 운동 계획 변경과 Backend 저장 흐름은 아직 연결되지 않았다.

## 데이터 소유권과 저장 책임

| 데이터 | 원본 소유자 | AI Server 처리 | 최종 저장 |
|---|---|---|---|
| 사용자 계정과 권한 | Backend | 사용하지 않음 | Backend |
| 건강검진·체성분 원본 | Backend | 요청 범위에서 분석 | Backend |
| 알레르기·기피 음식 | Backend | 필터링과 안전 검사 | Backend |
| 주간 식단 | Backend | 생성·재추천 결과 반환 | Backend |
| Recipe 공식 원문 | 외부 공식 API | 정규화·matching·scaling | 필요 시 Backend cache |
| 대화 이력·pending action | Backend | 현재 요청에서만 판단 | Backend |
| RAG 출처 | AI Server | 검색된 실제 출처만 반환 | Backend 선택 |
| 공식 러닝 코스 원문 | 공공데이터포털·지자체·한국관광공사 | 정규화·거리 필터·Kakao 좌표 보강·두루누비 GPX 검증 | AI Server cache |
| 사용자 러닝 페이스·즐겨찾기·선택 코스 | Backend | 요청 범위에서 시간 계산·추천 | Backend |

## Backend 구현 체크리스트

- [ ] AI Server base URL과 Bearer Key를 환경별로 분리했다.
- [ ] Frontend가 AI Server Key를 알 수 없고 Backend만 AI Server를 호출한다.
- [ ] 사용자별 AI 요청 context와 pending action이 분리된다.
- [ ] 식단 응답의 `weekly_plan.meals.*.items`를 누락하지 않고 저장한다.
- [ ] 알레르기와 기피 음식 필드를 구분해 모든 Diet·Recipe 요청에 전달한다.
- [ ] 식단 재추천 결과는 대상 슬롯 검증 후 transaction으로 반영한다.
- [ ] 운동 추천 목표시간은 200분 이하이며, 모든 세션을 `available_minutes` 이상, `min(available_minutes + 5, 200)` 이하로 검증한다.
- [ ] 운동 세션의 `estimated_duration_minutes`와 저장 시간은 운동별 시간의 실제 합계를 사용한다.
- [ ] Chat의 `message`가 아니라 action과 status로 분기한다.
- [ ] `401`, `422`, `500`, `503` 처리와 timeout을 구현한다.
- [ ] 로그에 API Key와 원본 개인정보를 남기지 않는다.
- [ ] `/analysis`와 `/health-analysis` 중 공식 종합 분석 경로를 합의한다.
- [ ] Backend DTO가 확정되면 AI 요청·응답 매핑 테스트를 추가한다.

## Backend 명세를 받은 뒤 진행할 작업

1. Backend Controller와 DTO를 이 문서의 필드에 대응시킨다.
2. 이름, null 허용, enum, 단위, 날짜 형식 차이를 표로 정리한다.
3. 차이는 AI Server의 Router 또는 별도 경계 변환에서 흡수하고 핵심 Service는 보존한다.
4. 실제 Backend payload fixture로 계약 테스트를 추가한다.
5. Backend와 AI Server 통합 테스트를 실행한다.
6. 마지막으로 Frontend, Backend, AI Server E2E를 실행한다.
