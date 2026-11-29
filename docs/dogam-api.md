# 도감 API (지구본 국가별 컬렉션)

OG 앱의 원산지 지구본(도감)은 17만 개 상품을 국가별 파일로 앱에 넣어 썼다. 이 API는 같은 정보를 서버 DB에서 준다.

## 국가 코드
- 상품 `country`는 한국어 국가명(일부 ISO2 코드)이다. 도감은 지구본(world-atlas)과 같은 **ISO 3166-1 숫자 코드**(`iso`, 예: `826`) 단위로 묶는다. 매핑은 `bottleuniverse/dogam/countries.py`.
- 스코틀랜드·잉글랜드·영국은 지구본에서 한 나라라서 `826 영국`으로 합친다. 같은 나라의 ISO2 표기(예: `IL`)도 합친다.
- 국가를 알 수 없거나 비어 있는 상품은 도감에 없다. 현재 데이터 기준 88개국, 상품 168,176개.
- 정상 등록 상품(`is_active`)만 센다. 전체 요약은 서버 프로세스 안에서 5분 캐시한다.

## API
로그인은 선택이다. 토큰을 보내면 내가 마셔 본 정보가 함께 오고, 잘못된 토큰이면 401이다.

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/dogam/countries` | 국가별 상품 수(많은 순). 로그인 시 국가별 마셔 본 수 |
| GET | `/v1/dogam/countries/{iso}/products?q=&category=&tasted_only=&limit=&cursor=` | 국가별 상품 목록(이름순) |

### GET /v1/dogam/countries

```json
{
  "country_count": 88,
  "product_total": 168176,
  "tasted_country_count": 1,
  "countries": [{
    "iso": "826", "code": "GB", "name_ko": "영국", "name_en": "United Kingdom",
    "total": 3892, "categories": { "위스키": 3067, "맥주": 762, "와인": 63 },
    "tasted": 6, "tasted_categories": { "위스키": 6 }
  }]
}
```

`tasted`, `tasted_categories`, `tasted_country_count`는 로그인하지 않으면 `null`이다. 지구본에서 국가 색(미시음 → 시음)을 칠할 때 `tasted > 0`을 쓴다.

### GET /v1/dogam/countries/{iso}/products

| 쿼리 | 설명 |
|---|---|
| q | 상품명·지역명 대소문자 무시 부분 일치(선택, 최대 100자). 공백만 입력하면 검색하지 않음. 검색어 변경 시 cursor를 초기화 |\n| category | `위스키` / `와인` / `맥주` / `사케` (선택) |
| tasted_only | `true`면 마셔 본 상품만. 로그인 필요(없으면 401 `missing_access_token`) |
| limit, cursor | 기본 20, 최대 50. 이름순 커서 |

```json
{
  "country": { "iso": "826", "name_ko": "영국", "total": 3892, "...": "..." },
  "items": [{
    "product": { "id": "whisky_123", "name": "Ardbeg 10", "brand": "Ardbeg", "category": "위스키",
                 "region": "아일라", "abv": 46.0, "image_url": null },
    "is_favorite": false,
    "tasted_at": "2026-10-01T00:00:00Z"
  }],
  "next_cursor": "..."
}
```

예: `GET /v1/dogam/countries/826/products?q=Islay&limit=20`\n\n`country.total`은 검색 결과 수가 아니라 해당 국가의 전체 활성 상품 수다. `q`는 반환 목록에만 적용되며 기존 이름순 커서 페이지네이션과 함께 사용할 수 있다.\n\n`is_favorite`, `tasted_at`은 로그인하지 않으면 `null`이다. 없는 국가 코드는 404 `country_not_found`.

마이그레이션 `0007_products_country_name`이 이름순 목록용 인덱스 `(country, name, id) WHERE is_active`를 추가한다.
