# Auto-Fit AI Server 업데이트 인계서

> 2026-11-04 참고: 이 문서의 `rules_v1` 사용·fallback 설명은 이전 연동 상태다.
> 새 운동 추천 생성은 AI 전용이며, 완료 분석은 `/analyze/exercise-session`을 사용한다.
> 변경 코드는 Backend 및 AI Server 작업 트리에 있고 배포 전이다.

> 이 문서는 Auto-Fit AI Server의 누적 개발·연동 상태를 관리하는 상시 인계서다.
> 기능 업데이트 후 기존 이력을 삭제하지 않고 문서 마지막의 업데이트 이력에 새 항목을
> 추가한다.

## 문서 정보

| 항목 | 값 |
|---|---|
| 문서 버전 | 1.14 |
| 최초 작성일 | 2026-11-02 |
| 최종 갱신일 | 2026-11-30 |
| 대상 | Frontend, Backend, AI Server, 배포·인프라 담당자 |
| AI 저장소 | `Auto-Fit-Transfer/Auto-Fit` |
| AI 브랜치 | `ai` |
| 원격 AI 코드 기준 커밋 | `ffa3a2b` |
| 상세 OpenAPI | [ai-openapi.json](ai-openapi.json) |
| Backend 연동 명세 | [backend_ai_integration_spec.md](backend_ai_integration_spec.md) |

## 1. 문서 업데이트 규칙

기능을 수정하거나 배포할 때 다음 규칙을 적용한다.

1. `최종 갱신일`과 `문서 버전`을 갱신한다.
2. 현재 상태가 바뀌면 기능 현황 표를 수정한다.
3. 문서 마지막 `업데이트 이력`에 날짜별 항목을 추가한다.
4. 이전 이력은 삭제하지 않는다.
5. 잘못된 이전 내용은 삭제하는 대신 새 이력에 정정 사유와 대체 내용을 기록한다.
6. 구현, 검증, Backend 연동, Frontend 연동, 배포 상태를 구분한다.
7. 테스트하지 못한 기능은 `완료`로 표시하지 않는다.
8. API Key, DB 비밀번호, JWT secret, 사용자 개인정보는 기록하지 않는다.
9. API 계약 변경 시 요청·응답 예제와 OpenAPI 스냅샷을 함께 갱신한다.
10. 변경 커밋이 없으면 `미커밋`이라고 명시한다.

사용할 상태값:

- `구현 완료`: 코드 구현과 로컬 검증 완료
- `부분 구현`: 주요 코드는 있으나 범위 또는 provider가 제한됨
- `연동 대기`: AI 구현은 있으나 Frontend 또는 Backend가 아직 호출하지 않음
- `외부 검증 필요`: API Key, 외부 서비스 또는 실제 데이터가 필요함
- `배포 완료`: 배포 환경에서 smoke 또는 E2E 검증 완료
- `보류`: 팀 결정이나 외부 계약이 필요함

## 2. 시스템 역할과 호출 원칙

```text
React Native Frontend
        |
        | 사용자 인증 토큰
        v
Backend API
        |
        | 서버 간 Bearer API Key
        v
FastAPI AI Server
        |
        +-- OpenAI Structured Output
        +-- RAG / 검증 문서
        +-- 공식 Food DB
        +-- 식품안전나라 COOKRCP01
        +-- 공공 러닝 코스 데이터
        +-- Kakao / 경로 provider
        +-- MediaPipe 자세 분석
```

원칙:

- Frontend는 AI Server를 직접 호출하지 않는다.
- 서버 간 API Key는 Backend와 AI Server에만 보관한다.
- AI Server는 사용자 원본 인증 토큰이나 사용자 DB에 직접 접근하지 않는다.
- Backend가 인증, 사용자 데이터 조회, 영구 저장, 상태 전이를 담당한다.
- AI Server는 추천·분석·경로 계산 결과를 구조화된 응답으로 반환한다.
- 외부 provider 실패 결과를 정상 결과로 위장하지 않는다.

## 3. 현재 API 목록

현재 `docs/ai-openapi.json`에서 확인되는 주요 API다.

### 상태 확인

- `GET /`
- `GET /health`
- `GET /health/recipe`
- `GET /health/diet`
- `GET /health/chat`
- `GET /health/analysis`

### 건강·체성분 분석

- `POST /analysis`
- `POST /analysis/debug-inputs`
- `POST /ai/body-analysis`
- `POST /health-analysis`
- `POST /health-analysis/diet-refresh`

### 식단·레시피·운동 추천

- `POST /recommend/diet`
- `POST /recommend/diet/replace-meal`
- `POST /recommend/diet/recipe`
- `POST /recommend/exercise`

### 챗봇

- `POST /chat`
- `POST /chat/intent-test`
- `POST /chat/orchestrate`

### 러닝

- `GET /running/places/search`
- `GET /running/courses/recommend`
- `GET /running/courses/{course_id}`
- `POST /running/routes/preview`
- `POST /running/routes/generate-loop`
- `POST /running/session/recommend`

### 음식 이미지·자세 분석

- `POST /food-analysis/analyze`
- `POST /food-analysis/recalculate`
- `POST /posture-analysis/analyze`

### RAG 점검

- `GET /rag/test-search`
- `POST /rag/debug-analysis-search`

debug API는 운영 노출 여부를 별도로 관리해야 한다.

## 4. 기능별 현재 상태

| 영역 | AI 구현 | Backend 연동 | Frontend 연동 | 현재 상태 |
|---|---|---|---|---|
| 건강·체성분 분석 | 규칙·RAG·LLM 분석 및 fallback 존재 | 계약 존재 | 건강 리포트 화면 흐름 존재 | 구현 완료, E2E 재검증 필요 |
| 건강 점수·추세 | 식단·운동·건강 데이터 점수 서비스와 챗봇 연결 존재 | 계약 문서 존재 | 리포트 화면 존재 | 구현 완료, Backend 데이터 E2E 필요 |
| 주간 식단 추천 | Food DB 기반 후보·다양성·지역·RAG·LLM 설명 | Backend 식단 경로 존재 | 식단 화면 존재 | 구현 완료, 최신 건강목표 연동 필요 |
| 한 끼 재추천 | 공식 후보·안전 필터·OpenAI fallback·성능 최적화 | Backend 경로 존재 | 재추천 화면 존재 | 구현 완료, 최신 목표 계약 재검증 필요 |
| Recipe | 공식 exact → similar → LLM → unavailable | API 계약 존재 | Recipe 표시 계약 존재 | 구현 완료 |
| 운동 추천 | 기존 LLM 추천 + 로컬 CSV 강제 변경 | 현재 앱은 `rules_v1`만 사용 | Backend 공개 API 사용 | AI 구현, 실제 앱 연동 대기 |
| 러닝 코스 | 공공 코스·위치 추천·경로 preview·loop·세션 추천 | 인증·저장 Backend 경로 존재 | 러닝 화면 존재 | 구현 완료, provider live 검증 필요 |
| 챗봇 | 일반 답변·의도 분류·식단 변경·러닝 orchestration | Backend 적용 상태 관리 필요 | 챗 화면 존재 | 구현 완료, 액션 E2E 필요 |
| 운동 자세 분석 | MediaPipe Pose 기반 11종 registry 분석 | Backend 계약 존재 | 촬영·결과 화면 존재 | 스쿼트 검증 완료, 10종 실영상 보정 대기 |
| 음식 이미지 분석 | 분석·재계산 API와 계약 존재 | OCR/이미지 전달 계약 확인 필요 | 촬영·확인 UI 계획 존재 | 부분 구현, provider·E2E 필요 |
| RAG | 건강 문서 검색·출처 제한·분석 연결 | AI 내부 사용 | 직접 노출하지 않음 | 구현 완료 |

## 5. 건강·체성분 분석

주요 구성:

- 입력 정규화와 개인정보 최소화
- Rule Engine 기반 metric 상태 판정
- 검증된 RAG context 결합
- OpenAI Structured Output
- 외부 LLM 실패 시 안전한 fallback
- 제공되지 않은 건강 수치와 질환을 추정하지 않는 정책
- 의료 진단이나 치료 처방을 생성하지 않는 정책

관련 주요 파일:

- `app/routers/analysis_router.py`
- `app/routers/health_analysis_router.py`
- `app/services/analysis_input_service.py`
- `app/services/health_analysis_service.py`
- `app/services/health_analysis_adapter.py`
- `app/services/health_analysis_validation_service.py`
- `app/services/health_analysis_output_validator.py`
- `app/services/rule_engine_service.py`
- `app/services/privacy_service.py`

건강 분석과 운동·식단 추천은 분리되어 있다. 운동 또는 식단 추천을 받기 위해 인바디와
건강검진을 반드시 업로드할 필요는 없다. 건강 상태 분류가 실제로 제공된 경우에만 추가
개인화와 안전 조건에 사용한다.

## 6. 건강 점수와 건강 리포트

현재 정책:

- 식단 점수는 추천 열량·탄수화물·단백질·지방 목표 준수도를 기준으로 계산한다.
- 운동 점수는 설정한 주간 빈도·시간·수행 결과를 기준으로 계산한다.
- 식단·운동 점수는 초기 0점에서 실제 수행에 따라 누적한다.
- 건강 데이터 점수는 최초 인바디와 건강검진을 기준점으로 사용한다.
- 건강 데이터 점수 계산에는 인바디와 건강검진이 모두 필요하다.
- 건강 데이터 점수 초기 기준은 80점이다.
- 점수 설명은 진단이 아니라 건강관리 추세로 표현한다.

관련 주요 파일과 계약:

- `app/services/health_score_service.py`
- `app/services/chat_orchestrator_service.py`
- [health_report_chat_backend_contract.md](health_report_chat_backend_contract.md)
- [health_report_api_contract_examples.json](health_report_api_contract_examples.json)

## 7. 식단 추천

### 7.1 기본 정책

- 공식 Food DB 기반 음식 후보를 사용한다.
- LLM이 메뉴의 열량과 탄수화물·단백질·지방을 임의로 확정하지 않는다.
- 서버가 검증된 Food DB 영양값을 최종 적용한다.
- 알레르기 제외가 개인화보다 우선한다.
- 기피 음식은 선호 기반 제외로 처리한다.
- 건강 상태, 한 끼 목표, 지역 특산물, 메뉴 다양성, family 반복 제한을 반영한다.
- 냉장고 재료 없이도 추천할 수 있다.
- LLM은 검증 메뉴에 대한 설명과 guidance 생성에 사용한다.
- 식단 생성과 Recipe 생성을 분리해 초기 응답 시간과 비용을 줄인다.

### 7.2 추천 메뉴 영양정보

각 메뉴 전체 기준으로 다음 값을 유지한다.

- `calories_kcal`
- `carbohydrate_g`
- `protein_g`
- `fat_g`

재료별 열량과 탄수화물·단백질·지방은 생성하지 않는다.

### 7.3 건강목표 계약

로컬 작업 트리에 다음 입력이 추가됐다.

```json
{
  "health_goal": {
    "goal_type": "muscle_gain",
    "goal_text": null
  }
}
```

허용 `goal_type`:

- `fat_loss`
- `muscle_gain`
- `fitness`
- `maintenance`
- `other`

`health_goal`은 `null`일 수 있다. `goal_text`는 최대 200자이며 사용자 데이터로만
처리한다. 기존 최상위 `goal_type`은 하위 호환을 위해 유지한다.

기존 값 매핑:

| 기존 값 | 신규 값 |
|---|---|
| `weight_loss`, `body_fat_loss` | `fat_loss` |
| `muscle_gain` | `muscle_gain` |
| `endurance`, `general_fitness` | `fitness` |
| `general_health`, `health_maintenance` | `maintenance` |
| `rehabilitation` | `other` |

건강목표만으로 질환, 개인 필요 열량, 치료 효과를 추정하지 않는다.

관련 주요 파일:

- `app/routers/recommendation_router.py`
- `app/schemas/recommendation.py`
- `app/services/diet_recommendation_service.py`
- `app/services/food_catalog_service.py`
- `app/services/diet_context_service.py`
- `app/services/diet_personalization_service.py`
- `app/services/local_specialty_service.py`
- `app/services/diet_refresh_service.py`

## 8. Recipe Pipeline

처리 순서:

```text
official_exact
  → official_similar
  → llm_generated
  → unavailable
```

역할 분리:

- `RecipeService`: 식품안전나라 COOKRCP01 공식 API 전용
- `MealRecipeService`: 검색어 확장, 유사도, 안전검사, LLM fallback, cache, 최종 응답
- `DietRecommendationService`: Recipe를 직접 생성하지 않음

검증 사례:

- 입력: `톳나물_두부`
- 공식 메뉴: `톳나물 두부무침`
- 결과: `official_similar`
- 기존 유사도: 약 `0.9157`

재료 구조:

```json
{
  "name": "두부",
  "amount_g": 56.0
}
```

공식 serving weight와 추천 portion이 다르고 원본 g 단위가 명확하면 비율로 재료량을
조정할 수 있다. 단위가 불명확하면 임의 g 값을 생성하지 않는다.

`app/services/llm_recipe_service.py`는 현재 Git 기준 추적되지 않은 파일이며,
`MealRecipeService` 내부 fallback과 중복될 가능성이 있다. 전체 refactor 전에는 기존
Pipeline에 연결하거나 임의 삭제하지 않는다.

관련 문서:

- [recipe_api_contract_examples.json](recipe_api_contract_examples.json)
- [backend_ai_integration_spec.md](backend_ai_integration_spec.md)

## 9. 운동 추천

### 9.1 AI Server 로컬 구현

현재 로컬 작업 트리에 구매한 GIF 목록 기반 CSV 카탈로그 강제가 구현됐다.

- 카탈로그: `data/exercise_assets/exercise_asset_catalog.csv`
- 전체 행: 7,599개
- 추천 가능한 primary·auto-mapped 자산: 6,369개
- 고유 운동 key: 5,323개
- LLM 후보 제한: 요청당 최대 48개

정책:

- `mapping_status=auto_mapped`
- `is_primary_asset=true`
- OpenAI는 전달받은 후보의 `exercise_key`만 선택
- 후보 밖 key는 실패 처리
- 응답에서 GIF 로컬 경로와 바이너리를 제외
- `catalog_version`은 LF 정규화 CSV SHA-256
- Backend가 같은 CSV로 key를 검증하고 GIF URL을 제공

AI 운동 item 응답 예시:

```json
{
  "exercise_key": "ex_846f603683467e",
  "name": "45도 바이시클 트위스트 크런치",
  "catalog_name_en": "45 Degree Bycicle Twisting Crunch",
  "exercise_modes": ["gym"],
  "duration_minutes": 5,
  "intensity": "보통",
  "instructions": [
    "복부에 힘을 유지하고 천천히 수행하세요."
  ]
}
```

### 9.2 최신 앱과 Backend 실제 상태

2026-11-02 확인 기준:

- Frontend 최신 기준: `origin/front_new` / `e2133be`
- Backend 최신 기준: `origin/backend` / `20661bf`
- Frontend는 운동 조건을 Backend에 저장한 뒤 빈 객체로 생성 API를 호출한다.
- Backend는 AI `/recommend/exercise`를 호출하지 않는다.
- Backend 응답 generator는 `rules_v1`이다.
- Backend는 제한된 운동 후보를 직전 결과에 따라 회전한다.
- 따라서 앱의 동일 운동 반복은 현재 Backend 규칙 생성 구조에서 발생한다.
- AI Server에 seed를 추가하는 것만으로는 현재 앱 결과가 바뀌지 않는다.

현재 흐름:

```text
Frontend
  → POST /api/exercise/recommendation-contexts
  → POST /api/exercise/recommendations/generate {}
  → Backend rules_v1
  → Supabase
  → Frontend
```

목표 흐름:

```text
Frontend
  → Backend 인증·조건 저장
  → AI POST /recommend/exercise
  → CSV key 검증
  → Backend DB 저장·GIF URL 조립
  → Frontend
```

### 9.3 계약 불일치

- 최신 Frontend는 시간, 장소, 기구, 컨디션, 불편 부위를 통합 형태로 수집한다.
- AI 스키마는 헬스의 training style·focus area와 홈트의 workout style을 요구한다.
- Frontend는 현재 focus area와 workout style을 제공하지 않는다.
- Frontend의 `bodyweight`는 Backend 요청에서 `mat`으로 변환된다.
- AI 카탈로그 장비 값은 `none`, `band`, `dumbbell`, `other` 중심이다.
- `bodyweight`, `mat`, `none`의 공통 enum을 확정해야 한다.
- Backend DB는 현재 `exercise_key`와 `catalog_version` 저장 계약이 없다.

### 9.4 반복 방지 예정 계약

권장 추가 필드:

```json
{
  "recommendation_seed": 1723456789,
  "excluded_exercise_keys": [
    "ex_11111111111111",
    "ex_22222222222222"
  ]
}
```

이 필드는 아직 공개 스키마에 구현되지 않았다.

구현 원칙:

- Backend가 요청마다 seed를 생성한다.
- Backend가 최근 추천·완료 운동 key를 제외 목록으로 전달한다.
- 동일 seed와 동일 요청은 재현 가능해야 한다.
- 다른 seed는 안전 조건 안에서 다른 후보군을 만들어야 한다.
- 한 추천 안에서 같은 key를 중복 사용하지 않는다.
- 안전·장비·불편 부위 조건이 다양성보다 우선한다.

자세한 당일 계약은 [ai_api_update_handoff_2026-11-02.md](ai_api_update_handoff_2026-11-02.md)를
참고한다.

## 10. 러닝

구현 범위:

- 장소 검색
- 공식·공공 코스 추천
- 코스 상세 조회
- GPS 또는 지정 출발지 기반 경로 preview
- 순환 코스 후보 생성
- 목표 거리와 실제 경로 거리 비교
- seed 기반 후보 변화
- 러닝 컨디션·강도·페이스 기반 세션 추천
- Kakao 좌표 순서 변환과 경로 검증
- 공공 코스 provider fallback

주요 정책:

- 좌표 내부 표현은 WGS84 `latitude`, `longitude`
- GeoJSON은 `[longitude, latitude]`
- 경로 provider x는 경도, y는 위도
- 순환 코스 목표 거리 오차 초기 기준은 ±10%
- 허용 오차를 만족하지 못하면 실제 거리와 오차를 명시
- 실제 provider가 반환한 도로 형상을 사용
- 외부 API 약관과 저장·지도 표시 조건을 별도 확인

관련 문서:

- [running_ai_backend_handoff.md](running_ai_backend_handoff.md)
- [running_backend_e2e_contract.md](running_backend_e2e_contract.md)
- [running_api_contract_examples.json](running_api_contract_examples.json)

외부 API Key와 한국 지역 경로 품질이 필요한 테스트는 live test로 분리한다.

## 11. 챗봇

구현 범위:

- 일반 건강관리 질문 답변
- intent 분류
- 식단 변경 의도 추출
- 식단 변경 확인·적용 상태 계약
- 러닝 코스 검색·추천 조건 추출
- GPS context 기반 러닝 추천
- 건강 점수·리포트 설명
- Backend 저장 정보 조회 context 활용
- 동시 요청과 보안 경계 테스트

중요:

- 챗봇이 Backend 데이터에 직접 쓰지 않는다.
- 변경 의도를 구조화하여 Backend가 확인·저장·적용한다.
- 실제 사용자 상태 변경은 Backend가 담당한다.
- 건강 관련 답변은 RAG 출처와 실제 metric 상태만 사용한다.
- 사용자 캐릭터별 말투·성격은 Frontend·Backend 계약 확정 후 추가한다.

관련 문서:

- [chat_api_contract.md](chat_api_contract.md)
- [chat_api_contract_examples.json](chat_api_contract_examples.json)
- [health_report_chat_backend_contract.md](health_report_chat_backend_contract.md)

## 12. 운동 자세 분석

현재 지원 범위:

- `POST /posture-analysis/analyze`
- MediaPipe Pose Landmarker Full
- 운동: 11종 registry. 운영 검증 완료 범위는 측면 `squat`
- 카메라: 운동별 고정 `side` 또는 `front`
- MP4, MOV, WEBM, AVI
- 기본 제한: 50MB, 최소 1초, 최대 30초
- 완료 회차와 주요 자세 문제 분석
- Backend 작업 UUID 계약
- 원본 및 임시 영상 비영구 저장

현재 제한:

- 운영 검증 완료 범위는 스쿼트 측면이다. 추가 10종은 registry와 규칙 분석이 구현됐지만 실영상 보정 전이므로 기본 설정에서 차단한다.
- 플랭크는 experimental 유지형 규칙으로 등록했다. 월싯과 데드리프트·올림픽 리프트·케틀벨 스윙·착지처럼 단일 2D 영상 오판 위험이 큰 운동은 현재 범위에서 제외한다.
- 실시간 스트리밍 분석이 아니라 업로드 영상 동기 분석이다.
- 모델 파일과 MediaPipe runtime이 없는 배포에서는 `503`이 발생한다.
- 품질 부족 또는 완료 회차 미검출은 구조화된 `422` 오류 코드로 처리한다.

관련 문서:

- [posture_analysis_backend_contract.md](posture_analysis_backend_contract.md)
- [posture_analysis_contract_examples.json](posture_analysis_contract_examples.json)

## 13. 음식 이미지 분석

현재 API:

- `POST /food-analysis/analyze`
- `POST /food-analysis/recalculate`

목표 흐름:

```text
스마트폰 촬영 이미지
  → Backend 파일 전달
  → AI 음식 후보·양 추정
  → 사용자 확인 또는 수정
  → Backend 최종 저장
```

원칙:

- AI 인식 결과를 사용자 확인 없이 최종 기록으로 확정하지 않는다.
- 사용자가 저장 또는 수정 후 저장을 선택한다.
- OCR은 Backend 담당으로 분리한다.
- 특정 외부 음식 인식 provider의 정확도 비교는 추후 전체 평가 단계에서 진행한다.
- 실제 Backend multipart 계약과 이미지 크기·형식 제한은 E2E 전에 최종 확정한다.

관련 문서:

- [food_image_backend_contract.md](food_image_backend_contract.md)

## 14. RAG와 OpenAI 정책

RAG 정책:

- 검증된 건강 문서 context를 우선한다.
- RAG에 없는 기관이나 출처를 만들어내지 않는다.
- 실제 입력된 metric 상태를 사용한다.
- 제공되지 않은 수치를 추측하지 않는다.
- 의료 진단과 치료 처방을 생성하지 않는다.

OpenAI 정책:

- `AsyncOpenAI`를 사용한다.
- Structured Output은 기존 `client.responses.parse(...)` 패턴을 유지한다.
- 비용과 latency를 고려해 중복 호출을 만들지 않는다.
- fallback 가능한 경로는 provider 장애와 timeout을 분리해 기록한다.
- 원본 사용자 개인정보 대신 필요한 최소 상태 분류만 전달한다.

## 15. 데이터와 외부 provider

| 데이터·provider | 용도 | 상태 |
|---|---|---|
| 공식 Food DB | 식단 후보와 메뉴 전체 영양값 | 사용 중 |
| 식품안전나라 COOKRCP01 | 공식 레시피 exact·similar | 실제 호출 검증 경험 있음 |
| OpenAI API | 설명, guidance, Recipe fallback, 추천 | 설정 필요 |
| RAG 문서 | 건강 설명 근거 | 사용 중 |
| 전국길관광정보·공공 코스 | 러닝 공식 코스 | 연동 코드 존재 |
| Kakao 지도·경로 | 장소·경로 preview | API Key와 live 검증 필요 |
| 운동 GIF CSV | 운동 key와 Backend 자산 매핑 | 로컬 미커밋, 연동 대기 |
| MediaPipe 모델 | 자세 분석 10종의 33개 관절점 추출 | 모델 파일 배포 필요, 스쿼트 외 9종 실영상 보정 필요 |

외부 서비스의 무료 할당량, 유료 조건, 상업 이용, 저장 가능 범위와 라이선스는 배포 전
공식 문서 기준으로 다시 확인한다.

## 16. 보안과 환경변수

비밀값을 문서나 Git에 기록하지 않는다.

주요 환경변수 이름:

```text
OPENAI_API_KEY
AI_SERVER_API_KEY
식품안전나라 API Key 환경변수
Kakao 관련 API Key 환경변수
공공데이터 API Key 환경변수
MediaPipe 모델 경로 환경변수
```

Backend 측 연동에 필요한 이름:

```text
AI_SERVER_ENABLED
AI_SERVER_BASE_URL
AI_SERVER_API_KEY
EXERCISE_GIF_ROOT
```

`EXERCISE_GIF_ROOT`는 제안된 Backend 환경변수이며 현재 최신 Backend 운동 생성 경로에
구현된 상태는 아니다.

## 17. 테스트와 검증 상태

Repository에는 다음 영역의 테스트가 존재한다.

- Diet candidate/cache/LLM fallback/RAG/refresh
- weekly schedule/diversity/quality/local specialty
- Recipe query/structure/cache/resilience/router/contract
- Chat intent/orchestration/concurrency/security
- Health analysis/score/report/resilience
- Running course/loop/session/OpenAPI/E2E/live
- Exercise Frontend preferences와 CSV enforcement
- Posture analysis contract/service
- Food image analysis
- Backend AI contract snapshot
- 배포 서버 smoke

2026-11-02 로컬 변경 관련 실행 결과:

- 관련 Pytest 27개 통과
- 기존 동기식 식단·운동 회귀 스크립트 4개 통과
- Python 문법 검사 통과
- OpenAPI 스냅샷 계약 통과
- `git diff --check` 통과

제약:

- 현재 Windows 환경에는 `pytest-asyncio`가 설치되어 있지 않다.
- 일부 `asyncio.run()` 기반 테스트에서 환경 이벤트 루프 정지 현상이 발생했다.
- 해당 비동기 테스트는 CI 또는 정상 비동기 테스트 환경에서 재실행해야 한다.
- 외부 API live 테스트는 API Key, quota, 네트워크 상태에 따라 별도로 실행한다.

## 18. 현재 작업 트리 주의사항

2026-11-02 현재 AI 브랜치에는 커밋되지 않은 변경이 있다.

이번 변경 범위:

- `app/schemas/recommendation.py`
- `app/services/diet_recommendation_service.py`
- `app/services/exercise_recommendation_service.py`
- `app/services/exercise_catalog_service.py` 신규
- `data/exercise_assets/exercise_asset_catalog.csv` 신규
- `docs/ai-openapi.json`
- `docs/backend_ai_integration_spec.md`
- `test_diet_health_goal_contract.py` 신규
- `test_exercise_catalog_enforcement.py` 신규
- `test_exercise_frontend_preferences.py`

별도 확인 없이 이번 변경으로 간주하거나 삭제하면 안 되는 기존 미추적 항목:

- `.tmp_docs/`
- `artifacts/`
- `app/services/diet_service.py`
- `app/services/llm_recipe_service.py`

커밋 전 실제 import와 사용처, 파일 소유 범위를 다시 확인한다.

## 19. 현재 우선순위

1. 최신 Frontend 기준 운동 통합 요청 DTO 확정
2. `bodyweight`, `mat`, `none`과 컨디션·장소 enum 확정
3. AI 운동 요청 스키마 하위 호환 확장
4. Backend의 실제 AI 운동 adapter 구현
5. DB에 `exercise_key`, `catalog_version` 저장 계약 추가
6. Backend CSV 검증과 GIF URL 제공 구현
7. 운동 추천 seed·최근 key 제외·중복 방지 구현
8. 기존 Backend `rules_v1` fallback 유지
9. OpenAPI·계약 예제·테스트 갱신
10. Frontend → Backend → AI Server E2E
11. 비동기 전체 테스트와 외부 provider live test
12. 검증 완료 후 AI 브랜치 커밋·배포

## 20. 담당자별 확인 목록

### Frontend

- Backend 공개 API만 호출하는가
- 운동 시간·장소·기구·컨디션·불편 부위가 누락 없이 전송되는가
- `demo_video_url` 또는 합의된 GIF URL을 표시하는가
- 로컬 파일 경로나 서버 간 API Key를 사용하지 않는가
- 건강자료가 없는 사용자를 운동·식단 추천에서 불필요하게 차단하지 않는가

### Backend

- 사용자 인증과 저장을 담당하는가
- AI 요청에 필요한 최소 상태만 전달하는가
- AI 응답 스키마와 catalog version을 검증하는가
- `exercise_key`를 DB와 GIF 자산에 안정적으로 연결하는가
- AI 장애 fallback과 `generator`를 구분하는가
- Frontend에 서버 내부 경로를 노출하지 않는가

### AI Server

- OpenAPI 스냅샷이 runtime과 일치하는가
- 공식 DB와 카탈로그 밖 데이터를 정상 결과로 만들지 않는가
- 알레르기·안전 정책을 우회하지 않는가
- 제공되지 않은 건강 상태를 추측하지 않는가
- 실제 연동되지 않은 기능을 배포 완료로 표시하지 않는가

### 배포·인프라

- HTTPS 기본 URL과 서버 간 Bearer Key가 설정됐는가
- secret이 로그와 Frontend에 노출되지 않는가
- CSV와 모델 파일이 배포 이미지에 포함됐는가
- 외장하드 mount와 GIF root 권한이 올바른가
- health probe와 smoke test가 통과하는가
- 배포 커밋을 문서 업데이트 이력에 기록했는가

## 21. 통합 완료 기준

- import와 syntax 오류가 없다.
- runtime OpenAPI와 저장된 명세가 일치한다.
- 기존 Diet·Recipe·RAG 핵심 회귀 테스트가 통과한다.
- 공식 Recipe exact·similar와 LLM fallback이 유지된다.
- 알레르기 safety가 유지된다.
- 운동 추천은 CSV에 존재하는 key만 반환한다.
- Backend가 운동 key와 GIF를 정확히 연결한다.
- 동일 조건 재추천에서 최근 운동 제외가 동작한다.
- 건강자료가 없어도 일반 추천이 가능하다.
- AI 장애 fallback 결과가 정상 AI 결과와 구분된다.
- Frontend → Backend → AI Server E2E가 통과한다.
- 배포 환경 smoke test가 통과한다.

---

# 업데이트 이력

새 업데이트는 이 섹션의 마지막에 다음 형식으로 추가한다.

```markdown
## YYYY-MM-DD · 업데이트 제목

- 상태: 구현 완료 / 부분 구현 / 연동 대기 / 외부 검증 필요 / 배포 완료
- 관련 커밋: `<commit hash 또는 미커밋>`
- 변경 목적:
- 변경 API:
- 변경 파일:
- 기존 동작 영향:
- Frontend 작업:
- Backend 작업:
- AI·배포 작업:
- 실행 테스트:
- 테스트 결과:
- 남은 작업:
- 알려진 제한:
```

## 2026-11-02 · AI Server 누적 현황 문서화

- 상태: 구현 현황 정리
- 관련 커밋: 원격 기준 `951ac47`, 로컬 변경 미커밋
- 변경 목적: 지금까지 구현한 AI Server 기능과 연동 상태를 단일 문서로 관리
- 변경 API: 없음
- 변경 파일: `docs/ai_server_update_handoff.md`
- 기존 동작 영향: 없음
- Frontend 작업: 없음
- Backend 작업: 없음
- AI·배포 작업: 이후 업데이트마다 본 문서 갱신
- 실행 테스트: Markdown 형식 및 diff 검사
- 테스트 결과: 작성 완료
- 남은 작업: 기능 변경 시 날짜별 이력 누적
- 알려진 제한: 배포 상태는 실제 배포 커밋과 smoke 결과를 별도로 기록해야 함

## 2026-11-02 · 식단 건강목표 계약 확장

- 상태: 로컬 구현 완료, Backend 연동 대기
- 관련 커밋: 미커밋
- 변경 목적: Backend 활성 건강목표를 주간 식단과 한 끼 재추천에 반영
- 변경 API: `POST /recommend/diet`, `POST /recommend/diet/replace-meal`
- 변경 파일: `app/schemas/recommendation.py`, `app/services/diet_recommendation_service.py`, `docs/ai-openapi.json`
- 기존 동작 영향: 기존 최상위 `goal_type` 호환 유지
- Frontend 작업: 건강목표 입력·저장 방식은 Backend 계약을 따름
- Backend 작업: nullable `health_goal` 전달 및 기존 목표 매핑 확인
- AI·배포 작업: 배포 후 runtime OpenAPI 확인
- 실행 테스트: 건강목표 enum·null·legacy·악의적 자유입력·후보 점수 테스트
- 테스트 결과: 관련 테스트 통과
- 남은 작업: 실제 Backend 요청 E2E
- 알려진 제한: 건강목표만으로 개인 필요 열량이나 치료 효과를 추정하지 않음

## 2026-11-02 · 운동 GIF CSV 카탈로그 강제

- 상태: 로컬 구현 완료, Backend·Frontend 연동 대기
- 관련 커밋: 미커밋
- 변경 목적: 구매한 GIF 목록에 존재하는 운동만 AI가 추천하도록 제한
- 변경 API: `POST /recommend/exercise`
- 변경 파일: `app/services/exercise_catalog_service.py`, `app/services/exercise_recommendation_service.py`, `app/schemas/recommendation.py`, `data/exercise_assets/exercise_asset_catalog.csv`
- 기존 동작 영향: 운동 item에 `exercise_key`, `catalog_name_en`, `exercise_modes`가 추가되고 응답에 `catalog_version`이 필수
- Frontend 작업: Backend가 제공하는 GIF URL 표시
- Backend 작업: 같은 CSV 검증, key 저장, GIF URL 변환, DB adapter 구현
- AI·배포 작업: CSV 배포 및 OpenAPI 갱신
- 실행 테스트: 후보 필터, 후보 밖 key 거부, 응답 hydration, 플랫폼 독립 해시
- 테스트 결과: 관련 테스트 통과
- 남은 작업: seed·최근 key 제외, Backend 실제 호출, 모바일 E2E
- 알려진 제한: 현재 앱 Backend는 AI 운동 API를 호출하지 않고 `rules_v1` 사용

## 2026-11-02 · 최신 Frontend·Backend 운동 흐름 비교

- 상태: 분석 완료
- 관련 커밋: Frontend `e2133be`, Backend `20661bf`, AI `951ac47`
- 변경 목적: 앱에서 동일 운동이 반복되는 원인 확인
- 변경 API: 없음
- 변경 파일: 코드 변경 없음, `docs/ai_api_update_handoff_2026-11-02.md` 작성
- 기존 동작 영향: 없음
- Frontend 작업: 통합 운동 조건 계약 결정
- Backend 작업: `rules_v1`에서 AI 호출로 연결하고 fallback 유지
- AI·배포 작업: 최신 UI 조건에 맞춰 요청 스키마 확장
- 실행 테스트: 세 브랜치 호출 관계와 후보 필터 데이터 비교
- 테스트 결과: 현재 반복 원인은 Backend 규칙 후보 회전 구조로 확인
- 남은 작업: 공통 DTO·DB·GIF·seed 계약 구현
- 알려진 제한: AI Server만 수정해도 현재 앱 운동 결과는 변경되지 않음

## 2026-11-02 · 러닝 지역 정확도·장소 limit 보정

- 상태: 로컬 구현 완료, AI Server 재배포 대기
- 관련 커밋: 미커밋
- 변경 목적: `광주광역시 동구청` 검색에 대구·울산 동구 코스가 섞이는 오류와 `limit=2`가 무시되는 오류 수정
- 변경 API: `GET /running/places/search`, `GET /running/courses/recommend`
- 변경 파일: `app/routers/running_router.py`, `app/services/kakao_map_service.py`, `app/services/running_route_service.py`, `docs/ai-openapi.json`, 러닝 계약·테스트 파일
- 기존 동작 영향: 거리 필터·페이스·코스 정렬·Bearer 인증 계약은 유지하고 지역 일치와 장소 응답 개수만 엄격히 제한
- Frontend 작업: 기존 `limit` 전달 구조 유지, `official_metadata` 코스에 전체 공식 경로가 없을 수 있음을 UI에서 구분
- Backend 작업: 기존 `limit` 1~20 proxy 계약 유지, AI 재배포 후 `광주광역시 동구청&limit=2` 재시험
- AI·배포 작업: 최신 AI 이미지 재배포, `RUNNING_DURUNUBI_ENABLED` 활성화 여부 결정, runtime OpenAPI 갱신 확인
- 실행 테스트: 지역 계층 일치, GPS 시·도+시·군·구 보존, Kakao 장소 `limit=2`, OpenAPI snapshot, 러닝 계약 예제
- 테스트 결과: 관련 자동 테스트 6개 통과
- 남은 작업: 네이버 AI Server 재배포 후 Backend가 실제 호출하는 E2E, 실제 모바일 지도 표시 확인
- 알려진 제한: `official_gpx=disabled`이면 메타데이터 추천은 가능하지만 전체 공식 `path`는 보장되지 않음

## 2026-11-02 · GPS 기반 러닝 코스 3km 반경 제한

- 상태: 로컬 구현 완료, AI Server 재배포 대기
- 관련 커밋: `f9bdea1` 이후 로컬 변경 미커밋
- 변경 목적: GPS 기반 추천에서 사용자와 지나치게 먼 코스가 노출되지 않도록 코스 출발지 접근 거리를 제한
- 변경 API: `GET /running/courses/recommend`, 간접적으로 `POST /running/session/recommend`
- 변경 파일: `app/core/config.py`, `app/services/running_route_service.py`, `.env.example`, 러닝 계약·테스트 파일
- 기존 동작 영향: GPS가 있으면 출발지가 직선거리 3km 이내이고 좌표가 확인된 코스만 반환하며, GPS 없는 지역명 검색·코스 길이 ±10% 정책·가까운 순 정렬은 유지
- Frontend 작업: 추천 요청에 사용자 동의를 받은 WGS84 `latitude`, `longitude`를 함께 전달하고 빈 목록의 `generation_required`를 자동 순환 코스 생성 전이로 처리
- Backend 작업: 기존 GPS query proxy 유지, 별도 DTO 변경 없음
- AI·배포 작업: 기본값은 코드에 포함되며 필요하면 `RUNNING_COURSE_GPS_RADIUS_KM=3`을 명시한 뒤 재배포
- 실행 테스트: 3km 내부·경계 포함, 초과·좌표 미확인 제외, GPS 없는 검색 유지, 계약 예제·OpenAPI 검사
- 테스트 결과: 동기 필터 1개와 계약·OpenAPI 2개 통과; 전체 비동기 테스트는 Windows 이벤트 루프 생성 단계의 기존 소켓 대기로 이 환경에서 완료하지 못함
- 남은 작업: 배포 환경에서 GPS 좌표로 3km 내부·외부 실제 코스 E2E 및 모바일 빈 결과 fallback 확인
- 알려진 제한: 공공 메타데이터 지오코딩 후보는 `RUNNING_COURSE_GEOCODE_LIMIT` 범위에서만 좌표를 확인하므로 반경 내 코스를 누락할 가능성은 있으나, 좌표 미확인 코스를 3km 이내라고 추정해 반환하지는 않음

## 2026-11-02 · 28끼 공통 Recipe 상세 표시 계약 확장

- 상태: 로컬 구현 완료, Backend·Frontend 연동 대기
- 관련 커밋: 미커밋
- 변경 목적: 주간 7일×4끼 모든 추천 메뉴에서 동일한 Recipe 상세 화면 데이터를 제공
- 변경 API: `POST /recommend/diet/recipe`
- 변경 파일: `app/schemas/recommendation.py`, `app/routers/recommendation_router.py`, `app/services/meal_recipe_service.py`, Recipe 계약·OpenAPI·테스트 파일
- 기존 동작 영향: 기존 최소 요청과 official exact → similar → LLM → unavailable 순서, 영양값, 알레르기·기피 음식 검사는 유지
- Frontend 작업: 28개 슬롯이 공통 상세 컴포넌트를 사용하고 구조화된 조리 단계와 nullable 시간을 처리
- Backend 작업: 선택한 슬롯의 요일·식사 유형·메뉴 설명·guidance·items·일일 영양 목표·연관 메뉴를 AI Server로 전달하고 응답을 Frontend에 중계
- AI·배포 작업: AI Server 재배포 후 runtime OpenAPI와 저장된 snapshot 일치 확인
- 실행 테스트: 신규 상세 응답, legacy 요청 호환, Recipe Schema, 계약 예시, syntax 검사
- 테스트 결과: 실행 가능한 관련 테스트 통과; 기존 비동기 스크립트 일부는 Windows 이벤트 루프 대기로 별도 배포 환경 재검증 필요
- 남은 작업: Backend Recipe proxy 구현·DTO 확장, Frontend 공통 상세 화면 연결, Frontend → Backend → AI Server E2E
- 알려진 제한: 공식 원본에 조리시간이 없으면 `estimated_duration_minutes`는 `null`; 근거 없는 시간을 생성하지 않음
- 제외 사항: 장보기 목록 추가는 AI 계약에 포함하지 않으며 Backend/Frontend의 사용자 상태 기능으로 유지

## 2026-11-03 · Recipe LLM fallback 워커별 진단 보강

- 상태: 구현·로컬 검증·GitHub 반영 완료, 운영 재배포 및 유료 실호출 검증 대기
- 관련 커밋: `9a1e115`, `af35f84`, `5edea40`
- 변경 목적: OpenAI 응답 미파싱과 안전검사 거부가 로그 없이 `unavailable`이 되던 경로를 구분하고 멀티워커 환경에서 발생 워커를 식별
- 변경 API: `GET /health/recipe` 최상위에 additive 필드 `worker_pid` 추가; `POST /recommend/diet/recipe` 계약 변경 없음
- 변경 파일: `app/services/meal_recipe_service.py`, `app/routers/health_router.py`, `test_meal_recipe_diagnostics.py`, `test_recipe_router_cache.py`, `docs/recipe_llm_fallback_observability_handoff_2026-11-03.md`
- 기존 동작 영향: 공식 exact → similar → LLM → unavailable 우선순위와 Recipe 응답 DTO, 최대 2회 생성, 안전검사는 유지; Recipe LLM reasoning effort만 `minimal`로 명시
- Frontend 작업: 없음
- Backend 작업: 비용 승인된 주간 Recipe 1건의 요청 시각·요청조건과 음식별 `recipe_source`, `restriction_matches` 공유; health DTO를 엄격히 검증하면 `worker_pid`를 선택 필드로 허용
- AI·배포 작업: `5edea40` 이상으로 모든 워커 재배포, 워커별 health 전후 지표와 동일 시각 로그 수집
- 실행 테스트: syntax/import compile, Recipe diagnostics·structure·resilience·router cache·schema·detail display, 공식 exact/similar 회귀
- 테스트 결과: 관련 테스트 통과; `톳나물_두부`의 `official_similar` 약 0.9157 유지
- 남은 작업: 비용 승인 후 실제 OpenAI 주간 Recipe 1건 재현, `incomplete_reason`과 reasoning token 확인, 필요할 때만 토큰 한도 조정
- 알려진 제한: Recipe 지표와 cache는 프로세스 메모리 기반이라 워커마다 분리되고 재시작 시 초기화됨
- 상세 인계: [recipe_llm_fallback_observability_handoff_2026-11-03.md](recipe_llm_fallback_observability_handoff_2026-11-03.md)

## 2026-11-03 · 공식 Recipe 유사 매칭 안전성·호출 보정

- 상태: 구현·결정론적 검증·Git 커밋 완료, GitHub 반영·운영 배포 대기
- 관련 커밋: `1134328`
- 변경 목적: 포함 관계 점수만으로 다른 음식이 `official_similar`로 저장되는 문제와 음식당 과도한 공식 API 호출, URL 경로 인증키의 오류 로그 노출 가능성 보정
- 변경 API: `POST /recommend/diet/recipe` 요청·응답 계약 변경 없음
- 변경 파일: `app/services/meal_recipe_service.py`, `app/services/recipe_service.py`, `test_meal_recipe_structure.py`, `test_meal_recipe_resilience.py`, `docs/backend_official_recipe_matching_followup_2026-11-03.md`
- 기존 동작 영향: `official_exact → official_similar → llm_generated → unavailable` 순서는 유지; 검증되지 않은 접두·접미 포함 후보는 LLM fallback 대상으로 전환
- Frontend 작업: 없음
- Backend 작업: 기존에 저장된 잘못된 `official_similar` 결과를 새 규칙으로 재검증·무효화하고 러닝 `light/moderate/hard`를 `easy/moderate/hard`로 매핑
- AI·배포 작업: 수정본 배포 후 프로세스 cache 초기화, 공식 exact와 `톳나물_두부 → 톳나물 두부무침` 회귀 확인
- 실행 테스트: syntax compile, Recipe structure·resilience·diagnostics·schema·router cache·contract·detail display
- 테스트 결과: 제보된 6개 오매칭과 추가 무효 접미 사례 거부, exact와 기존 톳나물 유사도 0.9157 유지, 관련 로컬 테스트 통과
- 남은 작업: 실제 식품안전나라 API 회귀 호출은 실행 권한 미승인으로 미수행; 배포 환경에서 최소 호출 검증 필요
- 알려진 제한: 현재 검증된 유사 표현은 나물 복합 음식의 `무침` 접미사로 제한하며 새 유사 규칙은 실제 사례와 회귀 테스트를 추가한 뒤 확장
- Backend 상세 인계: [backend_official_recipe_matching_followup_2026-11-03.md](backend_official_recipe_matching_followup_2026-11-03.md)

## 2026-11-03 · LLM 완제품 Recipe 품질·러닝 경로 부재 전이 보정

- 상태: 로컬 구현·결정론적 검증 완료, 배포 대기
- 관련 커밋: 미커밋
- 변경 목적: 그릭요거트 같은 완제품을 원재료부터 제조하고 도구를 0g 재료로 반환하는 문제, 식품안전나라 HTTP 200 내부 호출 제한 코드를 성공으로 집계하는 문제, 공식 러닝 메타데이터만 있을 때 지도 경로 생성 필요성이 숨겨지는 문제 보정
- 변경 API: `GET /health/recipe`에 `llm_quality_rejections`, 공식 API `quota_exhaustions` 지표 추가; 러닝 추천의 기존 `generation_recommended` 의미를 지도 표시 가능한 검증 경로 기준으로 명확화
- 변경 파일: `app/services/meal_recipe_service.py`, `app/services/recipe_service.py`, `app/schemas/recommendation.py`, `app/services/running_route_service.py`, `app/services/chat_orchestrator_service.py`, `docs/ai-openapi.json`, Recipe·러닝·챗봇 테스트 및 기존 계약 문서
- 기존 동작 영향: Recipe `official_exact → official_similar → llm_generated → unavailable`, 최대 2회 생성, 알레르기·기피 음식 안전검사, 러닝 거리·지역·GPS 3km 정책은 유지
- Frontend 작업: 메타데이터 코스를 숨기지 말고 `상세 경로 좌표 미제공`으로 표시; `generation_recommended=true`이면 GPS 기반 자동 순환 코스 생성 CTA 제공
- Backend 작업: `status=matched`여도 `generation_recommended`를 별도로 확인; 생성 결과를 `auto_generated`로 저장하고 원본 공식 코스 경로로 표기하지 않음
- AI·배포 작업: 배포 후 그릭요거트 LLM fallback 1건과 광주 5km 메타데이터-only 응답 확인; `quota_exhaustions` 모니터링; `RUNNING_DURUNUBI_ENABLED` 활성화 및 광주 GPX 커버리지 별도 확인
- 실행 테스트: 0g 재료 거부, 조리 도구·완제품 제조형 응답 재생성, 품질 지표·로그, 공급자 INFO-500 재시도·ERROR-503 circuit, metadata-only 생성 전이, GPX 후보 회귀, 챗봇·계약 예제
- 테스트 결과: syntax compile 통과, Recipe 구조·품질 지표·resilience·router cache·Schema·계약 테스트 통과, 러닝·챗봇·OpenAPI·E2E 관련 15개 pytest 통과
- 남은 작업: 식품안전나라 `ERROR-503` 카운터 초기화 시각·경계 호출 기준 운영기관 확인, Backend/Frontend/AI 모바일 E2E
- 알려진 제한: 전국길 표준데이터에 원본 경로 좌표가 없으면 AI Server가 공식 Polyline을 복원할 수 없으며, 자동 생성 경로는 공식 원본과 별개임

## 2026-11-03 · Chat·Diet OpenAI 토큰 사용량 관측 보강

- 상태: 로컬 구현·결정론적 검증 완료, 배포 대기
- 관련 커밋: 미커밋
- 변경 목적: 일반 `/chat`과 구조화 식단 설명 생성의 실제 input·output·reasoning token 및 incomplete 상태를 원문 로그 없이 확인
- 변경 API: `POST /chat`에 선택적 `usage` 추가; `GET /health/chat`, `GET /health/diet`에 `worker_pid`와 프로세스 누적 지표 제공
- 변경 파일: `app/schemas/chat.py`, `app/services/llm_service.py`, `app/routers/chat_router.py`, `app/routers/health_router.py`, `app/services/diet_recommendation_service.py`, Chat·Diet 관측 테스트와 계약 문서
- 기존 동작 영향: `/chat` 일반 답변 역할과 fallback 문구, Food DB 기반 주간 식단·한 끼 재추천, LLM 설명 전용 정책은 유지
- Frontend 작업: 없음. AI Server API Key와 usage는 Frontend에 직접 전달하지 않음
- Backend 작업: `usage`를 선택 필드로 허용하고 식단 생성은 `/chat`이 아닌 `/recommend/diet*`로 전환
- AI·배포 작업: 모든 워커 재배포 후 `worker_pid`별 `/health/chat`, `/health/diet` 지표 수집
- 실행 테스트: Chat 응답 usage·fallback·incomplete, Diet completed·incomplete·usage missing, Router·OpenAPI·식단 회귀
- 테스트 결과: 관련 pytest 16개, Chat resilience·FastAPI integration, Diet fallback·cache/singleflight·item 보존·한 끼 재추천 스크립트 통과
- 남은 작업: 로컬 서버가 없어 미실행한 live 주간 식단 E2E, Backend 전환 후 기존 88건 재검증과 워커별 운영 사용량 확인
- 알려진 제한: health 지표는 프로세스 메모리 기반이며 재시작 시 초기화됨. usage는 최종 청구서가 아니라 OpenAI 응답 관측값임

## 2026-11-03 · Backend 오늘 운동 설정 계약 수용

- 상태: 로컬 구현·결정론적 검증 완료, Backend 변환 코드 배포 및 E2E 대기
- 관련 커밋: 미커밋
- 변경 목적: Backend가 저장하는 시간·장소·복수 장비·한글 컨디션·불편 부위를 운동 추천 후보와 OpenAI 입력에 누락 없이 반영
- 변경 API: `POST /recommend/exercise` 요청에 `available_equipment`, `condition_level`, `condition_note` 추가; 기존 요청 필드는 호환 유지
- 변경 파일: `app/schemas/recommendation.py`, `app/services/exercise_catalog_service.py`, `app/services/exercise_recommendation_service.py`, `docs/ai-openapi.json`, `docs/backend_ai_integration_spec.md`, 운동 계약 테스트
- 기존 동작 영향: CSV에 있는 `auto_mapped` primary 운동만 추천하고 후보 밖 `exercise_key`를 거부하는 정책과 `catalog_version` 반환 유지
- 컨디션 정규화: `좋음→good`, `보통→normal`, `피곤해요→tired`, `안 좋아요→poor`; 불편 부위 배열이 있으면 `has_discomfort=true` 자동 판정
- 장비 정책: Backend 복수 장비를 OR 조건으로 필터링; `mat`와 명시적 빈 배열은 무장비 후보, `machine`은 머신·케이블·스미스·유산소 머신 상세 장비를 포함
- 장소 정책: `gym`은 헬스장 자산, `home`·`outdoor`·`other`는 현재 catalog 한계상 고정식 헬스장 장비를 가정하지 않는 `home_training` 자산 사용
- Frontend 작업: 없음. 기존 오늘 운동 설정값을 Backend에 저장하는 흐름 유지
- Backend 작업: AI 요청 변환에서 `available_equipment`를 누락하지 않고 저장된 최신 context를 기준으로 `/recommend/exercise` 호출; `exercise_key`와 `catalog_version` 검증·저장
- 실행 테스트: Python syntax compile, Backend 요청 Schema 정규화, legacy 화면 설정 호환, 복수 장비·mat·야외·빈 장비 catalog 필터, 후보 밖 key 거부, OpenAPI snapshot 계약
- 테스트 결과: 운동·Backend AI 계약 pytest `12 passed`, 기존 운동 화면 설정 스크립트 통과
- 남은 작업: 원격 Backend에 `exercise_ai.py` 반영 후 실제 요청·응답 DTO 대조, Frontend → Backend → AI Server E2E, Backend GIF URL 매핑
- Backend 상세 인계: [backend_exercise_ai_request_contract_2026-11-03.md](backend_exercise_ai_request_contract_2026-11-03.md)

## 2026-11-04 · 운동 추천 강도 응답 계약 강화

- 상태: 로컬 구현·결정론적 검증 완료, AI Server 재배포 및 Backend 재시험 대기
- 관련 커밋: 미커밋
- 변경 목적: AI Server가 계약 외 운동 강도를 200으로 반환해 Backend에서 `intensity_invalid` 502가 발생하던 문제 방지
- 변경 API: `POST /recommend/exercise` 응답의 상위 `intensity`를 `low|moderate|high` 필수 enum으로 제한; 운동별 `intensity`는 같은 enum 또는 `null`
- 변경 파일: `app/schemas/recommendation.py`, `app/services/exercise_recommendation_service.py`, `docs/ai-openapi.json`, 운동 연동 계약·테스트 파일
- 기존 동작 영향: CSV 후보 강제, `exercise_key`·`catalog_version`, RAG 안전 조건, 장비·장소 필터는 유지
- 출력 보강: 운동별 `duration_minutes`를 필수화하고 세션과 세션별 운동 목록을 최소 1개로 제한
- 재생성 정책: 구조 파싱·응답 Schema·카탈로그 선택 검증 실패 시에만 1회 재생성하며, 재실패 또는 안전 거부는 정상 200으로 반환하지 않고 503 처리
- 컨디션 정책: `condition_level="보통"` 또는 `daily_condition="normal"`은 현재 컨디션이며 추천 결과를 무조건 `moderate`로 고정하지 않음
- Frontend 작업: 없음. 화면용 한글 강도는 Backend 또는 Frontend에서 canonical 코드를 변환
- Backend 작업: AI 요청에 `available_equipment`를 포함하고 `45분/헬스장/머신/보통` 조건으로 재시험; 응답 강도는 canonical 세 값으로 검증
- 실행 테스트: 운동 enum·nullable fallback·필수 시간·빈 계획 거부·1회 재생성·2회 실패·Router 503·카탈로그 강제·OpenAPI snapshot
- 테스트 결과: 관련 pytest `28 passed`, 기존 운동 화면 설정 스크립트 통과, syntax compile 통과
- 남은 작업: AI Server 배포 후 Backend 동일 조건 재시험 및 후속 catalog·장비·세션 시간 검증 오류 확인
- 알려진 제한: 실제 OpenAI 유료 호출은 수행하지 않았으며 fake structured response로 재생성 경계를 검증함

## 2026-11-04 · 운동 추천 선택 시간 최소 충족·5분 허용·200분 상한 계약

- 상태: AI Server 로컬 구현·결정론적 검증 완료, Backend 동일 검증 반영·통합 재시험 대기
- 관련 커밋: 미커밋
- 변경 목적: 사용자가 선택한 목표 운동시간보다 짧은 추천을 방지하면서 구성상 필요한 최대 5분의 초과를 허용하되, 추천 총시간은 절대 200분을 넘지 않도록 제한
- 변경 API: `POST /recommend/exercise` 요청·응답 필드 추가 없음. 기존 `available_minutes`, `sessions[].exercises[].duration_minutes`, `sessions[].estimated_duration_minutes`의 검증 의미 강화
- 요청 계약: `available_minutes`는 최대 200분이며 200분을 초과하는 요청은 정상 추천으로 처리하지 않음
- 시간 계약: 모든 세션을 독립적으로 검사하며 `available_minutes <= 운동별 시간 합계 <= min(available_minutes + 5, 200)`을 포함 범위로 적용
- 예상 시간 계약: `estimated_duration_minutes`를 LLM 추정값이 아닌 해당 세션 운동별 `duration_minutes`의 실제 합계로 설정하고, 목표 시간이 없는 레거시 요청도 200분 절대 상한을 적용
- 기존 동작 영향: 운동 CSV 후보 강제, `exercise_key`·`catalog_version`, 강도 enum, 장소·장비·컨디션·불편 부위 정책은 유지
- Frontend 작업: 기존 선택값을 유지하되 직접 입력에서도 200분을 초과하지 않도록 제한. 화면에는 Backend가 저장한 검증된 실제 합계를 표시
- Backend 작업: 요청 목표시간을 200분 이하로 검증하고, 기존 `session_minutes > available_minutes` 검사 대신 하한과 `min(목표+5분, 200분)` 포함 상한을 각 세션에 적용. 예상 시간 불일치도 저장 전 거부하고 검증된 합계를 세션 시간과 추천 총시간에 저장
- 경계 예시: 30분 선택 시 29분 거부·30~35분 허용·36분 거부. 198분 선택 시 198~200분 허용·201분 합계 거부. 200분 선택 시 200분만 허용하며 201분 목표 요청은 422 거부
- 테스트 결과: 관련 pytest `55 passed`, 운동 화면 설정 스크립트 통과, syntax compile 통과. 45분 일반 경계, 195·198·200분 절대 상한 경계, 201분 요청 거부, 목표 없는 레거시 요청의 200분 상한, 다중 세션, 재생성 및 최종 503을 확인
- 남은 작업: AI Server 배포, Backend 범위 검증·fixture 수정, 동일 요청으로 Frontend → Backend → AI Server E2E
- 알려진 제한: Backend가 기존 상한 `available_minutes`를 유지하면 AI Server가 `min(available_minutes + 5, 200)` 범위에서 만든 정상 초과 결과가 502가 되므로 양쪽을 함께 배포해야 함

## 2026-11-04 · 운동 추천 범위 밖 세션 결정론적 시간 보정

- 상태: 로컬 구현·결정론적 검증 완료, 파일럿 재배포 및 Backend 재시험 대기
- 관련 커밋: `bee6a48`
- 파일럿 실패: `45분 / 헬스장 / 머신 / 컨디션 보통` 요청에서 LLM 원본 합계가 40분과 37분으로 생성됐고, 기존 범위 검증이 두 응답을 모두 거부해 OpenAI 2회 호출 후 503 `AI_UNAVAILABLE` 발생
- 변경 목적: `+5분` 허용 계약은 유지하면서 범위 밖 시간만 로컬에서 보정해 불필요한 OpenAI 재호출과 정상 요청의 503을 방지
- 보정 정책: 세션 원본 합계가 `target <= total <= min(target+5, 200)`이면 유지하고, 범위 밖이면 운동 간 시간 비율을 최대한 유지해 정확히 `target`으로 조정
- 후검증: 보정한 운동별 합계를 기존 시간 공식과 200분 절대 상한으로 다시 검증하고 `estimated_duration_minutes`를 실제 합계로 설정
- 재생성 정책: 시간 부족·초과는 결정론적 후처리로 해결하므로 OpenAI를 재호출하지 않음. 구조 파싱·강도 enum·카탈로그 후보 등 다른 계약 위반의 기존 1회 재생성은 유지
- Backend 책임: AI 보정 결과도 신뢰하지 않고 세션별 실제 합계와 예상시간을 재검증하되, Backend에서 시간을 다시 보정하지 않음
- 기존 기능 영향: CSV 후보 강제, `exercise_key`·`catalog_version`, 장소·장비·컨디션·불편 부위, 강도 enum, 목표~`+5분` 범위 및 200분 상한 유지
- 재시험 조건: 원본 40분→최종 45분, 원본 37분→최종 45분, 허용 범위 47분은 유지, 시간 보정 성공 시 OpenAI 호출 1회
- E2E 조건: AI 계획 저장 후 조회·시작·항목 완료·세션 완료까지 확인
- 테스트 결과: 관련 pytest `64 passed`, 운동 화면 설정 스크립트와 syntax compile 통과. 40분·37분의 45분 보정, 허용 범위 47분 유지, 초과 52분 보정, 비율·순서 유지, 198·200분 상한, 보정 후검증, OpenAI 1회 호출을 확인
- 남은 작업: 수정본 배포 후 동일 파일럿 계정과 조건으로 재시험, 운영 로그에서 호출 횟수와 보정 결과 확인

## 2026-11-09 · 운동 중 챗봇 증상 대응·현재 세션 조정 계약

- 상태: AI Server 로컬 구현·결정론적 검증 완료, Backend/Frontend 연동 및 E2E 대기
- 관련 커밋: 미커밋
- 변경 목적: 사용자가 운동 중 챗봇으로 통증·피로·어지럼·호흡 불편을 말하면 일반 답변으로 끝내지 않고 운동 일시정지, 추가 확인, 현재 세션 조정 또는 중단으로 연결
- 변경 API: `POST /chat/orchestrate`의 `ChatIntent`, `ChatAction`, `ChatContext`, `ChatPendingAction`에 additive 운동 세션 계약 추가; legacy `POST /chat` 계약 유지
- 안전 정책: 고위험 증상 판정은 OpenAI를 호출하지 않는 결정론적 규칙 사용; 가슴 통증·압박, 실신/심한 어지럼, 심한 호흡곤란, 비정상 심계항진, 심한 통증은 대체 운동 없이 `exercise_session_stop`
- 경미한 조정: 증상·부위·0~10 정도가 충분할 때 `confirm_exercise_adjustment` 반환; 명시적 확인과 동일 세션 version 검증 후에만 `exercise_session_adjust / ready_for_backend_apply`
- 변경 방지: pending action에 `session_id`, `plan_session_id`, 현재 item, 세션 version, 증상과 조정 전략을 보존; 확인 시 최신 context와 다르면 적용 거부
- 조정 범위: 현재 운동 건너뛰기, 남은 운동 강도·운동량 축소, 현재 세션 중단. 실제 종목 자동 교체는 CSV 안전 메타데이터 부재로 보류
- 변경 파일: `app/schemas/chat.py`, `app/schemas/exercise_session_analysis.py`, `app/services/exercise_context_service.py`, `app/services/chat_intent_service.py`, `app/services/chat_orchestrator_service.py`, `app/routers/chat_router.py`, Chat 계약·예제·테스트, Backend/Frontend 전달 문서
- 기존 동작 영향: 일반 운동 질문, 주간 운동 계획 교체 미지원 응답, 식단 pending action, 건강 RAG, 러닝 추천·생성 흐름 유지
- Backend 작업: 실제 채팅에서 `/chat/orchestrate` adapter 연결, 활성 세션 snapshot 조립, pending action 서버 보관, discomfort RPC를 현재 `plan_session_id` 범위로 제한, 추천 전체 취소 방지
- Frontend 작업: 운동 중 챗봇 진입 시 idempotent 일시정지, 증상 입력·조정 확인 카드, 고위험 재개 차단, 적용 후 최신 세션 재조회
- 테스트 결과: 신규 실제 pytest `21 passed`; 건강점수·러닝·OpenAPI·운동 추천·운동 완료 분석을 포함한 관련 pytest `104 passed`; `test_chat_orchestrator.py`, `test_chat_contract_examples.py`, `test_chat_api_integration.py`, `test_chat_security_boundaries.py` 통과
- 상세 인계: [Backend 전달사항](backend_exercise_chat_adaptation_handoff_2026-11-09.md), [Frontend 전달사항](frontend_exercise_chat_adaptation_handoff_2026-11-09.md)
- 남은 작업: Backend/Frontend 구현, 배포 서버 `/openapi.json` 대조, 모바일 E2E

## 2026-11-09 · 운동 중 직접 신고 중단·안전 안내·사건 기록 계약 보강

- 상태: AI Server 로컬 구현·계약·관련 회귀 테스트 완료, Backend/Frontend 적용과 E2E 대기
- 관련 커밋: 미커밋
- 변경 목적: 직접 신고 화면의 `아파요·어지러워요·숨쉬기 힘들어요`를 안전 우선 중단으로 통일하고, 중단 안내와 고위험 사건 기록이 자유 문장 또는 세션 변경 성공 여부에 종속되지 않게 보강
- 직접 선택 정책: 공백과 문장 끝 기호를 제외한 정확한 선택값에만 적용. `조금 아파요` 같은 자연어는 기존 추가 질문·조정 확인 흐름을 유지
- 응답 계약: stop 응답의 `data`에 기존 `discomfort_event`를 유지하면서 `safety_guidance`와 `event_recording={required:true, mode:"append_only", independent_of_session_apply:true}` 추가
- 안전 UI 정책: `allow_resume=false`, `allow_replacement=false`; 즉시 안전한 자세, 증상 지속 시 의료진 상담, 가슴 통증·실신 징후·말하기 어려운 호흡곤란이면 주변 도움과 119 연락을 조건부 안내
- 이벤트 정책: 활성 세션 context 유무 및 `requires_backend_apply` 값과 관계없이 stop 사건은 append-only 기록 대상. 세션 stop/adjust와 사건 기록을 분리
- Backend 작업: 실제 `/chat/orchestrate` adapter 연결, pending 확인·취소 공개 API와 idempotency 구현, 기존 `/api/exercise/sessions/{session_id}/discomfort`의 기록과 주간 계획 변경 책임 분리, 현재 `session_id + plan_session_id`에만 stop 적용
- Frontend 작업: 직접 선택 매핑 유지, stop에서 재개·대체 버튼 미표시, `data.safety_guidance` 필드 렌더링, pending 확인·취소 시 Backend의 `pending_action_id`와 idempotency key만 사용
- 계약 버전: `docs/chat_api_contract_examples.json` `1.4`
- 변경 파일: `app/services/exercise_context_service.py`, `app/services/chat_orchestrator_service.py`, 운동 중 증상 테스트, Chat 계약 예제, Backend/Frontend/서버 운영 인계 문서
- 기존 동작 영향: 경미한 자연어 증상 확인, 세션 version 검증, 식단 pending action, 건강 RAG, 러닝, 일반 운동 질문은 유지
- 테스트 결과: 운동 증상·Chat 계약 예제·Chat API·보안·러닝·건강점수·resilience 관련 pytest `41 passed`; Python compile, JSON parse, `git diff --check` 통과
- 상세 인계: [Backend 전달사항](backend_exercise_chat_adaptation_handoff_2026-11-09.md), [Frontend 전달사항](frontend_exercise_chat_adaptation_handoff_2026-11-09.md), [서버 운영 전달사항](exercise_safety_server_operator_handoff_2026-11-09.md)
- 남은 작업: Backend/Frontend 구현, AI Server 배포, 직접 선택 5종과 챗봇 자연어 E2E

## 2026-11-09 · 푸드샷 이미지 인식·공식 영양 재계산 안정화

- 상태: AI Server 구현·결정론적 검증 완료, Backend/Frontend 연동 및 실제 사진 1건 검증 대기
- 관련 커밋: 미커밋
- 변경 목적: 스마트폰 음식 사진에서 음식 후보와 예상 g을 인식하고, 공식 Food DB 영양값만 사용해 사용자 확인 후 실제 섭취 기록으로 연결
- 변경 API: `POST /food-analysis/analyze`, `POST /food-analysis/recalculate`; `GET /health/food-image` 추가
- 개인정보 보호: JPEG/PNG/WebP를 실제 decode하고 최대 픽셀을 검증한 뒤 EXIF orientation 적용, EXIF 제거, 최대 변 1,600px JPEG 재인코딩본만 OpenAI에 전달; 원본·base64를 로그나 DB에 저장하지 않음
- 공식 영양 정책: OpenAI는 음식명·예상 중량·신뢰도만 생성하며 칼로리·탄수화물·단백질·지방은 공식 Food DB에서만 계산
- 매칭 안전성: primary exact → 안전한 대체명 exact → 제한적 fuzzy 순서; 포함 관계·모호한 상위 후보는 자동 확정하지 않음
- 사용자 확정: 재계산 요청에 선택적 `matched_food_code`를 추가해 중량만 수정할 때 같은 공식 항목을 exact code로 재사용; 존재하지 않는 code는 이름으로 조용히 대체하지 않음
- 기준량 보정: 공식 `serving_basis`의 g 값을 파싱해 100g 고정 가정 없이 영양값을 비례 계산하며, g 기준을 해석할 수 없는 row는 자동 계산하지 않음
- 장애 분리: 공식 Food DB 장애는 200 partial로 숨기지 않고 503 처리; OpenAI timeout·provider·미파싱, 낮은 신뢰도, 모호한 매칭, 응답 상태를 worker별 메모리 지표로 관측
- 부하 보호: worker당 동시 Vision 분석 기본 2건, 대기 기본 5초; 초과 시 503과 `Retry-After` 반환
- 변경 파일: `app/services/food_image_analysis_service.py`, `app/schemas/food_image.py`, `app/routers/food_image_router.py`, `app/routers/health_router.py`, `app/core/config.py`, `.env.example`, `requirements.txt`, OpenAPI·계약·테스트·인계 문서
- 기존 동작 영향: 사용자 확인 필수, 이미지 비영구 저장, 공식 영양 우선, OpenAI Structured Output 구조 유지; FoodLens와 OCR은 연결하지 않음
- Backend 작업: 인증된 multipart 프록시·JSON 재계산 프록시, `file → image` 변환, rate limit/idempotency, 오류 매핑, `nutrition_complete=false` 저장 차단, 일반 식사 기록 의미 확정
- Frontend 작업: 촬영 후 즉시 수동 fallback으로 가는 임시 동작 제거, 분석 상태 UI, nullable g·confidence·warnings 표시, 수정 후 재계산, 확정 후 식사·사진 저장
- 테스트 결과: 실제 이미지 decode·EXIF 제거·resize, 공식 DB 장애, 안전 매칭, code exact·이름 불일치 차단, 동일명 영양 모호성, non-100g 기준량, 미파싱 지표, 동시 분석 제한, Router·인증·OpenAPI 계약을 포함한 pytest `17 passed`; syntax compile·diff check 통과
- 상세 계약: [푸드샷 AI 계약](food_image_backend_contract.md), [Backend·Frontend 인계](foodshot_backend_frontend_handoff_2026-11-09.md)
- 남은 작업: Backend/Frontend 구현, 비용 승인된 실제 스마트폰 사진 1건, 배포 `/openapi.json` 대조, 촬영→분석→수정→재계산→저장 모바일 E2E

## 2026-11-09 · 운동 자세 분석 판정·저장 계약·모델 무결성 안정화

- 상태: AI Server P0 구현·합성 분석·Linux Docker 실제 스쿼트 영상 E2E 완료, 팀 스마트폰 영상 보정과 Backend/Frontend 연동 대기
- 관련 커밋: 미커밋
- 변경 목적: 카메라로 촬영한 운동 동작을 관절점 기반으로 분석하고, 현재 규칙 범위인지 교정이 필요한지 Backend가 모호하지 않게 저장·표시하도록 계약 보강
- 현재 범위: `exercise_code=squat`, `camera_view=side`, MP4/MOV/WEBM/AVI, 최대 50MB·30초, 분석 목표 15fps
- 분석 구조: MediaPipe Pose Landmarker Full 33개 관절점 → 신뢰도·프레임 범위 검증 → EMA 좌표 보정 → 완료 회차 분리 → 몸통 기울기·무릎 굽힘·발뒤꿈치 들림 규칙 → 회차·종합 점수와 교정 finding
- 판정 계약: `schema_version=1.1`; `assessment.verdict=within_current_rules|needs_correction`. correction finding 유무와 verdict의 일치를 Pydantic에서 강제하며 의료적 정상·안전 판정으로 사용하지 않음
- 저장 호환: 회차·종합·통과 점수는 정수, 각도는 0~180도, 회차 offset은 0~30,000ms. 목표 범위가 없는 각도는 반환하지 않으며 현재 `torso_lean`, `knee_flexion`만 제공
- 모델 무결성: 모델 SHA-256 `4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad`를 다운로드와 추론 전에 fail-closed 검증; 모델 교체 시 `POSTURE_MODEL_SHA256`과 `POSTURE_MODEL_VERSION`을 함께 변경
- 개인정보: 원본 영상·video URL·사용자 ID를 응답이나 AI 저장소에 보존하지 않고 요청 처리용 임시 영상도 성공·실패 후 즉시 삭제
- CSV 정책: 자세 교정 finding과 guidance는 반환하지만 `routine_suggestions`는 빈 배열. 장비·장소 조건과 `exercise_key` 계약 없이 구매 운동 자산 CSV 밖의 운동명을 임의 생성하지 않음
- Backend 작업: 작업 생성·multipart 업로드 proxy·AI 호출·결과 transaction 저장·상태 조회 구현, `schema_version`·`verdict` 저장 컬럼/DTO 추가, finding display order를 저장된 finding ID로 변환, 422/503 오류 매핑
- Frontend 작업: 기존 8~10초 측면 촬영 결과를 Backend에 업로드하고 처리 화면으로 이동, verdict·회차·교정 guidance 표시, 실시간 스트리밍은 MVP 범위에서 제외
- 자동 테스트 결과: 자세 분석 서비스·Router·Schema·모델 checksum 테스트 `22 passed`; OpenAPI snapshot과 Backend AI 계약 포함 `16 passed`; syntax compile·JSON 계약·diff check 통과
- Docker 모델 검증: 이미지 build 중 고정 SHA 모델 다운로드 성공, MediaPipe `1.2.2`·OpenCV `5.0.0` 네이티브 모델 로드 성공, 모델 9,398,198 bytes와 SHA-256 `4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad` 일치
- Docker API 검증: `/health` 200, 인증 누락 401, 사람이 없는 실제 AVI 422, 실행 서버 `/openapi.json`의 Schema `1.1`·verdict enum·정수 점수 확인
- 실제 영상 E2E: TensorFlow 공식 `pose_squats.mp4` SHA-256 `ea9151e447b301985d5d65666551ef863b369a2e0f3a71ddd58abef2e722f96a`로 200, 2회 인식, 종합 96점, `needs_correction`, 회차 정수 점수, `routine_suggestions=[]`, 처리 후 임시 파일 0건 확인
- 런타임 제한: Windows 로컬은 Application Control 정책으로 MediaPipe 네이티브 DLL 로딩이 `WinError 4551`로 차단되지만 동일 코드의 Linux Docker는 정상이다. 실제 사용자 스마트폰 촬영 조건의 임계값은 별도 보정 필요
- 상세 계약: [운동 자세 분석 Backend 계약](posture_analysis_backend_contract.md), [합성 응답 예제](posture_analysis_contract_examples.json), [AI OpenAPI snapshot](ai-openapi.json)
- 남은 작업: 팀 동의 스마트폰 스쿼트 영상 3종 이상(양호·상체 기울기·뒤꿈치 들림) 검증, 임계값 보정, Backend/Frontend E2E, 이후 다음 운동 종류 우선순위 확정

## 2026-11-09 · 운동 자세 분석 10종 registry 확장

- 상태: AI Server 운동별 registry·합성 계약 검증 완료, 스쿼트 외 9종 실제 스마트폰 영상 보정 및 Backend/Frontend 연동 대기
- 관련 커밋: 미커밋
- 추가 API: `GET /posture-analysis/capabilities`; 서버 간 Bearer 인증 필수
- 등록 운동: 스쿼트, 푸시업, 글루트 브리지, 덤벨 바이셉 컬, 벽 지지 카프 레이즈, 런지, 스플릿 스쿼트, 점핑 잭, 덤벨 숄더 프레스, 덤벨 레터럴 레이즈
- 촬영 방향: 앞의 7종은 `side`, 점핑 잭·숄더 프레스·레터럴 레이즈는 `front`
- 자산 안전성: 각 자세 규칙은 `data/exercise_assets/exercise_asset_catalog.csv`의 검수된 exact `exercise_key` allowlist에만 연결. 운동명 포함·유사 매칭과 중량·머신·복합 변형 자동 상속 금지
- 요청 변경: 신규 운동은 multipart `exercise_key` 필수. 스쿼트의 기존 요청만 하위 호환을 위해 key 생략 가능. key·code·view 불일치는 `422`
- 검증 상태: 실제 Linux Docker 스쿼트 영상 회귀가 있는 스쿼트만 `validated`; 나머지 9종은 합성 각도 주기·계약 테스트를 통과했지만 실영상 보정 전이라 `experimental`. 운영 기본 `POSTURE_ALLOW_EXPERIMENTAL=false`에서 POST 차단
- 신규 각도 코드: `elbow_flexion`, `body_alignment`, `hip_extension`, `upper_arm_drift`, `ankle_flexion`, `shoulder_abduction`, `leg_abduction`, `bilateral_asymmetry`
- P1 보완: 점핑 잭은 팔 올림과 다리 벌림을 함께 완료 조건으로 사용, 정면 운동은 평균이 아닌 최악 측 점수와 좌우 비대칭을 함께 검사, 카프 레이즈는 정규화된 뒤꿈치 상승량으로 회차 분리, 런지·스플릿 스쿼트는 `analysis_side` 필수
- 모델 버전: landmark 모델 식별자와 선택된 운동의 개별 `rule_version`을 결합해 응답
- 제외 범위: 플랭크·월싯은 hold duration 계약 전까지 미지원. 데드리프트·올림픽 리프트·케틀벨 스윙·착지·관절이 가려지는 기구 운동은 단일 2D 영상 자동 판정에서 제외
- 기존 기능 영향: 기존 `squat + side` 요청·Schema `1.1`·점수·verdict·모델 checksum·임시 영상 삭제·빈 `routine_suggestions` 유지
- Backend 작업: capabilities proxy/cache, exact key-code-view 검증, 10종 code-view DB migration, 신규 angle code constraint, rule/validation status snapshot 저장, 운영에서는 validated만 활성화
- Frontend 작업: 고정 스쿼트 타입과 문구를 capabilities 기반으로 동적화하고 exact exercise key가 validated일 때만 촬영 CTA 노출; front/side 촬영 가이드 분기
- 자동 테스트 결과: 자세 분석 서비스·Router·Schema·OpenAPI/Backend 계약 전체 Linux Docker pytest `40 passed`; Windows 비동기 Router 1건은 sandbox의 Proactor socketpair 제한으로 Docker에서 검증
- 실제 HTTP smoke: `/health` 200, 인증된 `/posture-analysis/capabilities` 200·10종, 인증 누락 401, 운영 기본값의 experimental 푸시업 분석 422 확인
- registry 실제 영상 회귀: TensorFlow 공식 `pose_squats.mp4`를 POST해 200, 2회 인식, 96점, `needs_correction`, `mediapipe-pose-full-4eaa5eb7+squat-side-rules-v2`를 확인해 기존 스쿼트 동작 보존
- 상세 계약: [운동 자세 분석 Backend 계약](posture_analysis_backend_contract.md), [합성 capability·결과 예제](posture_analysis_contract_examples.json)
- 남은 작업: 9종별 팀 동의 스마트폰 영상(정상·대표 교정·불완전 동작) 수집, threshold 보정, 운동별 Docker 실제 API 회귀 후 한 종씩 `validated` 전환

## 2026-11-09 · 운동 중 증상 대응 운영 확인·운동 결과 분석 모델 호환성 수정

- 운동 중 증상 대응 운영 커밋: `84d1e23`; 2026-11-09 13:17 KST 자동 배포 확인
- 서버 확인: `/health` 200, `/chat/orchestrate` OpenAPI 계약 유지
- 직접 선택 운영 결과: `아파요`, `어지러워요`, `숨쉬기 힘들어요` 모두 HTTP 200, `exercise_session_stop / ready_for_backend_apply`, `requires_backend_apply=true`, `pending_action=null`, `action_taken=stop`
- 사건·안전 계약: `event_recording.required=true`, `mode=append_only`, `allow_resume=false`, `allow_replacement=false`, `emergency_number=119`
- 위험도 결과: `아파요=caution`, `어지러워요=emergency`, `숨쉬기 힘들어요=caution`
- 경미 증상 회귀: `오른쪽 무릎이 살짝 찌릿해`는 `confirm_exercise_adjustment / awaiting_confirmation`, `requires_backend_apply=false`, `pending_action=exercise_session_adjust`
- 비용·로그: 위 운영 시험은 규칙 경로로 처리되어 OpenAI 호출 0건, 오류 로그 0건, 실제 개인정보가 아닌 시험값만 사용
- Frontend 전달 상태: `front-end a60bb44`; 직접 선택 매핑과 중단 안내 문구 반영 사실을 전달받았으며 실제 화면·iPhone 검증은 미완료
- 연동 대기: Backend의 `/chat/orchestrate` 연결과 pending action 확인·취소 API 이후 Frontend action 카드 연결
- 운동 결과 분석 최초 실제 시험: 2026-11-09 15:15 KST 전후 합성 세션 1건에서 `POST /analyze/exercise-session` 503, OpenAI `BadRequestError` 400 확인
- 원인: 운영 설정 `OPENAI_MODEL=gpt-5.6-luna`는 `reasoning.effort=minimal`을 지원하지 않는데 운동 결과 분석이 이를 하드코딩함. [OpenAI 공식 GPT-5.6 Luna 문서](https://developers.openai.com/api/docs/models/gpt-5.6-luna)는 `none`, `low`, `medium`, `high`, `xhigh`, `max`만 지원한다고 명시
- 수정: 운동 결과 분석 reasoning effort를 모델 호환 값인 `low`로 변경하고 테스트 기대값도 동일하게 고정
- 수정 후 실제 시험: 같은 비식별 합성 세션으로 HTTP 200, `ok=true`, `generator=auto-fit-ai`, `summary`, `insights`, `next_session_adjustments`, `safety_notice` 계약 확인; 컨테이너 오류 로그 0건
- 회귀 테스트: 운동 결과 분석 단독 Docker pytest `8 passed`; 자세 분석·OpenAPI/Backend 계약을 포함한 통합 대상 Docker pytest `48 passed`
- 잔여 점검: 동일 전역 모델을 사용하는 Recipe·Chat·운동 추천·건강 분석 일부 경로에도 `minimal` 하드코딩이 남아 있다. 기존 식단·레시피 미커밋 변경과 섞지 않고 별도 호환성 변경·비용 승인 시험으로 처리

## 2026-11-18 · A안 자세 분석 5종·챗봇 말투 계약 보강

- 상태: 로컬 AI Server 구현 및 합성 계약 검증 완료, 실제 스마트폰 영상과 Backend/Frontend 통합 검증 대기
- 자세 분석: 기존 푸시업·런지·힙 브리지 반복형 규칙을 재사용하고, 플랭크를 `movement_type=hold`의 측면 규칙으로 추가
- 플랭크 결과: 반복형 `schema_version=1.1`을 보존하면서 유지형 `schema_version=1.2`, `holds[0].duration_ms`, `assessment.hold_duration_ms`를 추가. 어깨-골반-발목 정렬과 골반 처짐·들림을 판정
- 검증 상태: 스쿼트 외 푸시업·플랭크·런지·힙 브리지는 실제 스마트폰 측면 영상 보정 전이므로 `experimental` 유지. 운영 기본값에서는 분석을 차단하고 팀 검증 환경에서만 `POSTURE_ALLOW_EXPERIMENTAL=true` 사용
- 챗봇 말투: `/chat`과 `/chat/orchestrate` 요청에 선택 `character_id=quni|nabi|coach` 추가. 각각 다정하게·느긋하게·단호하게에 대응하며 기존 한 번의 OpenAI 호출 전체 답변에 적용
- 안전 보존: 말투는 표현만 바꾸고 사실·수치·출처·의료 안전·구조화 action은 변경하지 않음. 급성 증상 중단 등 결정론적 안전 응답은 캐릭터별로 변형하지 않음
- 리포트 준비 질문: `/chat/orchestrate`와 최신 `health_score` snapshot을 사용하면 지원된 점수 질문은 OpenAI 호출 없이 처리. 체중 추세 근거가 없는 질문은 별도 report context 계약 전까지 사용하지 않음
- Backend 작업: 두 자세 응답 버전의 union DTO 및 hold 저장 지원, `character_id` 전달, 리포트 준비 질문에 최신 health score context 전달
- Frontend 작업: capabilities의 `movement_type`·`validation_status` 기준 노출, 플랭크 유지 시간 UI, 답변 앞 별도 캐릭터 인사말 중복 제거, 준비 질문 문구를 지원 intent에 맞춤
- 남은 작업: 푸시업·플랭크·런지·힙 브리지 정상/교정/인식불가 측면 영상 실기기 보정, Backend 저장 E2E, 캐릭터별 실제 답변 품질 확인

## 2026-11-18 · 자세 분석 실패 코드 구조화

- 자세 분석 서비스가 판정한 실패를 `detail + error.code/message/fields` 구조로 고정하고 기존 `detail`은 Backend 하위 호환을 위해 유지
- 사람 미검출, 필수 관절 부족, 영상 길이, 동작 미완료, 플랭크 유지 부족, 요청 운동·자산·촬영 metadata 불일치를 서로 다른 코드로 구분
- 영상 최소 길이를 기본 1초로 검증하며 최소·최대 길이 환경변수의 역전 설정을 차단
- 모델·runtime 장애는 `503/MODEL_UNAVAILABLE`, 분류되지 않은 장애는 `500/INTERNAL_ERROR`로 구분
- 실제 영상의 카메라 방향 자동 판별은 아직 지원하지 않으며 `CAMERA_VIEW_NOT_SUPPORTED`는 요청 metadata와 registry의 불일치만 의미
- Backend 작업: AI HTTP 상태와 구조화 오류를 Frontend까지 보존하고, `422` 무재시도·`503` 제한 재시도·실패 작업 오류 코드 저장을 적용
- 호환성: 라우터 진입 전 FastAPI 입력 검증 `422`와 인증 `401`은 자세 분석 구조화 오류 형식이 아닐 수 있음
- 남은 작업: 실제 스마트폰 영상 보정과 Backend/Frontend E2E
- 상세 전달 문서: [자세 분석 오류 Backend 인계](posture_analysis_error_backend_handoff_2026-11-18.md)

## 2026-11-18 · 운동 추천 부위·건강점수 집계 계약 보강

- 운동 추천의 `sessions[].exercises[]`에 필수 `body_regions` 배열 추가
- 허용값은 `upper_body`, `core`, `lower_body`, `full_body`; CSV의 `Waist`를 `core`로 결정론적 변환
- `body_regions`는 OpenAI 출력값을 사용하지 않고 선택된 `exercise_key`의 카탈로그 metadata로 최종 조립
- `full_body`는 독립 값으로 유지하며 다른 부위로 중복 확장하지 않음
- 실제 추천 후보는 하나 이상의 부위를 강제하고 미분류 카탈로그 후보는 실패 처리
- 건강점수 공식은 시간 50%·수행일 30%·목적 일치일 20%를 유지하고 `goal_aligned_completed_days <= completed_days`를 Schema에서 검증
- Backend 작업: `body_regions` 수용·검증·저장·Frontend 전달, 원본 운동 기록에서 주간 `completed_minutes/completed_days/goal_aligned_completed_days` 집계
- 배포 순서: Backend DTO가 새 필드를 먼저 수용한 뒤 AI Server 배포 또는 양측 동시 배포
- 상세 전달 문서: [운동 부위·건강점수 Backend 인계](exercise_body_regions_health_score_backend_handoff_2026-11-18.md)

## 2026-11-19 · 내일 네 끼 전체 변경안 API

- 상태: AI Server 로컬 구현·OpenAPI·결정론적 검증 완료, Backend 원자적 저장·Frontend 확인 화면·E2E 대기
- 관련 커밋: 미커밋
- 신규 API: `POST /recommend/diet/replace-day`
- 변경 범위: 많이 먹은 날 다음 날의 `breakfast`, `lunch`, `dinner`, `snack` 네 끼를 모두 새 메뉴로 제안. 기존 한 끼 재추천 API는 그대로 유지
- 보정 정책: `gentle_rebalance_v1`; 오늘 초과 섭취량을 내일에서 그대로 차감하지 않고 기존 한 끼·간식 목표의 약 85~100% 열량 후보를 우선
- 안전 우선순위: 알레르기·기피 음식과 공식 Food DB 검증 → 건강목표·KDRI/명시 목표 → 사용자 메뉴 스타일 → 완만한 열량 우선순위
- 중복 방지: 현재 네 메뉴와 `excluded_menu_names`를 후보 Pool에서 먼저 제거하고 새 네 메뉴 간 재사용도 금지. 고유 후보가 부족하면 일부 결과 없이 503
- AI 역할: OpenAI는 고정 메뉴의 짧은 설명과 guidance만 생성. 메뉴·중량·열량·탄단지는 기존 공식 Food DB 후보값으로 재조립
- 저장 상세: 각 item의 기존 이름·중량·열량·탄단지와 선택적 `food_code`, `data_code`, `source_name` 보존. 레시피는 기존 `/recommend/diet/recipe`에서 필요 시 한 끼씩 조회
- Backend 작업: 신규 AI endpoint/DTO 연결, KDRI·메뉴 스타일 snapshot 전달, 날짜·요일·네 Meal·알레르기 재검증, 사용자 확인 후 version 검증과 하루 네 슬롯 원자적 교체 RPC 추가
- Frontend 작업: 네 끼 변경안과 하루 합계를 미리 표시하고 확인/취소 제공. AI Server 직접 호출 금지
- 테스트 결과: 신규 하루 변경·기존 재추천/스케줄·라우터 오류 매핑 22개, OpenAPI·Schema·KDRI·알레르기·기존 식단 69개, Recipe·LLM resilience 31개로 집중 검증 122개 통과. 식단 변경과 무관한 기존 러닝 수동 이벤트 루프 테스트 1개를 제외한 전체 비-live 회귀 `332 passed, 4 deselected`; syntax compile·diff check 통과
- 실제 외부 호출: 비용과 운영 데이터 보호를 위해 OpenAI·식품안전나라 실호출은 수행하지 않음
- 상세 계약: [내일 네 끼 변경 Backend 계약](diet_replace_day_backend_contract_2026-11-19.md), [Backend-AI 통합 명세](backend_ai_integration_spec.md), [AI OpenAPI snapshot](ai-openapi.json)

## 2026-11-19 · 선택형 내일 맞추기 한 끼 안전 하한 보강

- 상태: AI Server 로컬 구현·OpenAPI·결정론적 검증 완료, Backend 미리보기·원자적 저장과 Frontend 선택 화면 E2E 대기
- 관련 커밋: 미커밋
- 변경 API: 기존 `POST /recommend/diet/replace-meal`에 optional `adjustment_policy`, `requested_calorie_reduction_kcal` 요청 필드와 optional `adjustment` 응답 요약 추가
- 호환성: 일반 한 끼 재추천은 신규 필드를 생략하며 기존 후보 선택과 응답을 유지한다. 기존 `/recommend/diet/replace-day` 네 끼 전체 변경도 유지한다.
- 입력 계약: 선택형 보정에서만 `adjustment_policy="gentle_rebalance_v1"`; `meal_target`은 낮춘 값이 아니라 교체 전 해당 슬롯의 원래 목표이며 간식도 원래 간식 목표를 전달
- 안전 하한: 요청 감소량은 원래 목표의 최대 15%까지만 반영하고, 공식 Food DB 후보는 원래 목표의 85~100%로 엄격히 제한. 작은 감소 요청에서는 요청량보다 더 줄이지 않도록 하한을 높임
- 실패 정책: strict 범위 내 알레르기·기피 음식·메뉴 스타일 검증 후보가 없으면 범위 밖 fallback 없이 503
- 응답 계약: 기준 목표, 요청·최대 허용·목표·실제 감소량, 미반영량, 선택 열량 비율과 정책 제한 여부를 `adjustment`에 결정론적으로 반환
- 소수점 안전성: strict 경계와 응답 비율은 반올림 전 원값으로 계산해 85%·100% 경계와 작은 양수 감소 요청이 응답 검증에서 뒤집히지 않도록 함
- 로그 보호: 재추천 후보 로그에서 메뉴명과 전체 건강·선호·위치 metadata를 제거하고 후보 수, target source, 스타일, 정책 코드만 기록
- KDRI 회귀: `nutrition_profile.age_years` 18세 거부와 기존 19세 성인 경계를 검증. Backend가 미성년자의 프로필을 생략해 기본 목표로 우회하지 않도록 계약 명시
- Backend 작업: 여러 선택 슬롯을 DB 변경 없는 미리보기로 생성하고 사용자 승인 후 식단 version을 확인해 한 transaction으로 저장; AI 응답의 날짜·슬롯·열량 범위·알레르기를 재검증
- Frontend 작업: 선택 슬롯과 요청 감량량을 Backend에 전달하고, 응답의 실제 감소량·미반영량·정책 제한 안내를 확인 화면에 표시. AI Server 직접 호출 금지
- 테스트 결과: 선택형/일반 재추천·소수점 경계·KDRI·네 끼 변경·OpenAPI·스케줄 집중 회귀 `52 passed`; Recipe·알레르기·Food DB·주간 식단 비-live 회귀 `71 passed`; Python compile 통과
- 실제 외부 호출: OpenAI·식품안전나라 실호출 없이 fake Structured Output과 공식 후보 fixture로 검증

## 2026-11-19 · 자세 분석 남성 루틴 catalog key 보완

- 상태: AI Server capability allowlist와 계약·회귀 테스트 보완, 실제 남성 스마트폰 영상 검증 및 `validated` 전환 대기
- 변경 목적: Frontend가 `validated` capability의 exact `exercise_key`로 자세 촬영 버튼을 표시하므로 남성 루틴에서도 같은 기본 동작을 정확히 연결
- 추가 key: 푸시업 `ex_fcefe9818d1b7b` (`Push Up M`), 플랭크 `ex_20ad307ede1a03` (`Front Elbow Plank`), 런지 `ex_cbe084d8bcb64e` (`Forward Lunge`)
- validated 스쿼트 호환 key: 기존 남성 `ex_3fb808cb84e33d`와 같은 `Bodyweight-Squat-(male)` 동작의 FRONT/SIDE POV 묶음 `ex_25ef8b2dc77bb2`를 exact allowlist에 추가
- catalog 경계: POV 묶음은 `target_area_requires_review` 상태이므로 자세 분석의 기존·저장 루틴 key 호환만 제공하며, 운동 추천 후보·부위·GIF primary 자산으로 자동 승격하지 않음
- 검증 상태: 세 남성 key는 팀 실영상 검증을 위한 allowlist에 추가했지만 해당 profile은 모두 `experimental`을 유지. 운영 기본값에서는 계속 차단되고 Frontend도 노출하지 않음
- 제외: `Plank On Hands`, `Static Lunge`는 다른 변형이라 자동 상속하지 않음. 힙 브리지는 정확한 남성 바닥 양발 자산이 없어 `Heel Glute Bridge`와 bench 변형을 연결하지 않음
- Frontend/Backend 영향: Schema 변경 없음. capabilities 배열에 key가 추가되며, 향후 운동별 실영상 검증 후 상태를 `validated`로 바꾸면 기존 exact-key 매칭 흐름으로 남성 루틴에도 촬영 버튼이 활성화됨
- 개인정보·비용: 실제 사용자 영상, OpenAI 또는 외부 API 호출 없음

## 2026-11-26 · 운동 완료 분석 새 결과 해요체 통일

- 상태: AI Server 수정·모의 회귀 검증 완료. 운영 배포 여부와 실제 새 결과 확인은 별도 수행
- 대상: `POST /analyze/exercise-session`의 `summary`, `insights`, `next_session_adjustments`, `safety_notice`
- 변경 내용: 기존 OpenAI 생성 지침에 네 필드의 모든 문장·목록 항목을 자연스러운 해요체로 쓰도록 명시. 하십시오체·반말·명사형 종결을 피하고, 문체 예시의 내용을 실제 기록으로 오인하지 않도록 제한
- 안전 보존: 기록에 없는 수치·의료 진단 생성 금지, 필요한 운동 중단·상담 안내 유지. 안전 안내가 필요하지 않은 경우 `safety_notice=null` 유지
- 호환성: 요청·응답 Schema, 추론 설정, 토큰 한도, 오류 상태 유지. 별도 문체 변환 호출이나 재시도 추가 없음
- 기존 기록: 이미 저장된 분석 문장은 변환·재생성하지 않음. 배포 이후 새로 생성되는 결과부터 적용
- Backend/Frontend 안내: API 필드 변경 없이 새 결과를 기존 방식으로 저장·표시. 별도 말투 변환이나 기존 데이터 마이그레이션 불필요
- 검증: `test_exercise_session_analysis.py`와 `test_backend_ai_integration_contract.py`의 12개 테스트 통과. 네 필드 전체 응답 보존, 안전 안내 유무, OpenAI 지침 전달, 호출 1회, 오류·개인정보 보호 및 OpenAPI 계약 확인. Python 문법 검사 통과
- 테스트 환경: Windows 샌드박스의 내부 `socketpair` 연결 대기로 최초 실행을 중단한 뒤 승인된 환경에서 재실행. 테스트용 응답만 사용했고 실제 OpenAI 호출은 수행하지 않음
- 남은 작업: 운영 배포 확인 후 새 운동 분석 결과의 실제 문체와 앱 표시 확인. 모의 테스트는 실제 모델의 문체 준수를 보장하는 검증은 아님
- 관련 문서: [Backend-AI 통합 명세](backend_ai_integration_spec.md)의 운동 완료 분석 절, 루트 `AGENTS.md`

## 2026-11-26 · 실제 추천 운동 원본 GIF 대조 및 음성 안내 v3

- 상태: 안내 자료 작성과 원본 대조 완료. Backend/Frontend의 안내 데이터 반영 및 실제 음성 재생 확인 대기
- 대상: `ex_a19814aeecf8c0` / `Walking On Spot Hands Push` / 홈트
- 확인 자산: `Female/Home_Workout/Walking-On-Spot-Hands-Push-(female)_Plyometrics__converted.gif`의 전체 41프레임, 4.1초
- 원본 SHA-256: `1e9a069b5156df8df05e1fdbd1af7f6e4a294064d15bdd79307a2ec943d68804`
- 관찰: 제자리에서 발을 번갈아 낮게 들고 손바닥이 앞을 향한 양팔을 함께 밀었다가 팔꿈치를 굽혀 되돌리는 동작
- 변경: 기존 일반 제자리 걷기 설명에 빠진 양팔 동작을 반영해 방법·주의사항·집중 포인트를 해요체 세 문장으로 정리. 해당 키만 `[원본 GIF 대조 완료]`로 표시
- 산출물: `outputs/exercise_guides_20261126_v3/`의 전체·홈트·헬스 안내 TXT, 기존 안내 제외 목록과 CSV 추가 정리 내역, 단일 키 전달 TXT, 전체 ZIP
- 변경 범위: 전체·홈트 본문의 해당 키 한 개만 수정. 헬스 본문, 다른 운동의 문장과 식별키, 기존 안내 제외 항목 유지. 구매 GIF와 검토용 이미지는 업로드 대상에 포함하지 않음
- 검증: 전체 5,297개·홈트 3,139개·헬스 2,189개 식별키 보존, 검토 필요 표시 전체 3,080→3,079개·홈트 2,201→2,200개, ZIP 내부 TXT 6개 일치 확인
- 기존 기능 영향: 실행 코드·추천 카탈로그·API Schema 변경 없음. 원본 대조는 개인별 안전 인증이나 자세 분석 `validated` 전환을 의미하지 않음
- 담당자 적용: 해당 키의 세 문장과 안내 검토 상태를 기존 앱 규약에 맞춰 갱신하고 실제 추천 운동에서 음성 재생 확인. 후속 검토는 실제 추천된 운동 키 목록부터 진행
- 전달 파일: v3는 로컬 중간 산출물이며, 해당 단일 키의 최종 문구와 검토 근거는 아래 v4 교정본에 함께 보존했다.

## 2026-11-26 · 남은 운동 안내 3,079개 원본 대조 및 v4 교정본

- 상태: 추가 대상 전수 검토·안내 자료 수정·로컬 검증 완료. 음성 안내 보류 6개, Backend 데이터 반영과 앱 재생 검증은 남아 있음
- 범위: 먼저 교정한 1개를 포함한 기존 미검토 3,080개 키, primary GIF 3,579개. 시간순 샘플 대조 후 불명확한 자산은 확대·추가 샘플·전체 프레임으로 보완하고 실제 확인 프레임과 SHA-256을 기록
- 결과: 공통 안내 3,071개, 자산별 안내 3개(각 2종), 음성 보류 6개. 이번 추가 3,079개만 보면 공통 안내 3,070개·자산별 3개·보류 6개
- 자산별 분리: Lying Around The World, Bent Leg Side Kick (kneeling), Seated Neck Stretch는 같은 키의 남녀 GIF가 달라 실제 선택된 asset_id로 문구 선택. 사용자 성별로 대신 선택하지 않음
- 보류: 손목 비틀기/턱 동작/바벨 지지 방법 불명확 3개, 운동명·부위와 실제 영상 불일치 2개, 실제 수영인데 Gym/Home로 분류된 1개. 수행 문구를 임의 생성하지 않고 guide=null 및 blocked_reason 제공
- 파일: `data/exercise_assets/exercise_guide_overrides.json`, `docs/exercise_guides/`의 전체·헬스·홈트 TXT, 기존 CSV 제외 목록과 보완 내역, 추가 보류 목록, 검증 결과
- 보존: 전체 5,297키·홈트 3,139키·헬스 2,189키와 공통 키 유지. 기존 대상 외 2,217개 본문 및 CSV 제외 26개 보존. 원본 영문명과 exercise_key 변경 없음
- 검증: 추가 3,079키 완전 일치·중복 없음·모든 primary asset 근거·프레임 범위·카탈로그 매핑·자산별 안내·전체/헬스/홈트 일치·대상 외 원문 보존 확인. 독립 검증에서 실제 GIF 12개의 SHA-256 재계산 일치
- 회귀: `python -m pytest -q test_exercise_catalog_enforcement.py test_exercise_frontend_preferences.py` — 63 passed. OpenAI·유료 Vision·TTS 실호출 없음
- 기존 기능 영향: runtime 추천 코드·CSV 카탈로그·API 계약·자세 분석 validated 상태 변경 없음. 이번 JSON/TXT는 현재 추천 API가 읽는 입력이 아니며 운영 음성이 자동 변경되는 것은 아님
- Backend 적용: exercise_key와 실제 GIF asset_id로 안내 데이터 갱신, 자산별 문구 선택 및 보류 차단, 내용 변경에 따른 음성 캐시 갱신. 기존 CSV 제외 26개 재활성화 금지
- Frontend 적용: 실제 추천/선택 자산별 안내와 음성 재생 확인. 보류 항목의 내부 검토 문구를 수행 지시로 읽지 않음
- 다음 작업: 보류 6개 원본·매핑 보완, Backend 안내 반영, 실기기 재생. 구매 GIF나 검토용 이미지, 다른 브랜치 파일은 업로드 대상에 포함하지 않음
- 상세 전달: [운동 안내 v4 적용 안내](exercise_guide_full_review_handoff_2026-11-26.md), [검증 결과](exercise_guides/검증결과.json)
- Backend 인계 보강: 적용 전 저장 없는 매칭 점검, 기존 제외 우선 적용, 보류·미매칭 시 LLM/이전 음성 fallback 금지, 자산별 선택 및 캐시 갱신, 재적용·되돌리기 범위, 완료 회신 항목을 명시. 동일 문서에 보류 6키와 검증 사례 표 포함
- 환경 간 대조: 교정 JSON에 runtime과 동일한 LF 정규화 `source_catalog_version`을 추가하고 검토 당시 원본 바이트 SHA-256과 구분. Windows/Linux 줄바꿈만 달라 정상 카탈로그가 불일치로 처리되지 않도록 인계서에 비교 기준 명시

## 2026-11-27 · 홈트 왼쪽 변형 두 운동 안내 보완

- 상태: 안내 자료 수정·집중 검증 완료. 적용 커밋은 Git 이력으로 확인하며 Backend 안내 반영·앱 음성 재생 확인 대기
- 대상: `ex_1926328986b676` Side Lying Hip Adduction (left), `ex_a9017f0adf9d4f` Leg Over Knee Glute Bridge (left)
- 원인: 두 키는 11월 26일의 미검토 표시 3,080키에 포함되지 않은 기존 기본 안내였다. 왼쪽 변형 확인 꼬리문구가 남았고, 브리지 설명에 발목 교차·지지 발이 빠져 있었다.
- 수정: 힙 어덕션은 위쪽 무릎을 굽혀 앞쪽 바닥에 발을 딛고 아래쪽 편 다리를 드는 방법으로 구체화. 브리지는 왼쪽 발목을 오른쪽 무릎 바로 위 허벅지에 얹고 오른발로 지지하는 방법으로 교정. 두 키 모두 방법·주의사항·집중 포인트를 해요체 세 문장으로 통일
- 근거: 남녀 힙 어덕션 2자산과 여성 브리지 1자산, 각 60프레임 중 시간순 12샘플 대조. primary GIF 3개 SHA-256 재확인. 브리지 비primary 중복 파일은 같은 해시이나 신규 primary로 승격하지 않음
- 파일: 기존 교정 JSON에 두 키와 근거를 추가하고 전체·홈트 TXT, 검증 집계, `AGENTS.md`와 인계 문서 갱신
- 누적 집계: 3,082키 = 공통 안내 3,073 + 자산별 3 + 보류 6, primary 근거 3,582개. 전체 수록 5,297키 유지, 기존 기본 안내 잔여 2,215키는 이번 대조 대상이 아님
- 보존 검증: 기존 JSON 3,080개 항목, 두 키 외 전체·홈트 본문, 헬스 TXT, 카탈로그, 기존 제외 26개와 보류 6개 유지. JSON/TXT/자산/집계 일치 확인
- 기존 기능 영향: 추천 실행 코드·API·운동 기록·자세 분석 상태 변경 없음. OpenAI·TTS 호출 없음. 11월 26일의 63개 회귀 테스트 결과는 과거 이력으로 유지하며 이번 데이터 수정의 앱 재생 검증을 대신하지 않음
- Backend 작업: 두 키의 세 문장과 검토 상태 반영, 실제 선택 asset_id 대조, 기존 음성·앱 캐시 갱신 후 재생 확인
- 상세 전달: [홈트 두 운동 안내 보완 인계서](exercise_guide_two_left_variants_handoff_2026-11-27.md)

## 2026-11-30 · 자세 분석 결과 문장 해요체 통일

- 상태: AI Server 로컬 문구 수정·검증 완료. 적용 커밋은 Git 이력으로 확인하며 운영 배포·동일 영상 재확인 대기
- 대상: `POST /posture-analysis/analyze`의 `assessment.summary`, `findings[].explanation`, `findings[].guidance_steps[].instruction`
- 변경: 정상·교정 요약과 설명을 해요체로, 교정 단계 안내를 `~해 주세요` 형태로 통일. 스쿼트·플랭크와 공통 반복 운동 규칙의 모든 등록 종목에 적용
- 예: `스쿼트 2회를 분석했어요. 먼저 확인할 점이 있어요. 상체가 많이 숙여져요.` / `가장 낮은 자세에서 몸통 기울기가 현재 기준인 45도를 넘었어요.` / `가슴을 편 상태에서 시선을 앞쪽 바닥에 둬 주세요.`
- 보존: finding_code·title·필드 이름·Schema/규칙 버전, 점수·각도 기준·횟수·유지 시간·판정·지원 종목 공개 상태 유지. 통증 시 중단·통증 없는 범위 등 안전 조건 유지
- 영향: 기존 결정론적 결과 문구만 변경하며 OpenAI 또는 별도 문체 변환 호출 없음. 오류 메시지·촬영 안내·limitations는 이번 변경 범위에서 제외
- 문서: 계약 예제 JSON과 [자세 분석 Backend 계약](posture_analysis_backend_contract.md), `AGENTS.md` 동기화. Pydantic Schema·OpenAPI 구조는 변경 없음
- Backend/Frontend 작업: 새 결과 문장을 그대로 저장·표시. 이번 말투 변경에 따른 API 수정·앱 배포·기존 저장 문장 일괄 변환 불필요
- 검증: `python -m pytest -q test_posture_analysis_service.py test_posture_analysis_contract.py test_backend_ai_integration_contract.py` — 66 passed. Windows sandbox의 비동기 테스트 정지 후 동일 가상환경에서 제한 밖 재실행해 완료. Python compile·`git diff --check` 통과
- 변경 범위 검증: 서비스 AST 비교에서 비문자열 구조·수치·문자열 안 기준 숫자 변경 없음. 설명 31개와 안내 41개의 말투, 정상·교정 요약 분기 확인. 기존 테스트를 재사용했으며 실제 영상·OpenAI 호출은 수행하지 않음
- 운영 확인: 배포 후 동일 스쿼트 영상으로 새 문장을 확인하고 점수·횟수·finding_code가 기존 결과와 같은지 비교. 운영 재시연은 아직 수행하지 않음

## 2026-11-30 · PATH 없는 러닝 코스 신규 추천 제외

- 상태: AI Server 로컬 수정·회귀 검증 완료, 미커밋. 운영 배포와 실기기 재확인 전
- 요청 범위: 기존 추천 조건을 유지하면서 실제 경로가 없는 코스만 제외
- 변경: `running_route_service.py`의 기존 후보 처리 후 정렬·limit 전에 `verified_polyline`이며 `requires_route_validation=false`인 코스만 남김. GPX 실제 path가 비어 있거나 좌표가 하나뿐이거나 모두 같은 위치이면 후보 조립 전에 제외
- 보존: 지역 매칭, 거리 범위, GPS 반경, 난이도 우선순위, 페이스·예상 시간, 추천 개수, 공급자 조회·재시도 제한, Router/Schema/인증 계약을 유지. 챗봇과 러닝 세션은 같은 기존 서비스를 호출하므로 제외 정책이 함께 적용됨
- 빈 결과: 메타데이터만 존재하거나 GPX 비활성·장애·검증 실패로 후보가 없으면 기존 `HTTP 200`, `status=generation_required`, `courses=[]`, `generation_recommended=true`를 반환. 경로 없는 코스로 채우거나 순환 경로 생성 API를 임의 호출하지 않음
- 응답 구분: 추천 목록은 기존 요약 Schema이므로 `path` 필드 자체는 없음. 선택 코스의 `GET /running/courses/{course_id}`에서 실제 path를 조회. 요약에 path가 없다는 이유로 검증된 GPX 후보를 다시 제거하지 않음
- 이전 저장 내역: 기존 metadata ID 상세 조회의 `path=[]` 호환은 유지. 이번 수정은 신규 추천 필터이며 Backend의 과거 저장 코스·즐겨찾기를 변경하지 않음
- 문서: 러닝 계약·인계서·통합 명세와 `running_api_contract_examples.json` v1.5, `AGENTS.md` 동기화. GPX 정상 추천과 메타데이터 제외 빈 결과 예제 제공. OpenAPI 구조 변경 없음
- 검증: `python -m pytest -q test_running_course_recommendation.py test_running_durunubi.py test_running_api_contract_examples.py test_running_session_recommendation.py test_running_e2e_contract.py test_running_openapi.py test_running_foundation.py test_running_loop_generation.py test_chat_running_orchestration.py test_chat_api_integration.py test_backend_ai_integration_contract.py` — 30 passed. 빈/한 점/동일 위치 경로, GPX 다운로드·공급자 실패, 비활성 공급자, 혼합 후보와 limit, 기존 GPS·거리·도시·난이도·페이스, REST·챗봇·OpenAPI snapshot 회귀 확인
- 실행 환경: Windows sandbox에서 비동기 테스트 정지 후 같은 가상환경으로 제한 밖 재실행해 통과. 라이브 테스트는 기대값만 갱신하고 실행하지 않았으며 실제 Kakao·두루누비·OpenAI 호출 없음
- Backend/Frontend 확인: 새 빈 결과 안내와 GPX 상세 경로 조회·지도 표시를 배포 후 확인. 이전 경로 없는 저장 코스의 처리는 별도 담당 범위. path는 코스 선이므로 배경 지도 SDK·키·네트워크 로딩 성공까지 이 테스트로 보장하지 않음

## 2026-11-30 · 챗봇 일반 질문 허용 및 공백 제외 300자 제한

- 상태: AI Server 로컬 수정·회귀 검증 완료, 미커밋. Backend 차단 조건 수정·운영 배포·실제 앱 검증은 대기
- 호출 흐름: `/chat` → `llm_service` → OpenAI → `BackendChatResponse`; `/chat/orchestrate` → intent/orchestrator → 기존 답변·RAG·action 서비스 → `ChatResponse`
- 답변 범위: 건강 외 일상·학습·기술 등 일반 질문과 연속 질문을 허용. 일반 지식 설명에 건강자료 등록을 요구하지 않으며, 사용자별 기록은 전달된 사실만 사용
- 의도 분류: `살을 어떻게 하면 잘 뺄 수 있을까?`, 체중·몸무게·다이어트 질문을 기존 건강 질문/RAG 경로로 연결. 구매 의미의 `살 때`와 기존 점수·식단 변경·러닝·운동 중 이상 신호 우선순위는 회귀 검증
- 길이 계약: `/chat.answer`, `/chat/orchestrate.message`를 Unicode 공백·줄바꿈·탭 제외 최대 300자로 제한. 숫자·문장부호는 포함하며 토큰 수나 공백 포함 `max_length`로 대체하지 않음
- 길이 적용: 공통 생성 지침과 기존 응답 Schema에서 적용. 생성 결과가 300자를 초과하면 짧은 길이 초과 안내로 교체하며, 뒤쪽 안전 조건이 사라질 수 있는 부분 절단이나 추가 요약 LLM 호출은 사용하지 않음
- 보존: `data`, `sources`, `pending_action`, 안전 안내·상태·사용자 확인 계약은 축약하지 않음. 기존 저장 답변 일괄 변경 없음
- OpenAI 안정성: orchestration 답변은 지원되는 GPT-5/mini/nano 모델에서 minimal reasoning을 사용하고 incomplete 응답의 부분 본문은 반환하지 않음. 기존 fallback에 연결하고 `incomplete_responses` 지표 및 제한된 상태·사유만 기록. 애플리케이션 재생성 호출 추가 없음; SDK의 기존 통신 재시도 설정은 유지
- 개인정보: 두 경로에 `store=False` 적용, 기존 식별정보 마스킹과 개인정보 복원 금지 지침 유지. 오류 로그에는 예외 종류만 기록. 정규식은 모든 이름·자유 형식 주소를 보장하지 않으므로 Backend가 불필요한 식별정보를 제거해야 하며, `store=False`를 공급자의 모든 로그 보관 금지로 해석하지 않음
- Backend 확인: 받아둔 `origin/back-end` 참조에서 주제 외 분류, 대화당 일반 답변 한 번 제한, 건강 질문만 하라는 꼬리 안내를 확인. AI만 배포해도 이 상위 차단은 사라지지 않으므로 Backend 변경이 필요함. 새 fetch·운영 코드 대조는 하지 않음
- 문서: `AGENTS.md`, 채팅 계약/예제 v1.6, 통합 명세, OpenAPI snapshot 동기화. 기존 식단 확인 예제에 누락됐던 optional 식품 식별자·adjustment를 현재 Schema와 맞추고, 러닝 예제를 PATH 없는 코스 제외 정책과 일치시킴
- 검증: 챗봇 분류·두 답변 서비스·건강점수·러닝·persona·운동 중 안전·길이·OpenAPI 회귀 `117 passed`. pytest가 수집하지 않던 기존 실행형 검증 4개(API 통합, 계약 예제, 보안 경계, 동시 요청 격리)는 `main()`을 직접 실행해 모두 통과
- 검증 범위: 299/300/301자 경계, Unicode·공백·줄바꿈·탭, API 직렬화, 긴 답변의 안전 조건 보존 방식, 개인정보 마스킹, incomplete·빈 답변·예외 fallback, 공용 코스 이름 보존을 fake 응답으로 확인. Windows 비동기 테스트는 같은 가상환경에서 제한 밖 실행. 실제 OpenAI·외부 공급자·운영 서버 호출 없음
- 인계 파일: [챗봇 일반 질문 허용 Backend 수정 제안](chat_general_questions_backend_proposal_2026-11-30.md)

## 2026-11-30 · 채팅 HTTP 요청 ID·수신 로그

- 상태: AI Server 로컬 구현·검증 완료. 미커밋·미배포이며 운영 요청 건수는 아직 측정하지 않음
- 목적: 앱 표시 메시지 수, Backend 전송·재시도 수, AI 실제 HTTP 수신 수, LLM 호출 수를 혼동하지 않고 같은 요청 단위로 대조
- 구현: `app/core/chat_request_logging.py`의 순수 ASGI 미들웨어를 `app/main.py`에 등록. 정확히 `POST /chat`, `POST /chat/orchestrate`만 관측하고 본문을 읽거나 버퍼링하지 않음. 다른 API·메서드·끝 슬래시 리디렉션은 전용 집계 대상이 아님
- 입력: 선택적 `X-Request-ID`에는 Backend가 논리적 메시지별로 생성한 하이픈 포함 UUIDv4 하나를 전달. 대문자는 소문자로 정규화하며 누락·형식 오류·중복 헤더는 원값 출력 없이 새 UUIDv4로 대체. 기존 호출을 거절하지 않음
- 수신 식별: 매 HTTP 수신마다 새 `call_id`를 생성하여 관측 응답에 `X-Request-ID`, `X-AutoFit-Call-ID`를 추가. 내부 응답이 같은 헤더를 대소문자 다르게 넣어도 하나의 검증된 값만 반환
- 로그: `uvicorn.error.autofit.chat_requests` INFO의 `chat_http_received`, `chat_http_completed`. 안전한 ID, UTC 수신·완료 시각, 고정 경로·POST, worker PID, 관측 HTTP 상태, outcome, response_complete, duration_ms만 기록. 새 추적 로그에는 질문·답변·건강정보·쿼리·IP·인증값·예외 원문을 넣지 않음
- 집계: 모든 워커의 received 이벤트에서 고유 call_id를 세며 completed 이벤트를 더하지 않음. 같은 request_id의 서로 다른 call_id는 여러 수신 건임. 요청 ID는 관측용이며 중복 실행 방지나 멱등 처리를 제공하지 않음
- 오류 계약: 관측된 200·401·422·Router의 500은 본문과 상태를 그대로 반환하고 ID 헤더를 추가. 응답 시작 전 처리되지 않은 예외는 status_code=null/outcome=exception 후 재전파. 외부 오류 처리기의 최종 500은 ID 헤더가 없을 수 있어 access log와 대조. 응답 시작 뒤 예외는 이미 관측한 상태를 유지
- 호환성: 기존 인증, 요청·응답 JSON Schema, 분류·추천·LLM 실행, 답변 300자, sources·action·안전 데이터 유지. Router에는 헤더 OpenAPI 설명만 추가
- Backend 공유 반영: 앱 JSON `client_message_id`와 `(user_id, client_message_id)` 중복 검사 유지. 기존 처리 상태에 별도 ai_request_id UUIDv4를 연결하고 AI 호출·재시도 헤더로 보존하는 방식 권장. 사용자 ID를 AI 헤더나 새 로그에 포함하지 않음. 캐시 답변으로 처리된 재전송의 AI 수신은 0건일 수 있음
- 운영 책임: 기본 INFO 출력은 stderr이며 stdout/stderr와 모든 워커를 수집. 사용자 정의 로그 레벨, 보관·조회권한·수집 중복 제거·프로세스 재시작을 관리자 측에서 관리. 이 구현은 영속 저장 또는 실제 앱 표시를 보장하지 않음
- 검증: 요청 추적 42개와 기존 채팅·OpenAPI 회귀 117개를 함께 실행해 `159 passed`. 이후 외부 ServerErrorMiddleware의 500 처리 및 기본 Uvicorn stderr 출력을 추가 검증하여 요청 추적 최종 `44 passed`(고유 테스트 총 161개). 기존 실행형 API 통합·계약 예제·보안 경계·동시 요청 격리 4종도 각각 main()을 직접 실행해 통과
- 검증 세부: UUID 검증/누락/주입/중복 헤더, 재시도별 call_id, 동시 격리, 본문 미선독·스트림 보존, 예외·취소 재전파, 인증·입력 실패, OpenAPI 헤더, 기본 로그 중복 없음 확인. 새 테스트의 별도 Python 프로세스 PID는 Windows 가상환경 실행기 PID와 구분하여 실제 인터프리터 값과 대조
- 외부 호출: 실제 OpenAI·유료 API·운영 서버 호출 없음. 테스트는 fake 서비스와 로컬 ASGI 호출 사용
- 문서: 채팅 계약·예제 v1.7, 통합 명세, OpenAPI snapshot, `AGENTS.md` 동기화
- 인계 파일: [챗봇 요청 ID와 수신 로그 Backend 계약](chat_request_id_logging_backend_contract_2026-11-30.md)
