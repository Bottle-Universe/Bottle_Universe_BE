# 개인 기록 API (보관함 · 스캔 이력)

- 마이그레이션: `0006_personal_records` (`user_products`, `scan_histories`)
- 모든 `/v1/users/me/*` API는 `Authorization: Bearer <access token>`이 필요하다. 없으면 401 `missing_access_token`.
- 오류 형식은 공통 `{error:{code,message}}`이다.

OG 앱은 시음 기록·계정을 기기(AsyncStorage)에만 저장했다. 이 API로 시음 기록을 서버에 저장하면 향미 우주·지구본·도전과제·계정 통계를 같은 기록에서 계산할 수 있다.

## 1. 보관함 (관심 · 마셔 봄)

규칙
- 관심(`is_favorite`)과 마셔 봄(`tasted_at`)은 서로 독립이다. 관심 표시만으로 마셔 봄을 기록하지 않는다.
- 둘 다 해제하면 보관함 행을 지운다.
- 추가는 정상 등록 상품만 가능하다(리뷰와 같은 기준, `products.is_active`). 그 밖에는 404 `product_not_found`.
- 이미 보관함에 있는 상품이 비활성이 되어도 목록에 보이고(`product.is_active=false`), 해제할 수 있다.
- 마셔 봄은 상품당 시각 하나다. 다시 기록하면 시각을 바꾼다. 여러 번 마신 기록은 후속 범위다.
- 해제는 반복해도 같은 결과다(멱등).

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/users/me/products?filter=all\|favorite\|tasted&limit=20&cursor=` | 내 보관함. `tasted`는 마신 시각 최신순, 나머지는 최근 변경순 |
| GET | `/v1/users/me/products/summary` | 마셔 본 상품 수·관심 수, 주종·국가 분포, 평균 도수 |
| GET | `/v1/users/me/products/{product_id}` | 상세 화면용 상태. 보관함에 없으면 false/null. 없는 상품은 404 |
| PUT | `/v1/users/me/products/{product_id}/favorite` | 관심 표시 |
| DELETE | `/v1/users/me/products/{product_id}/favorite` | 관심 해제 |
| PUT | `/v1/users/me/products/{product_id}/tasted` | 마셔 봄 기록. 본문 `{"tasted_at": "2026-10-03T19:30:00+09:00"}`은 선택, 생략하면 현재 시각 |
| POST | `/v1/users/me/products/tasted:batch` | 기기 시음 기록 일괄 동기화(1~100건). 전체 성공 또는 전체 실패 |
| DELETE | `/v1/users/me/products/{product_id}/tasted` | 마셔 봄 해제 |

`tasted_at`은 시간대가 있어야 한다(없으면 422). 현재보다 5분 넘게 미래이면 422 `tasted_at_in_future`.

일괄 동기화 예시:

```json
{"items":[{"product_id":"whisky_123","tasted_at":"2026-10-03T19:30:00+09:00"},{"product_id":"whisky_124"}]}
```

- `POST /v1/users/me/products/tasted:batch`는 인증 필수. 응답은 `{"items":[CollectionStateOut,...]}` 형식이며 **요청 순서대로** 상태를 반환한다.
- 같은 `product_id`가 중복되거나 100건 초과면 422. 비활성/존재하지 않는 상품이 하나라도 있으면 404 `product_not_found`로 **전체 미적용**.
- 시각은 기존 단건 API와 동일하게 시간대가 필요하고 미래 5분 초과는 422. `tasted_at`을 생략하면 서버 현재 시각.
- 기존의 `is_favorite`는 유지한다. 같은 시음 기록을 다시 보내도 해당 상품의 시각만 갱신한다. 기록이 처음 등록된 상품은 관심 상태가 false다.


상태 응답(PUT/DELETE/GET 단건)

```json
{"product_id": "whisky_123", "is_favorite": true, "tasted": true,
 "tasted_at": "2026-10-03T10:30:00Z", "updated_at": "2026-11-22T03:00:00Z"}
```

목록 응답

```json
{"items": [{"product": {"id": "whisky_123", "name": "Laphroaig 10", "brand": "Laphroaig", "category": "위스키",
                        "country": "Scotland", "region": "Islay", "abv": 40.0, "image_url": null, "is_active": true},
            "is_favorite": true, "tasted_at": "2026-10-03T10:30:00Z",
            "created_at": "...", "updated_at": "..."}],
 "next_cursor": null}
```

요약 응답(계정 통계·도감·도전과제용)

```json
{"tasted_count": 3, "favorite_count": 1,
 "categories": [{"value": "위스키", "count": 2}, {"value": "와인", "count": 1}],
 "countries": [{"value": "Scotland", "count": 2}, {"value": "Spain", "count": 1}],
 "average_abv": 33.3}
```

국가는 상품 데이터의 국가명 그대로다. 지구본의 ISO 코드 변환은 앱에서 한다(OG `countryToIso`).

## 2. 스캔 이력

규칙
- `/scan`, `/scan_base64` 요청에 로그인 토큰이 있으면 결과를 이력에 저장하고, 응답에 `scan_id`를 함께 준다. 토큰이 없으면 저장하지 않고 `scan_id: null`이다.
- 토큰을 보냈는데 잘못됐거나 만료됐으면 스캔도 401이다. 앱은 다른 API처럼 토큰을 갱신한 뒤 다시 보낸다.
- 이미지·base64·AI 응답 원문은 저장하지 않는다. 저장하는 것은 정제한 추출 정보, 결과 상태, 후보(상품 ID·점수 최대 10개), 매칭 점수, 추출 신뢰도다.
- 서버가 확정한 `HIT`/`ENRICHED`만 `matched_product`로 연결한다. `AMBIGUOUS`/`LOW_CONFIDENCE`는 후보만 남긴다. 사용자가 후보를 고르면 앱이 `PUT .../tasted`로 기록한다.
- 이력 저장에 실패해도 스캔 응답은 정상으로 돌아간다(`scan_id: null`).
- `/lookup`(이름 검색)은 스캔이 아니라 이력에 저장하지 않는다.

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/users/me/scans?limit=20&cursor=` | 내 스캔 이력, 최신순 |
| DELETE | `/v1/users/me/scans/{scan_id}` | 이력 한 건 삭제(204). 없거나 남의 이력이면 404 `scan_not_found` |

```json
{"items": [{"id": "6f0c...", "result_status": "AMBIGUOUS", "matched_product": null,
            "extraction": {"producer": "Ardbeg", "expression": "10", "country": "Scotland"},
            "candidates": [{"product_id": "w2", "score": 0.71}, {"product_id": "w1", "score": 0.65}],
            "match_score": 0.71, "extraction_confidence": 0.9, "created_at": "..."}],
 "next_cursor": null}
```

## 3. 삭제와 보존

- 회원을 삭제하면 보관함·스캔 이력도 함께 지운다(CASCADE).
- 개인 기록이 참조하는 상품은 삭제할 수 없다(RESTRICT). 상품 노출 중단은 `is_active=false`로 한다.
- 목표 설계의 `scan_histories.flavor_model_id`는 `flavor_models` 테이블이 생길 때 추가한다.

## 4. 후속

- 여러 번 마신 기록(시음 노트·날짜별 로그)이 필요하면 별도 테이블로 분리한다.
- 스캔 이력의 후보를 사용자가 확정한 결과를 이력에 연결하는 기능.
- 보관함 기반 개인화 추천은 계획 없음(현재는 상품 기반 추천만).

## 5. 취향 리포트

`GET /v1/users/me/taste-report` (로그인 필요)

마셔 본 기록으로 만든 취향 요약이다. OG 앱의 취향 리포트(`ReportScreen`)는 향미 계열로 6개 항목을 대략 추정했는데, 이 API는 상품의 실제 15개 항목 점수를 쓴다.

규칙
- 마셔 본 상품 중 **향미 점수가 있는 상품이 3개 이상**이어야 프로필(`axes`, `top_axes`, `summary_text`)을 만든다. 모자라면 `enough_data: false`이고 주종·국가·도수 통계만 준다.
- 항목별 `average`는 원래 점수 평균, `position`은 같은 주종 안 상대 위치(백분위) 평균이다. 추천 v2와 같은 기준이라 위스키를 많이 마셨다고 알코올 감이 늘 높게 나오지 않는다.
- `top_axes`는 탄닌·탄산·알코올(주종 구조)을 빼고, 마셔 본 상품 절반 이상에 점수가 있는 항목 중 `position`이 높은 3개다.
- 향미 점수가 있는 상품이 6개 이상이면 마신 시각 순으로 앞·뒤 절반의 `top_axes`를 비교해 `trend_text`를 준다.
- 향미 강도는 "마신 술의 특징"이지 선호 점수가 아니다.

```json
{
  "tasted_count": 6,
  "flavor_product_count": 6,
  "enough_data": true,
  "axes": [{ "axis": "peat_smoky", "label": "피트·스모키", "average": 5.7, "position": 0.62, "level": "보통", "product_count": 6 }],
  "top_axes": [{ "axis": "peat_smoky", "label": "피트·스모키", "average": 5.7, "position": 0.62, "level": "보통", "product_count": 6 }],
  "summary_text": "마신 술들은 피트·스모키, 효모·흙내음, 피니시(여운) 수준이 상대적으로 높아요",
  "trend_text": "최근에는 효모·흙내음 쪽으로 옮겨 가고 있어요 (이전: 산미)",
  "earlier_top_axes": ["산미", "피트·스모키"],
  "recent_top_axes": ["효모·흙내음", "피트·스모키"],
  "categories": [{ "value": "위스키", "count": 6 }],
  "countries": [{ "iso": "826", "name": "영국", "count": 6 }],
  "average_abv": 42.0,
  "recent": [{ "product": { "id": "whisky_1260", "name": "...", "...": "..." }, "tasted_at": "2026-10-06T00:00:00Z" }]
}
```
