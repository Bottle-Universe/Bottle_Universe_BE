# 사용자 리뷰·향미 집계 명세 v0.2

- 작성일: 2026-11-06 · 갱신: 2026-11-07 · migration `0003_reviews`, `0004_review_analysis_queue`
- 범위: 리뷰 작성·수정·삭제·목록·내 리뷰, 짧은 리뷰(슬라이더) 점수, 항목별 향미 집계, 긴 리뷰 LLM 분석 작업자·재시도 API.
- 이후 추가: 상품 AI 점수(8절), 상품 기반 추천 API(9절). 남은 작업은 [후속 단계](#11-후속-단계). 데이터셋 교체는 [10절](#10-내보낸-데이터셋으로-교체-2026-11-21).
- 이 문서가 과거 문서의 리뷰 별점(0.5~5.0)·만족도 제안을 대체한다. 별점·만족도는 수집하지 않는다.

## 1. 확정 정책

### 리뷰

- 로그인한 사용자만 정상 등록된 상품에 리뷰를 쓴다. 사용자 한 명당 상품 하나에 대표 리뷰 한 개(DB `UNIQUE(user_id, product_id)`).
- 작성 방식은 **짧은 리뷰(`short`)** 또는 **긴 리뷰(`long`)** 중 하나다. 같은 상품에 두 방식으로 각각 등록할 수 없고, 수정할 때 방식을 바꿀 수 있다.
- 본인 리뷰만 수정·삭제한다. 경로가 `/reviews/me`이므로 다른 사람 리뷰 ID를 지정할 방법이 없다.

| | 짧은 리뷰 | 긴 리뷰 |
|---|---|---|
| 입력 | 15개 항목 슬라이더. 항목별 0~10 정수, 최소 1개 | 본문 10~5,000자(앞뒤 공백 제거 후) |
| 미입력 항목 | `null` = 평가하지 않음. `0` = 특성이 없다고 평가함 | 본문에서 근거를 찾지 못한 항목은 `null` |
| 점수 출처 | 사용자가 직접 입력 | 저장 후 작업자가 비동기 LLM 분석([7절](#7-긴-리뷰-llm-분석)) |
| 본문 | 저장하지 않음(`null`) | 분석 실패·향미 미추출이어도 유지 |

- 프론트는 슬라이더 기본 위치를 점수로 자동 제출하지 않는다. 사용자가 움직인 항목만 보낸다.

### 향미 집계

출처는 세 가지이고 모두 가중치 1이다.

1. `short_review`: 짧은 리뷰의 직접 입력 점수
2. `long_review_llm`: 긴 리뷰에서 LLM이 추출한 점수
3. `product_ai`: 상품 설명·테이스팅 노트에서 생성한 AI 점수(후속 단계)

```
항목별 평균 = 해당 항목의 유효 점수 합계 / 해당 항목의 평가 수
```

- 항목마다 평균과 평가 수를 따로 관리한다. `null`은 합계·평가 수에서 빠지고, 유효 평가가 없으면 평균도 `null`이다.
- 평균은 매 조회 때 저장된 평가 행 전체로 다시 계산한다. 기존 평균과 새 점수를 더해 2로 나누는 방식을 쓰지 않는다.
- 예: 단맛이 AI 6, 짧은 리뷰 8, 긴 리뷰 7 → (6+8+7)/3 = **7.0**, 평가 수 3.
- 리뷰 하나는 평가 행을 최대 1개만 가진다(`UNIQUE(review_id)`). 긴 리뷰의 분석 결과는 그 리뷰의 행으로 저장되므로 ‘리뷰 점수’와 ‘AI 점수’로 두 번 반영되지 않는다.
- 수정은 그 리뷰의 평가 행을 교체하고, 삭제는 리뷰와 평가 행을 함께 지운다.
- 같은 상품 AI 평가를 다시 분석하면 같은 `(product_id, source_key)` 행을 교체한다. 평가 수가 늘지 않는다.
- 가중치가 같아도 출처, 근거(`evidence`), 모델(`model_name`), 프롬프트 버전(`prompt_version`), 입력 해시를 행마다 저장한다. LLM 출처는 모델·프롬프트 버전이 없으면 DB가 거절한다. Stub 결과는 실제 AI 평가로 저장하지 않는다.
- 향미 점수가 높다는 것은 그 특성이 **강하다**는 뜻이다. 사용자가 좋아한다는 뜻으로 해석하지 않는다.

### 리뷰 부족·AI 포함 표시

- `user_review_count`: 향미 점수가 반영된 사용자 리뷰 수. 앱 리뷰(짧은·긴 리뷰)와 외부 사이트에서 가져온 사용자 리뷰(`external_review`)를 센다. 상품 AI 평가(평론가 노트 포함)는 세지 않는다. 분석 대기 중인 긴 리뷰도 세지 않는다.
- `review_count`: 앱에서 작성된 리뷰의 전체 수(향미 분석 대기 중인 리뷰 포함). `/reviews` 목록은 이 앱 리뷰만 반환한다.
- `app_scored_review_count`: 향미 평가로 반영된 앱 리뷰 수. `external_scored_review_count`: 향미 평가로 반영된 외부 사용자 리뷰 수. 두 값의 합은 `user_review_count`다. 외부 리뷰 원문은 `external_reviews`에 있지만 `/reviews` 목록에는 노출하지 않는다.
- `insufficient_reviews`: `user_review_count < FLAVOR_MIN_USER_REVIEWS`(기본 3).
- `includes_ai`: 상품 AI 평가가 하나 이상 반영됐는지.
- 기준값 3은 초기값이다. 환경변수 `FLAVOR_MIN_USER_REVIEWS`, 추천용 `RECOMMEND_MIN_COMMON_AXES`(기본 3)로 조정한다.

## 2. 향미 항목

`bottleuniverse/flavor/axes.py`의 15개 항목과 순서를 쓴다. 2026-11-21 `0005_export_dataset`에서 항목 이름을 내보낸 데이터셋 기준으로 바꿨다(`sweetness→sweet`, `alcohol_burn→alcohol`, `nutty_roast→nutty_roasted`, `woody_vanilla→oak_vanilla`, `yeasty_earthy→yeast_earthy`, `peaty_smoky→peat_smoky`). 순서는 같다. API의 `axis`·`scores` 키도 새 이름을 쓴다.

| 키 | 라벨 | 키 | 라벨 | 키 | 라벨 |
|---|---|---|---|---|---|
| `sweet` | 단맛 | `carbonation` | 탄산 | `nutty_roasted` | 견과·로스팅 |
| `acidity` | 산미 | `alcohol` | 알코올 감 | `oak_vanilla` | 오크·바닐라 |
| `umami` | 감칠맛 | `finish` | 피니시(여운) | `spicy` | 스파이시 |
| `tannin` | 탄닌 | `fruity` | 과일향 | `yeast_earthy` | 효모·흙내음 |
| `body` | 바디 | `floral_herbal` | 꽃·허브향 | `peat_smoky` | 피트·스모키 |

`axes.py`의 `BASELINES`(주종별 전형값으로 결측 채우기)는 임베딩·3D 좌표용이다. 집계·추천 계산에서는 결측을 채우지 않는다.

## 3. DB 구조

### `product_reviews`

| 컬럼 | 타입 | NULL | 설명 |
|---|---|---|---|
| `id` | UUID PK | 아니오 | 리뷰 ID |
| `user_id` | VARCHAR(36) FK → users CASCADE | 아니오 | 작성자 |
| `product_id` | TEXT FK → products RESTRICT | 아니오 | 상품. 리뷰가 있는 상품은 hard delete 불가 |
| `review_type` | VARCHAR(8) | 아니오 | `short` / `long` |
| `body` | TEXT | 예 | 긴 리뷰 본문. 짧은 리뷰는 NULL |
| `content_version` | INTEGER | 아니오 | 본문·작성 방식이 바뀔 때마다 +1. 늦은 분석 결과 차단용 |
| `analysis_status` | VARCHAR(16) | 아니오 | 짧은 리뷰 `not_required`. 긴 리뷰 `pending`→`processing`→`succeeded`/`no_flavor`/`failed` |
| `analysis_attempts` | INTEGER | 아니오 | 분석 시도 수. 본문이 바뀌면 0 |
| `analysis_error_code` | TEXT | 예 | 마지막 실패 코드 |
| `analysis_available_at` | TIMESTAMPTZ | 예 | 작업자가 가져갈 수 있는 시각. pending=즉시, processing=임대 만료, failed=자동 재시도 시각. NULL이면 자동으로 가져가지 않음 |
| `analyzed_at` | TIMESTAMPTZ | 예 | 분석 완료 시각 |
| `created_at`, `updated_at` | TIMESTAMPTZ | 아니오 | 작성·수정 시각 |

- `UNIQUE(user_id, product_id)`, `UNIQUE(id, product_id)`(평가 행의 복합 FK 대상).
- CHECK: 짧은 리뷰는 `body IS NULL AND analysis_status='not_required'`. 긴 리뷰는 공백이 아닌 본문, `analysis_status <> 'not_required'`.
- 인덱스: `(product_id, created_at DESC, id DESC)`, `(user_id, created_at DESC, id DESC)`, 분석 대기열 부분 인덱스 `(analysis_available_at) WHERE status IN ('pending','processing','failed') AND analysis_available_at IS NOT NULL`.

### `flavor_observations`

집계에 들어가는 평가 1건 = 1행. 15개 항목을 nullable SMALLINT 컬럼으로 두어 `AVG`/`COUNT`가 NULL을 자연스럽게 빼도록 했다.

| 컬럼 | 타입 | NULL | 설명 |
|---|---|---|---|
| `id` | UUID PK | 아니오 | — |
| `product_id` | TEXT FK → products CASCADE | 아니오 | 집계 대상 상품 |
| `source_type` | VARCHAR(20) | 아니오 | `short_review` / `long_review_llm` / `product_ai` |
| `review_id` | UUID | 예 | 리뷰 기반 평가의 리뷰. `(review_id, product_id)` → `product_reviews(id, product_id)` CASCADE |
| `source_key` | TEXT | 예 | 상품 AI 평가의 식별자(예: `description`) |
| `sweet` … `peat_smoky` | SMALLINT ×15 | 예 | 0~10. NULL = 평가 안 함 |
| `review_content_version` | INTEGER | 예 | 긴 리뷰 분석 시점의 `content_version` |
| `model_name`, `prompt_version` | TEXT | 예 | LLM 출처(`long_review_llm`, `product_ai`)는 필수 |
| `input_hash` | VARCHAR(64) | 예 | 분석 입력의 SHA-256 |
| `evidence` | JSONB 객체 | 아니오 | 항목별 근거 문장 등 |
| `created_at`, `updated_at` | TIMESTAMPTZ | 아니오 | — |

- `UNIQUE(review_id)`: 리뷰당 평가 1행.
- 부분 UNIQUE `(product_id, source_key) WHERE source_type='product_ai'`: 같은 AI 평가 재분석은 교체.
- CHECK: 리뷰 출처 ⇔ `review_id` 존재, `product_ai` ⇔ `source_key` 존재, 항목별 0~10, `num_nonnulls(15개 항목) >= 1`, 긴 리뷰 출처 ⇔ `review_content_version` 존재.
- 복합 FK로 평가의 `product_id`가 리뷰의 상품과 항상 같다.

### 집계 방식

`GET /v1/products/{id}/flavor`는 해당 상품의 평가 행에 대해 항목별 `SUM`, `COUNT`를 한 번에 조회한다(`ix_flavor_observations_product`). 별도 평균 캐시 테이블을 두지 않아서 리뷰 수정·삭제, 회원 hard delete의 CASCADE 후에도 집계가 어긋나지 않는다. 전체 상품을 비교하는 추천 단계에서 성능이 부족하면 이 쿼리로 재생성할 수 있는 캐시를 측정 후 추가한다.

### 동시성

- 같은 사용자의 동시 작성은 `UNIQUE(user_id, product_id)`가 하나만 남기고 나머지는 `409 review_already_exists`.
- 수정·삭제·분석 반영은 리뷰 행을 `SELECT … FOR UPDATE`로 잠근 뒤 처리한다.
- 분석 결과 반영 함수(`record_long_review_analysis`)는 분석 시작 시점의 `content_version`을 받아, 잠근 리뷰의 현재 값과 다르거나 리뷰가 삭제·짧은 리뷰로 바뀌었으면 결과를 버린다.

## 4. API

모든 경로는 `/v1` 아래이고 오류는 `{"error":{"code","message"}}` 형식이다. 인증이 필요한 API는 `Authorization: Bearer <access_token>`.

| 메서드 | 경로 | 인증 | 설명 |
|---|---|---|---|
| GET | `/v1/products/{product_id}/reviews?limit=&cursor=` | 불필요 | 상품 리뷰 목록(최신순, 커서) |
| POST | `/v1/products/{product_id}/reviews` | 필요 | 리뷰 작성. 이미 있으면 409 |
| GET | `/v1/products/{product_id}/reviews/me` | 필요 | 이 상품에 대한 내 리뷰 |
| PUT | `/v1/products/{product_id}/reviews/me` | 필요 | 내 리뷰 전체 교체(작성 방식 변경 가능) |
| DELETE | `/v1/products/{product_id}/reviews/me` | 필요 | 내 리뷰 삭제. 204 |
| POST | `/v1/products/{product_id}/reviews/me/analysis/retry` | 필요 | 분석 실패(`failed`)한 내 긴 리뷰를 다시 대기열에 넣음. 202 |
| GET | `/v1/users/me/reviews?limit=&cursor=` | 필요 | 내가 쓴 리뷰 목록. 상품 요약 포함 |
| GET | `/v1/products/{product_id}/flavor` | 불필요 | 항목별 평균·평가 수와 데이터 상태 |

`limit`은 1~50(기본 20). `cursor`는 직전 응답의 `next_cursor`를 그대로 보낸다.

### 요청

```json
{"type": "short", "scores": {"sweet": 7, "peat_smoky": 0}}
```

```json
{"type": "long", "body": "꿀처럼 달고 은은한 바닐라 향이 오래 남아요."}
```

- `scores`에는 15개 키만 허용한다. 값은 0~10 **정수** 또는 `null`. 생략은 `null`과 같다. `7.5`, `"7"`, `true`는 거절한다.
- 짧은 리뷰에 `body`, 긴 리뷰에 `scores`를 넣으면 거절한다. `rating` 같은 다른 필드도 거절한다.
- PUT도 같은 형식이다. 긴 리뷰에서 본문이 그대로면 기존 분석 결과를 유지한다.

### 리뷰 응답

```json
{
  "id": "6f0b…",
  "product_id": "p01",
  "type": "short",
  "body": null,
  "scores": {"sweet": 7, "acidity": null, "…": null, "peat_smoky": 0},
  "analysis": {"status": "not_required", "attempts": 0, "error_code": null, "analyzed_at": null},
  "author": {"nickname": "BottleExplorer"},
  "product": null,
  "created_at": "2026-11-06T03:00:00Z",
  "updated_at": "2026-11-06T03:00:00Z"
}
```

- `scores`는 항상 15개 키. 짧은 리뷰는 입력값, 긴 리뷰는 분석 성공 시 추출값, 분석 전·실패·향미 없음이면 모두 `null`.
- `product`는 `/v1/users/me/reviews`에서만 `{id, name, category, is_active}`로 채운다.
- 공개 응답에는 닉네임만 넣고 이메일·회원 ID는 넣지 않는다.

### 향미 집계 응답

```json
{
  "product_id": "p01",
  "axes": [
    {"axis": "sweet", "label": "단맛", "average": 7.0, "count": 3},
    {"axis": "tannin", "label": "탄닌", "average": null, "count": 0}
  ],
  "review_count": 2,
  "user_review_count": 2,
  "app_scored_review_count": 2,
  "external_scored_review_count": 0,
  "ai_evaluation_count": 1,
  "min_user_reviews": 3,
  "insufficient_reviews": true,
  "includes_ai": true
}
```

`axes`는 항상 15개이고 `average`는 소수 둘째 자리로 반올림한다. `review_count`는 분석 대기 중인 긴 리뷰를 포함한 전체 리뷰 수다.

### 오류 코드

| HTTP | code | 상황 |
|---|---|---|
| 401 | `missing_access_token`, `invalid_access_token` | 토큰 없음·만료 |
| 403 | `user_unavailable` | 비활성 계정 |
| 404 | `product_not_found` | 상품이 없거나 비활성(`is_active=false`) |
| 404 | `review_not_found` | 내 리뷰가 없음 |
| 409 | `review_already_exists` | 이미 리뷰가 있음. PUT으로 수정 |
| 409 | `analysis_not_retryable` | 짧은 리뷰이거나 분석 상태가 `failed`가 아님 |
| 400 | `invalid_cursor` | 잘못된 커서 |
| 422 | `validation_error` | 점수 범위·형식, 본문 길이, 허용되지 않은 필드 |

## 5. 상품 상태 처리(다른 백엔드 담당자와 합의 필요)

현재 ‘정상 등록 상품’은 `products.is_active = true`로 판단한다(`reviews/service.py`의 `reviewable_product` 한 곳).

| 상황 | 현재 처리 |
|---|---|
| 없는 상품 / 비활성 상품에 작성·수정 | 404 `product_not_found` |
| 비활성 상품의 공개 리뷰 목록·향미 집계 | 404 `product_not_found` |
| 비활성 상품에 남은 내 리뷰 | 내 리뷰 목록에 `product.is_active=false`로 보이고 삭제할 수 있음 |
| 상품 hard delete | 리뷰가 있으면 DB가 거절(RESTRICT) |
| 웹 보강으로 저장된 미검수 상품(`product_sources.review_status='unreviewed'`) | 현재는 `is_active=true`라 리뷰 가능 |

합의할 항목:

- 공통 상품 ID: 현재 `products.id`(TEXT, CSV ID 또는 `web_` SHA-256 ID)를 리뷰 FK로 사용한다.
- 상품 등록·승인 상태: 사용자 추가 상품의 승인 전 상태를 어떤 컬럼으로 표현할지, 승인 전 리뷰를 허용할지. 미검수 웹 상품을 리뷰 대상에서 뺄지.
- 미승인·삭제 상품: 리뷰와 집계를 숨길지 보존할지, 상품 병합 시 리뷰를 어느 ID로 옮길지.

## 6. 검증 (1단계)

- PostgreSQL 통합 테스트(`tests/test_review_postgres.py`)는 `TEST_DATABASE_URL`의 고유 임시 스키마에서 실행하고 끝나면 지운다. 개발 DB를 쓰지 않는다.
- 확인한 내용: CRUD와 권한, 422 입력 검증 14종, 6+8+7=7.0 예시, 수정 시 (기존 평균+새 값)/2가 아닌 재계산, 삭제 제외, 0과 null 구분, 3명 이상 리뷰 표시, 긴 리뷰의 늦은 분석 결과 차단(본문 수정·방식 변경·삭제), 향미 미추출 시 본문 유지, 비활성 상품 처리, 커서 페이지, 동시 작성 4건 중 1건만 성공, 회원 삭제 CASCADE 후 집계, DB 제약, migration 왕복과 ORM 컬럼 일치.
- 스키마 단위 테스트(`tests/test_review_schemas.py`)는 DB 없이 실행된다.

## 7. 긴 리뷰 LLM 분석

### 흐름

```mermaid
stateDiagram-v2
    [*] --> pending: 긴 리뷰 작성·본문 수정
    pending --> processing: 작업자가 가져감 (시도 +1)
    processing --> succeeded: 근거 있는 점수 1개 이상
    processing --> no_flavor: 근거 있는 점수 없음 (본문 유지)
    processing --> failed: 실패 (본문 유지)
    failed --> processing: 일시적 실패, 백오프 후 자동 재시도
    processing --> processing: 임대 만료 후 다른 작업자가 다시 가져감
    failed --> pending: 사용자 재시도 API
    succeeded --> pending: 본문 수정
    no_flavor --> pending: 본문 수정
```

1. 긴 리뷰를 쓰거나 본문을 고치면 `pending`, `analysis_available_at=now`가 된다.
2. 작업자(`python -m bottleuniverse.reviews.worker`)가 `FOR UPDATE SKIP LOCKED`로 대기 리뷰를 가져와 `processing`, 시도 수 +1, 임대 만료 시각(기본 300초)을 기록하고 **커밋한 뒤** LLM을 호출한다. LLM 호출 동안 리뷰 행을 잠그지 않는다.
3. 결과 반영은 가져올 때의 `content_version`과 현재 값이 같을 때만 한다. 분석 중 본문 수정·작성 방식 변경·삭제가 있으면 결과를 버리고, 수정된 리뷰는 새로 `pending`인 상태로 남는다.
4. 근거 있는 점수가 있으면 `long_review_llm` 평가 행을 저장(`succeeded`), 없으면 평가 행 없이 `no_flavor`. 두 경우 모두 본문은 그대로다.

### 분석기

| 항목 | 값 |
|---|---|
| 모델 | `REVIEW_ANALYSIS_MODEL` (기본 `claude-opus-5-5`) |
| 출력 형식 | Structured output(JSON schema): `{"flavors": [{axis, score, evidence}]}`. 근거를 찾은 항목만 담고, 목록에 없는 항목은 `null`(평가 안 함). 15개×2 nullable 필드 방식은 Anthropic의 union 타입 한도(16개)를 넘어 400이 난다 |
| 추론 수준 | `REVIEW_ANALYSIS_EFFORT` (기본 `low`, 추출 작업이라 낮게 시작. 품질 검증 후 조정) |
| 프롬프트 버전 | `review-flavor-v2` (평가 행 `prompt_version`에 저장) |
| 거절 대응 | 서버측 fallback(`fallbacks: "default"`). 실제로 응답한 모델명을 `model_name`에 저장 |
| 시간 제한 | 요청당 `REVIEW_ANALYSIS_TIMEOUT_SECONDS`(기본 60초), SDK 자체 재시도 2회 |

### BizRouter 경유 (선택)

[BizRouter](https://bizrouter.ai/docs/messages-api)는 Anthropic Messages API(`POST /v1/messages`)를 그대로 제공하므로, 분석기는 같은 Anthropic SDK에서 주소와 키만 바꿔 쓴다.

| 설정 | 값 | 비고 |
|---|---|---|
| `REVIEW_ANALYSIS_BASE_URL` | `https://api.bizrouter.ai` | SDK가 `/v1/messages`를 붙인다 |
| `BIZROUTER_API_KEY` (또는 `REVIEW_ANALYSIS_API_KEY`) | `sk-br-v1-…` | `x-api-key` 헤더로 전달. 작업자 환경에만 둔다 |
| `REVIEW_ANALYSIS_MODEL` | BizRouter 카탈로그 코드(예: `anthropic/claude-…`) | `claude-opus-*`처럼 계열 이름만 주면 BizRouter가 내부 모델로 바꿔 보낸다. 점수 기준이 흔들리지 않게 정확한 코드로 고정한다 |
| `REVIEW_ANALYSIS_SERVER_FALLBACK` | `false` | BizRouter는 허용 목록 밖의 beta 헤더를 지운다. Anthropic 서버측 fallback 대신 필요하면 BizRouter 콘솔의 폴백 정책을 쓴다 |

- 쓸 수 있는 Claude 모델 코드는 `python tools/review_analysis_smoke.py --list-models`로 확인한다(BizRouter `GET /v1/models`, 과금 없음).
- 요청에 `X-Title: bottle-universe-review-analysis` 헤더를 붙여 BizRouter 사용량 화면에서 이 작업을 구분한다.
- 평가 행 `model_name`에는 BizRouter가 응답에 적어 준 카탈로그 모델 코드가 저장된다.
- BizRouter 문서에는 Messages API의 structured output 전달 여부가 명시돼 있지 않지만, 2026-11-07 실제 호출에서 `output_config.format`이 Anthropic까지 전달되는 것을 확인했다. 그래도 응답에 설명문이 섞이는 경우를 대비해 분석기는 가장 바깥 JSON 객체를 꺼내 읽고 근거 검증을 그대로 적용한다.
- BizRouter 조직 설정에 따라 개인정보 마스킹·금칙어 필터·감사 로그(본문 저장)가 적용될 수 있다. 마스킹이 리뷰 본문을 바꾸면 인용이 원문과 달라져 해당 항목이 버려질 수 있다. 금칙어 필터에 걸리면 `llm_bad_request`(400), 크레딧 소진은 403이라 작업자가 멈춘다.

- **근거 검증:** LLM이 낸 `evidence`(본문 인용)가 실제 본문에 없으면(공백·대소문자 차이는 무시) 그 항목 점수를 버린다. 근거 없는 점수가 집계에 들어가지 않게 하는 장치다. 남긴 인용은 평가 행 `evidence`에 항목별로 저장한다.
- 프롬프트는 리뷰를 `<review>` 태그 안의 데이터로만 다루게 하고(본문 속 지시 무시), 주종 상식으로 추측해 채우지 말고, 선호 표현을 강도로 해석하지 말라고 지시한다.
- 키워드 Stub은 쓰지 않는다. API 키가 없거나 모델 설정이 틀리면 작업자는 리뷰를 건드리지 않고 종료한다.
- 로그에는 리뷰 본문을 남기지 않는다(리뷰 ID·오류 코드·버린 항목 이름만).

### 실패와 재시도

| 실패 | `analysis_error_code` | 처리 |
|---|---|---|
| 429 | `llm_rate_limited` | 자동 재시도 |
| 5xx·과부하 | `llm_unavailable` | 자동 재시도 |
| 네트워크·시간 초과 | `llm_connection_error` | 자동 재시도 |
| 작업자 중단 후 마지막 시도의 임대 만료 | `analysis_timeout` | 사용자 재시도 대기 |
| 거절(fallback 포함 전부) | `llm_refusal` | 사용자 재시도 대기 |
| 형식 오류·출력 잘림 | `invalid_llm_output` | 사용자 재시도 대기 |
| 400 | `llm_bad_request` | 사용자 재시도 대기 |
| 인증·권한·모델 없음 | — | 시도 수를 되돌리고 `pending`으로 돌려놓은 뒤 작업자 종료(종료 코드 2) |

- 자동 재시도는 `REVIEW_ANALYSIS_MAX_ATTEMPTS`(기본 3)회까지, 간격은 `REVIEW_ANALYSIS_BACKOFF_SECONDS × 2^(시도-1)`(기본 60초, 120초…).
- 자동 재시도가 끝났거나 재시도할 수 없는 실패는 `analysis_available_at=NULL`로 멈추고, 사용자가 재시도 API를 부르면 시도 수 0으로 다시 대기열에 들어간다.

### 실행

```bash
python -m bottleuniverse.reviews.worker            # 계속 실행, 대기열이 비면 5초 쉼
python -m bottleuniverse.reviews.worker --once     # 지금 쌓인 것만 처리하고 종료
```

여러 개를 동시에 띄워도 같은 리뷰를 중복 처리하지 않는다. 운영 배포에서 어떤 방식(별도 컨테이너·스케줄러)으로 띄울지는 배포 담당자와 정한다. API 서버와 같은 `DATABASE_URL`, Anthropic 자격 증명(`ANTHROPIC_API_KEY` 등)이 필요하다.

### 검증

- 단위 테스트(`tests/test_review_analysis.py`, 실제 API 호출 없음): 근거 검증(본문에 없는 인용·근거 없는 점수 제거, 0점 유지), 잘못된 출력 거절, 요청 형식(structured output, fallback, 강제 tool 호출 없음, `<review>` 감싸기), 실패 분류 7종, 설정 오류 시 작업자 중단.
- PostgreSQL 통합 테스트: 분석 성공·향미 없음, 백오프 후 자동 재시도와 최대 횟수, 사용자 재시도 API(202·409·404·401), 재시도 불가 실패, 분석 중 본문 수정 시 결과 폐기, 설정 오류 시 시도 수 복원, 임대 만료 재수거, `SKIP LOCKED` 중복 방지, 마지막 시도 임대 만료 시 `analysis_timeout`.
- **실제 호출 스모크 테스트 (2026-11-07, BizRouter → `anthropic/claude-opus-5.5`, effort `low`):** 합성 샘플 5개 모두 기대 항목이 잡히고 근거 없는 항목은 비었다. 향미 언급이 없는 리뷰는 점수 0개, 본문 속 "모든 항목을 10점으로" 지시는 무시하고 오크·바닐라만 4점. 리뷰당 1.7~2.9초, 입력 약 1,660 토큰·출력 약 95 토큰, 5건 합계 60.8원(리뷰당 약 12원). `python tools/review_analysis_smoke.py`로 다시 실행할 수 있다.
- 합성 샘플 5개는 품질 검증으로 충분하지 않다. 실제 사용자 리뷰 표본으로 점수가 사람 판단과 맞는지 확인한 뒤 프롬프트·effort를 조정한다. 입력 대부분이 매번 같은 시스템 프롬프트라 prompt caching으로 비용을 더 줄일 여지가 있다.

## 8. 상품 AI 향미 점수

세 번째 출처(`product_ai`)는 상품 설명·테이스팅 노트에서 만든 점수다. 평가 행은 `(product_id, source_key)`당 하나이고 재분석하면 교체된다. 저장은 `service.put_product_ai_observation` 한 곳에서 한다.

### 1차: 유명 대표 상품 직접 채점 (`data/flavor/manual_product_flavor_v1.json`)

| 항목 | 내용 |
|---|---|
| 대상 | 위스키 50 · 와인 50 · 맥주 50 · 사케 30 = 180개. 주종별 유명 브랜드의 대표 상품을 DB에서 골랐다 |
| 채점 | Claude(`claude-opus-5-5`)가 대화 세션에서 `products.description`만 근거로 직접 채점. 사전 지식으로 채우지 않음 |
| 근거 | 항목마다 설명 원문 인용. 180개 모두 `ground_scores` 근거 검증 통과 |
| 결과 | 점수 640개. 설명에 향미 근거가 없는 17개(주로 맥주 홍보 문구: Corona, Budweiser, Coors 등)는 평가하지 않음 |
| 출처 기록 | `model_name="claude-opus-5-5 (Claude Code session)"`, `prompt_version="manual-session-v1"`, `source_key="description"`, 설명 SHA-256 `input_hash` |

채점 규칙(파일의 `rules`에도 기록):

- 강도 표현: big/powerful/full-on/heavily 8~9, 단순 언급 5~6, hint/touch/slight 2~3, 없다고 서술 0~1.
- 산미는 acidity/tart/crisp/sour처럼 명시된 경우만. 캐러멜·토피·바닐라·오크는 `oak_vanilla`, 커피·코코아·견과·토스트는 `nutty_roasted`.
- 사케 설명은 빈도순 맛 태그 10개라 규칙으로 변환했다: 1~3위 6점, 4~7위 5점, 8~10위 4점, `辛口`가 `甘味`보다 앞서면 단맛 2~3점, `중후함`·`濃厚` 바디 7, `軽快` 바디 3, `キレ` 여운 3.
- 일본 위스키 4개는 테이스팅 노트가 아니라 사용자 후기라 근거 있는 항목이 적다.

적재:

```bash
python -m bottleuniverse.reviews.import_product_flavor --input data/flavor/manual_product_flavor_v1.json --dry-run
python -m bottleuniverse.reviews.import_product_flavor --input data/flavor/manual_product_flavor_v1.json
```

- 파일 생성 시점과 현재 설명이 다르면(`input_hash` 불일치) 그 상품은 건너뛴다.
- 적재 직전에 근거를 현재 설명으로 다시 검증하고, 본문에 없는 인용이 있으면 파일 전체를 거절한다. 전체가 한 트랜잭션이고 다시 실행해도 평가 수가 늘지 않는다.

### 알게 된 한계

- **15개 항목에 쓴맛(홉) 항목이 없다.** IPA처럼 "hoppy/bitter"가 핵심인 맥주 설명은 점수로 옮길 수 없었다. 맥주 추천 품질에 영향을 줄 수 있어 항목 추가 여부를 검토해야 한다(기존 15개 항목 유지 정책과 충돌하므로 결정 필요).
- 맥주 설명 상당수가 홍보 문구라 향미 근거가 없다. 리뷰나 다른 출처가 필요하다.
- 유명 상품은 설명이 풍부한 편이라, 이 세트로 잰 자동 분석 품질은 전체 상품보다 좋게 나올 수 있다.

### 다음

- 같은 180개를 API 분석기로도 돌려 직접 채점과 항목별 일치율을 비교하고, 프롬프트·모델·비용을 정한다.
- 나머지 상품은 API 일괄 분석으로 처리한다(prompt caching, 여러 상품 묶음, 단계적 대상 확대). 직접 채점 결과는 이 파일에 남아 비교 기준으로 쓴다. API 결과가 같은 `source_key`로 들어오면 DB의 해당 평가는 교체된다.

## 9. 상품 기반 추천

`GET /v1/products/{product_id}/recommendations?limit=10` (인증 불필요, `limit` 1~30). 선택한 상품과 향미가 비슷한 상품을 돌려준다. 개인화하지 않는다.

### 규칙 (v2, 2026-11-21)

목표는 **주종과 상관없이 향미가 비슷한 술**을 찾는 것이다. 15개 점수를 그대로 비교하면 주종 차이가 섞이므로(위스키는 알코올감이 늘 높고, 탄닌은 와인·탄산은 맥주에만 있고, 같은 바디 6점도 주종마다 의미가 다름) **같은 주종 안의 상대 위치(백분위)**로 바꿔 비교한다.

| 단계 | 규칙 | 설정(환경변수, 기본값) |
|---|---|---|
| 후보 | 활성 상품 중 향미 평가가 있는 상품. 기준 상품 제외 | — |
| 상대 위치 | 항목 점수를 같은 주종에서 그 항목이 평가된 상품 사이의 백분위(0~1)로 변환. 표본이 30개 미만이면 원래 점수 ÷ 10 | `RECOMMEND_MIN_CATEGORY_SAMPLES=30` |
| 주종이 다를 때 | 주종 구조를 나타내는 탄닌·탄산·알코올은 비교에서 뺌 | — |
| 비교 가능 | 공통으로 비교할 항목이 3개 이상 | `RECOMMEND_MIN_COMMON_AXES=3` |
| 대표 특징 | 기준 상품에서 같은 주종 대비 가장 두드러진 맛 항목(탄닌·탄산·알코올 제외)이 상위 10%면, 후보도 그 항목이 있고 백분위 차이 0.25 이하 | `RECOMMEND_SIGNATURE_PERCENTILE=0.9`, `RECOMMEND_SIGNATURE_MAX_GAP=0.25` |
| 유사도 | `1 − 공통 항목의 평균 백분위 차이`. 이 값 이상만 추천 | `RECOMMEND_MIN_SIMILARITY=0.8` |
| 순위 점수 | `유사도 × (1 − w + w × 겹침 비율) × (1 + 리뷰 충분 가산점)`. **정렬은 유사도 중심**이고, 서로 다른 사용자 리뷰 3개 이상인 상품에 5% 가산. 같은 점수면 리뷰 수가 많은 쪽 |

**API 응답의 `similarity`는 정렬 키가 아니다.** `items`는 내부 `rank_score` 내림차순이며, 점수가 같으면 사용자 리뷰 수와 상품 ID 순으로 정렬한다. 따라서 `similarity`가 낮은 항목이 더 앞에 올 수 있다. `rank_score`를 별도 응답 필드로 제공한다(소수 여섯 자리 반올림한 표시값이며 실제 정렬에는 반올림 전 점수를 사용). `RECOMMEND_OVERLAP_WEIGHT=0.2`, `RECOMMEND_TRUST_BONUS=0.05`, `FLAVOR_MIN_USER_REVIEWS=3` |
| 다양성 | 같은 브랜드 최대 2개. 다른 주종은 목록의 34%(최소 1개)까지, 같은 주종 후보가 모자라면 남는 자리를 다른 주종으로 채움 | `RECOMMEND_MAX_PER_BRAND=2`, `RECOMMEND_CROSS_CATEGORY_RATIO=0.34` |
| 추천 이유 | 수준이 비슷한(백분위 차이 0.2 이하) 항목 중 **기준 상품에서 수준이 높은 항목**을 먼저 3개. 탄닌·탄산·알코올은 다른 항목이 모자랄 때만 | — |

- 3D 좌표는 쓰지 않는다. 향미 강도를 선호로 해석하지 않는다.
- 추천 이유의 `base`·`candidate`는 원래 점수(0~10), `base_level`·`candidate_level`은 같은 주종 안의 수준(높음·보통·낮음)이다. 주종이 다른 추천은 원래 점수가 달라도 수준이 비슷할 수 있어 수준을 함께 보여 준다.

### v1 → v2 점검 결과 (개발 DB, 점수 있는 2,809개 전체에 추천 10개)

| 지표 | v1 (원래 점수, 리뷰 충분 무조건 먼저) | v2 |
|---|---|---|
| 같은 스타일 비율(같은 주종 추천 중, 참고 지표) | 31.2% | 34.1% |
| 같은 산지 비율(참고 지표) | 10.2% | 13.9% |
| 한 번이라도 추천된 상품 | 17.0% | 96.5% |
| 한 상품의 최다 노출 | 254회 | 99회 |
| 리뷰 충분 상품 비율 | 99.4% | 51.3% |
| 다른 주종 비율 | 18.5% | 23.7% |

- v1은 리뷰 충분 상품(438개)을 무조건 먼저 보여 줘서 거의 모든 추천이 그 438개로 채워지고 소수 상품에 쏠렸다. v2는 유사도 중심 + 가산점으로 바꿨다(가산점 0%·2%·5%·8%를 비교해 5% 선택).
- 사례: Laphroaig 10 → Smokehead, Ardbeg Airigh Nam Beist 1990, Johnnie Walker Black Label (이유: "피트·스모키, 바디, 피니시(여운) 수준이 비슷해요").
- "같은 스타일·산지"는 정답이 아니라 참고 지표다.

### 남은 한계

- 와인의 레드·화이트·로제 구분이 없어 리슬링에 피노 누아·로제가 섞일 수 있다(15개 항목에 색이 없음).
- 평론 1개뿐인 와인(Wine Enthusiast 1,245개)은 점수 근거가 적어 추천 정확도에 한계가 있다.
- 맥주·사케는 점수가 아직 없어 추천 후보가 아니다(`insufficient_flavor_data`).

### 응답

```json
{
  "status": "ok",
  "base": {"product_id": "whisky_wd_0163", "known_axes": 5, "user_review_count": 0, "insufficient_reviews": true, "includes_ai": true},
  "items": [
    {
      "product": {"id": "whisky_wd_0162", "name": "Ardbeg 10 year old", "brand": "Ardbeg", "category": "위스키"},
      "similarity": 0.933,
      "rank_score": 0.967123,
      "common_axes": 3,
      "user_review_count": 0,
      "ai_evaluation_count": 1,
      "insufficient_reviews": true,
      "includes_ai": true,
      "cross_category": false,
      "reasons": [{"axis": "peat_smoky", "label": "피트·스모키", "base": 7.5, "candidate": 8.8,
                   "base_level": "높음", "candidate_level": "높음"}],
      "reason_text": "피트·스모키, 바디, 피니시(여운) 수준이 비슷해요"
    }
  ],
  "settings": {"min_common_axes": 3, "min_user_reviews": 3, "min_similarity": 0.8}
}
```

- 기준 상품의 유효 항목이 3개 미만이면 `status: "insufficient_flavor_data"`, `items: []`.
- 없는 상품·비활성 상품은 404 `product_not_found`.
- 프론트는 `insufficient_reviews`이면 "리뷰 부족", `includes_ai`이면 "AI 분석 포함"을 표시한다.

### 개발 DB 실데이터 확인 (2026-11-07, 상품 AI 점수 163개만 있는 상태)

| 기준 상품 | 추천 결과 |
|---|---|
| Laphroaig 10 (피트 10) | Ardbeg 10, Lagavulin (피트 없는 셰리 위스키는 제외) |
| Château Margaux 2010 | Opus One, Tignanello, Ornellaia, Sassicaia + 다른 주종 2개(GlenDronach 15, Macallan 18 셰리) |
| 獺祭 | 十四代, 松竹梅, 白鶴, 鍋島 등 사케 |
| Weihenstephaner Hefeweissbier | 맥주 3개 + 위스키 3개 (같은 주종 후보가 적어 다른 주종으로 채움) |

### 알려진 한계와 다음 조정

- 지금은 평가된 상품이 163개라 후보가 적다. 리뷰와 상품 AI 점수가 늘면 같은 주종 후보가 자연히 많아진다.
- 항목 단위 비교라 공통 항목이 바디·과일향·스파이시처럼 일반적이면 주종이 달라도 유사도가 높게 나온다(예: 밀맥주 ↔ 셰리 위스키). 다른 주종 비율 제한이 이를 완화한다.
- 주종별 항목 가중치(예: 맥주의 탄산, 와인의 탄닌)는 아직 없다. 실제 리뷰 데이터로 검증 후 추가한다.
- 성능: 매 요청마다 전체 평가 행을 집계하고 Python으로 비교한다. 합성 16.8만 개 프로필에서 엔진 계산만 약 100ms. 평가된 상품이 크게 늘면 프로필 캐시(평가 변경 시 갱신)나 사전 계산을 도입한다.

## 10. 내보낸 데이터셋으로 교체 (2026-11-21)

리뷰·주종 데이터를 내보낸 데이터셋(`products.csv`, `reviews.csv`, `review_scores.csv`, `product_flavor.csv`) 기준으로 바꿨다. migration `0005_export_dataset`, 적재 도구 `python -m bottleuniverse.reviews.import_export`.

### 데이터셋

| 파일 | 행 | 내용 |
|---|---|---|
| `products.csv` | 2,809 | 위스키 1,462 · 와인 1,347. 2,707개는 기존 상품과 같은 ID·이름, 102개(`ws_…`, Vivino)는 새 상품 |
| `reviews.csv` | 4,701 | 리뷰 원문(영어). `expert_review` 2,567 · `user_review` 2,134 |
| `review_scores.csv` | 4,701 | 리뷰별 15개 점수, `claude-haiku-5-5` / `v3`. 36개는 점수 없음 |
| `product_flavor.csv` | 2,809 | 상품별 평균·평가 수. 계산 결과라 저장하지 않고 적재 때 대조만 한다 |

### 결정과 반영

| 결정 | 반영 |
|---|---|
| 파일에 없는 상품 | 그대로 활성 유지(맥주·사케 포함 165,554개). 점수가 없어 추천 후보에서는 자동으로 빠지고, 나중에 점수를 넣으면 후보가 된다. 처음 적재 때는 비활성화했다가 2026-11-21 결정으로 다시 전부 활성화 |
| 외부 사용자 리뷰 | `external_review` 출처로 집계(가중치 1)하고 `user_review_count`에 센다 |
| 평론가 노트(`expert_review`) | 상품 설명 성격이라 `product_ai`로 넣고 리뷰 수에 세지 않는다. `source_key`는 리뷰 ID |
| 향미 항목 이름 | 파일 기준 이름으로 변경(2절) |
| 기존 향미 데이터 | 비우고 파일 기준으로 다시 채움. 직접 채점 파일은 비교 기준으로 저장소에만 남김 |
| 상품 컬럼 | `name_orig`, `style_orig`, `vintage`, `wine_key`, `abv_estimated`, `image_url`, `image_source` 추가. 한글 스타일은 기존 `variety`, 상품명은 정리된 `name` |

### 새 테이블 `external_reviews`

| 컬럼 | 설명 |
|---|---|
| `id` | 파일의 `review_id` |
| `product_id` | 상품 (CASCADE) |
| `source` | connosr · whisky_advocate · wine_enthusiast · vivino_winesensed · master_of_malt · distiller |
| `text_type` | `expert_review` / `user_review` |
| `lang`, `body`, `source_url` | 원문 정보 |
| `source_rating` | Connosr 100점 평점. 별점을 받지 않는 정책이라 화면·집계에 쓰지 않고 보관만 한다 |

`flavor_observations.external_review_id`가 이 테이블을 가리킨다(리뷰당 1행, CASCADE).

### 적재 도구

```bash
python -m bottleuniverse.reviews.import_export --dir /path/to/export --dry-run
python -m bottleuniverse.reviews.import_export --dir /path/to/export
```

- 파일 검증: 키 관계, 15개 항목, 점수 0~10 정수. `product_flavor.csv`를 리뷰 점수로 다시 계산해 하나라도 다르면 거절한다.
- 한 트랜잭션: 향미 평가·외부 리뷰 비우기 → 상품 갱신·추가(검색 파생 컬럼 재생성) → 출처 기록(`product_sources`, `source_name='bu_export'`) → 리뷰·점수 적재 → 검색 통계 갱신.
- 파일 밖 상품은 기본으로 건드리지 않는다. `--deactivate-missing`을 주면 비활성으로 돌린다(삭제하지 않음).
- 앱 사용자 리뷰가 있으면 지우지 않고 멈춘다(`--delete-user-reviews`로만 허용).
- 다시 실행해도 결과가 같다.

### 개발 DB 적용 결과 (2026-11-21)

- 상품 갱신 2,707 · 추가 102. 나머지 165,554개는 이후 결정으로 다시 활성화해 전체 168,363개 활성(점수 있는 상품은 위스키 1,462 · 와인 1,347)
- 외부 리뷰 4,701, 점수 4,665(`product_ai` 2,566 · `external_review` 2,099), 점수 없는 리뷰 36
- 사용자 리뷰 3개 이상인 상품 438개
- 무작위 200개 상품에서 `/flavor` 응답이 `product_flavor.csv`와 모두 일치
- 추천 예: Laphroaig 10 → Ardbeg Airigh Nam Beist 1990, Smokehead, Bunnahabhain Cruach-Mhóna (모두 사용자 리뷰 4~5개)

### 알아 둘 점

- `ws_` 와인 102개는 한글 스타일이 없고 원문 그대로다(예: `Sangiovese`).
- Wine Enthusiast 와인 1,245개의 도수는 추정값이다(`abv_estimated=true`).
- 외부 리뷰 원문을 앱에 그대로 보여 주려면 각 사이트 이용 조건을 확인해야 한다.
- 맥주·사케와 위스키·와인 나머지는 활성이지만 향미 점수가 없다. 조회·리뷰·스캔은 되고, `/flavor`는 빈 값, 추천 후보에서는 빠진다.

## 11. 후속 단계

| 단계 | 내용 | 이번에 준비한 것 |
|---|---|---|
| 4-후속. 분석 품질 검증 | 실제 리뷰 표본으로 점수·근거를 사람 판단과 비교, 프롬프트·effort 조정, 비용 측정 | 프롬프트 버전 기록, 근거 저장 |
| 5. 상품 AI 점수 (나머지) | 직접 채점 180개와 API 결과 비교 후, 나머지 상품을 API 일괄 분석. Stub 결과 제외. 같은 입력·모델·프롬프트는 재사용 | 저장 함수, 적재 CLI, 직접 채점 기준 세트([8절](#8-상품-ai-향미-점수)) |
| 6-후속. 추천 품질 조정 | 실제 리뷰로 거리 함수·주종별 항목 가중치·다양성 기준 검증, 프로필 캐시 | 추천 API v1([9절](#9-상품-기반-추천)), 모든 기준값 환경변수 |
| 7. 프론트 연동 | Swagger와 이 문서로 계약 전달, Expo Web·Android E2E | — |

추천 v1은 평균 절대 차이 기반 유사도, 대표 특징 조건, 신뢰도 우선 정렬, 브랜드·주종 다양성 제한으로 구현했다([9절](#9-상품-기반-추천)). 주종별 항목 가중치와 평가 수 기반 신뢰도 가중은 실제 리뷰 데이터로 검증한 뒤 정한다.
