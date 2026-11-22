# 상품 상세 API

`GET /v1/products/{product_id}` (로그인 선택)

OG 앱 상세 화면(`DetailScreen`)의 원산지·소개 부분을 서버에서 준다. 향미 점수는 `GET /v1/products/{id}/flavor`, 비슷한 술은 `GET /v1/products/{id}/recommendations`로 따로 받는다.

## 공개 범위
- 정상 등록 상품(`is_active`)만 보인다. 없거나 비활성이면 404 `product_not_found`.
- 예외: 로그인한 사용자가 **보관함에 담았거나 리뷰를 쓴** 비활성 상품은 본인에게만 보인다(`is_active: false`). 보관함·내 리뷰 목록에서 눌렀을 때 404가 나지 않게 하기 위해서다.
- 토큰을 보냈는데 잘못됐으면 401.

## 응답

```json
{
  "id": "jpwhisky_001",
  "name": "Hibiki Japanese Harmony",
  "name_orig": "Hibiki Japanese Harmony",
  "brand": "Hibiki Japanese Harmony",
  "category": "위스키",
  "variety": "재패니즈 위스키",
  "style": "Japanese Whisky",
  "vintage": null,
  "abv": null,
  "abv_estimated": false,
  "origin": { "country": "일본", "iso": "392", "name_ko": "일본", "name_en": "Japan", "region": "" },
  "description": "Color: Rich and deep in amber character, ...",
  "attributes": { "age": 12, "cask": "bourbon", "producer": "Hibiki Japanese Harmony", "abv": null },
  "image_url": null,
  "source": "Japanese Whisky Review (Master of Malt)",
  "is_active": true,
  "me": { "is_favorite": false, "tasted_at": null, "has_review": false }
}
```

| 필드 | 설명 |
|---|---|
| variety / style | 세부 종류(한국어) / 원문 스타일 표기 |
| abv_estimated | 도수가 추정값이면 true |
| origin | 상품 데이터의 국가 표기와 도감 국가 코드(스코틀랜드 → `826 영국`). 모르는 국가면 iso·이름 null |
| attributes | 주종별 추가 정보. 키가 주종마다 다르다(위스키 `age`·`cask`, 와인 `varietal`·`vintage`, 맥주 `style` 등) |
| image_url | 현재 데이터에서 이미지가 있는 상품은 332개뿐이다 |
| me | 로그인 시에만. 관심·마셔 봄·내 리뷰 여부(상세 화면 버튼 상태) |

가격·평점 컬럼은 현재 데이터에 값이 없어 응답에 넣지 않았다.
