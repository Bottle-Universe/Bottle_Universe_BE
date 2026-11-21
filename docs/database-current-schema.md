# 현재 구현된 데이터베이스 ERD와 컬럼 설명

- 기준: 2026-11-21, `0005_export_dataset`.
- 업무 테이블 9개 + 검색 집계 뷰 1개 + Alembic 관리 테이블 1개. `0005`에서 `external_reviews` 테이블, `products` 컬럼 7개, `flavor_observations.external_review_id`를 추가하고 향미 항목 컬럼 이름을 바꿨다.
- 목표 17개 테이블의 전체 설계와 다르다. 향미 모델·3D 좌표 저장, 개인 기록(스캔 이력·보관함), 커뮤니티·친구는 아직 미구현.
- 리뷰 정책·API는 [리뷰·향미 집계 명세](reviews-flavor-api.md)를 따른다.
- PK: 기본키, FK: 외래키, UK: 고유값. NULL은 정보 없음/미발생 상태를 허용한다.
- `social_accounts(provider, provider_subject)`와 `product_sources(source_name, source_key)`는 두 컬럼 조합이 고유하다.
- `refresh_sessions.replaced_by_id`는 현재 FK가 아니다. 회원-상품 연결은 `product_reviews`(사용자·상품당 1행)뿐이다.
- `product_term_stats`는 저장된 집계 결과이며 상품 FK는 없다.
- 시간 컬럼의 TIMESTAMPTZ는 시간대 정보를 다루는 타입이다. 앱은 UTC 기준으로 저장/표시 변환한다.

## 현재 ERD

```mermaid
erDiagram
    direction LR
    users {
        varchar(36) id PK "NOT NULL"
        varchar(320) email UK "NULL 허용"
        varchar(255) password_hash "NULL 허용"
        varchar(100) display_name "NULL 허용"
        boolean is_email_verified "NOT NULL"
        boolean is_active "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
        varchar(20) nickname "NOT NULL"
        varchar(20) nickname_key UK "NOT NULL"
    }
    social_accounts {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        varchar(20) provider "NOT NULL"
        varchar(255) provider_subject "NOT NULL"
        varchar(320) email "NULL 허용"
        timestamptz created_at "NOT NULL"
    }
    email_verifications {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        varchar(64) token_hash UK "NOT NULL"
        timestamptz expires_at "NOT NULL"
        timestamptz used_at "NULL 허용"
    }
    refresh_sessions {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        varchar(64) token_hash UK "NOT NULL"
        timestamptz expires_at "NOT NULL"
        timestamptz revoked_at "NULL 허용"
        varchar(36) replaced_by_id "NULL 허용"
        timestamptz created_at "NOT NULL"
    }
    products {
        text id PK "NOT NULL"
        text name "NOT NULL"
        text brand "NOT NULL"
        varchar(20) category "NOT NULL"
        text variety "NOT NULL"
        numeric abv "numeric(5,2); NULL 허용"
        numeric price_usd "numeric(12,2); NULL 허용"
        numeric rating "numeric(8,3); NULL 허용"
        numeric rating_scale_max "numeric(8,3); NULL 허용"
        text country "NOT NULL"
        text region "NOT NULL"
        text description "NOT NULL"
        jsonb attributes "NOT NULL"
        text source "NOT NULL"
        text search_text "NOT NULL"
        text[] doc_tokens "NOT NULL"
        text[] search_tokens "NOT NULL"
        tsvector search_doc "NOT NULL"
        boolean is_active "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }
    product_sources {
        uuid id PK "NOT NULL"
        text product_id FK "NOT NULL"
        text source_name "NOT NULL"
        text source_key "NOT NULL"
        text source_url "NULL 허용"
        timestamptz fetched_at "NOT NULL"
        varchar(64) content_hash "NOT NULL"
        numeric confidence "numeric(5,4); NULL 허용"
        varchar(16) review_status "NOT NULL"
        jsonb attributes "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }
    product_reviews {
        uuid id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        text product_id FK "NOT NULL"
        varchar(8) review_type "NOT NULL"
        text body "NULL 허용"
        integer content_version "NOT NULL"
        varchar(16) analysis_status "NOT NULL"
        integer analysis_attempts "NOT NULL"
        text analysis_error_code "NULL 허용"
        timestamptz analysis_available_at "NULL 허용"
        timestamptz analyzed_at "NULL 허용"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }
    flavor_observations {
        uuid id PK "NOT NULL"
        text product_id FK "NOT NULL"
        varchar(20) source_type "NOT NULL"
        uuid review_id FK, UK "NULL 허용"
        text source_key "NULL 허용"
        smallint sweet "NULL 허용; 이하 15개 향미 항목 동일"
        smallint peat_smoky "NULL 허용"
        integer review_content_version "NULL 허용"
        text model_name "NULL 허용"
        text prompt_version "NULL 허용"
        varchar(64) input_hash "NULL 허용"
        jsonb evidence "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }
    product_term_stats {
        text token UK "NULL 허용"
        bigint document_frequency "NULL 허용"
        bigint corpus_size "NULL 허용"
    }
    alembic_version {
        varchar(32) version_num PK "NOT NULL"
    }
    users ||..o{ social_accounts : user_id
    users ||..o{ email_verifications : user_id
    users ||..o{ refresh_sessions : user_id
    products ||..o{ product_sources : product_id
    users ||..o{ product_reviews : user_id
    products ||..o{ product_reviews : product_id
    products ||..o{ flavor_observations : product_id
    product_reviews |o..o| flavor_observations : review_id
    %% product_term_stats is an aggregate; no foreign key connects it to products.
    %% replaced_by_id is currently not a foreign key.
```

## users — 회원

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `varchar(36)` | PK | 아니오 | 회원 고유 ID. UUID 형식의 문자열이며 회원 관련 테이블이 참조한다. |
| `email` | `varchar(320)` | UK | 예 | 로그인·연락용 이메일. 소셜 이메일 미제공 시 NULL 가능. |
| `password_hash` | `varchar(255)` | — | 예 | 이메일 로그인용 비밀번호의 Argon2 해시. 소셜 전용 계정은 NULL 가능. |
| `display_name` | `varchar(100)` | — | 예 | 표시 이름. 고유 닉네임과 별개의 선택 정보. |
| `is_email_verified` | `boolean` | — | 아니오 | 이메일 인증 완료 여부. |
| `is_active` | `boolean` | — | 아니오 | 계정 활성 여부. 비활성 계정의 인증·갱신·내 정보 조회를 제한한다. |
| `created_at` | `timestamptz` | — | 아니오 | 계정 생성 시각. |
| `updated_at` | `timestamptz` | — | 아니오 | 회원 정보 수정 시각. |
| `nickname` | `varchar(20)` | — | 아니오 | 가입 시 받는 서비스 닉네임. |
| `nickname_key` | `varchar(20)` | UK | 아니오 | 닉네임 중복 검사용 정규화 값. NFKC·공백 정리·casefold 기준으로 고유하다. |


## social_accounts — Google · Kakao 계정 연결

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `varchar(36)` | PK | 아니오 | 소셜 계정 연결 기록의 고유 ID. |
| `user_id` | `varchar(36)` | FK | 아니오 | 연결된 내부 회원 ID. users.id 참조. |
| `provider` | `varchar(20)` | — | 아니오 | 소셜 제공자. google 또는 kakao. |
| `provider_subject` | `varchar(255)` | — | 아니오 | 제공자가 발급한 사용자 식별자. 같은 이메일과 구분한다. |
| `email` | `varchar(320)` | — | 예 | 제공자로부터 받은 이메일의 저장 시점 값. NULL 가능. |
| `created_at` | `timestamptz` | — | 아니오 | 소셜 계정 연결 기록 생성 시각. |

- FK: `user_id` → `users(id)`, 삭제 규칙 `CASCADE`.

## email_verifications — 이메일 인증 토큰

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `varchar(36)` | PK | 아니오 | 이메일 인증 요청 기록의 고유 ID. |
| `user_id` | `varchar(36)` | FK | 아니오 | 인증 대상 회원 ID. users.id 참조. |
| `token_hash` | `varchar(64)` | UK | 아니오 | 메일로 보낸 인증 토큰의 SHA-256 해시. 토큰 원문은 저장하지 않는다. |
| `expires_at` | `timestamptz` | — | 아니오 | 인증 토큰의 만료 시각. 현재 발급 정책은 24시간. |
| `used_at` | `timestamptz` | — | 예 | 인증에 사용된 시각. NULL이면 아직 사용되지 않았음을 나타낸다. |

- FK: `user_id` → `users(id)`, 삭제 규칙 `CASCADE`.

## refresh_sessions — 갱신 토큰 세션

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `varchar(36)` | PK | 아니오 | 갱신 토큰 세션의 고유 ID. |
| `user_id` | `varchar(36)` | FK | 아니오 | 세션의 소유 회원. users.id 참조. |
| `token_hash` | `varchar(64)` | UK | 아니오 | Refresh Token의 SHA-256 해시. 원문을 저장하지 않는다. |
| `expires_at` | `timestamptz` | — | 아니오 | 현재 갱신 토큰 만료 시각. 현행 정책은 발급/갱신 후 30일. |
| `revoked_at` | `timestamptz` | — | 예 | 갱신·로그아웃 등으로 토큰을 폐기한 시각. NULL이면 미폐기 상태. |
| `replaced_by_id` | `varchar(36)` | — | 예 | 토큰 갱신으로 새로 만든 후속 refresh_sessions.id 값. 현재 물리 FK·고유 제약은 없다. |
| `created_at` | `timestamptz` | — | 아니오 | 이 토큰 세션이 생성된 시각. |

- FK: `user_id` → `users(id)`, 삭제 규칙 `CASCADE`.
- 한 로그인 전체의 family 관리, 재사용 감지와 절대 만료는 아직 후속 계획이다.

## products — 대표 상품 정보

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `text` | PK | 아니오 | CSV의 정상 상품 ID를 보존한다. 웹 상품은 안정적인 web_ 해시 ID를 사용한다. |
| `name` | `text` | — | 아니오 | 앱에 표시하고 검색에 사용하는 상품명. |
| `brand` | `text` | — | 아니오 | 브랜드/생산자 문자열. 통합 CSV에서는 기존 어댑터의 추출값을 사용한다. |
| `category` | `varchar(20)` | — | 아니오 | 지원 주종: 위스키, 와인, 맥주, 사케. |
| `variety` | `text` | — | 아니오 | 품종·스타일·세부 주종. 예: 싱글몰트 스카치, Pinot Gris, Ale. |
| `abv` | `numeric(5,2)` | — | 예 | 알코올 도수(%). 0~100, 소수 둘째 자리까지. 정보 없으면 NULL. |
| `price_usd` | `numeric(12,2)` | — | 예 | 원본 참고 가격(USD). 실시간 판매 가격이 아니며 미제공 시 NULL. |
| `rating` | `numeric(8,3)` | — | 예 | 외부 출처의 평점. 사용자 리뷰 평점과 구분한다. |
| `rating_scale_max` | `numeric(8,3)` | — | 예 | 외부 평점의 최대 척도. rating과 함께 저장하거나 둘 다 NULL. |
| `country` | `text` | — | 아니오 | 원산지 국가. |
| `region` | `text` | — | 아니오 | 원산지 지역. |
| `description` | `text` | — | 아니오 | 상품 설명. 통합 CSV는 설명을 우선하고 없으면 리뷰를 사용한다. |
| `attributes` | `jsonb` | — | 아니오 | 주종별 가변 속성 JSONB. 예: producer, age, vintage, cask, varietal. 일부는 이름·설명에서 추출한 값으로 검수가 필요하다. |
| `source` | `text` | — | 아니오 | 기존 API 응답에 사용하는 대표 출처 이름. |
| `search_text` | `text` | — | 아니오 | match_key/doc 토큰을 정규화해 합친 검색 문자열. |
| `doc_tokens` | `text[]` | — | 아니오 | 기존 Matcher의 문서 토큰 목록. 단어 빈도와 TF-IDF 계산 기준. |
| `search_tokens` | `text[]` | — | 아니오 | 이름 key와 문서 토큰의 중복 없는 합집합. 정확한 토큰 후보 검색에 사용한다. |
| `search_doc` | `tsvector` | — | 아니오 | PostgreSQL 전문검색용 tsvector. search_text 변경 시 DB trigger가 갱신한다. |
| `is_active` | `boolean` | — | 아니오 | 상품 검색·노출에 사용할 활성 상태. |
| `created_at` | `timestamptz` | — | 아니오 | 상품 생성 시각. |
| `updated_at` | `timestamptz` | — | 아니오 | 상품 저장 내용이 갱신된 시각. 동일 원본의 재적재는 쓰기를 건너뛴다. |

- price_usd/rating/rating_scale_max는 현재 통합 CSV에 해당 원본 컬럼이 없어 NULL로 적재했다. 검색 보조 컬럼은 importer/repository가 함께 관리한다.

## product_sources — 상품 출처 · 원본 · 검수

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `uuid` | PK | 아니오 | 출처 기록의 UUID 기본키. |
| `product_id` | `text` | FK | 아니오 | 이 출처가 설명하는 상품. products.id 참조. |
| `source_name` | `text` | — | 아니오 | CSV/provider 등 데이터 제공 출처 이름. |
| `source_key` | `text` | — | 아니오 | 해당 출처 안에서 사용하는 안정적인 상품 키. CSV에서는 원본 상품 ID. |
| `source_url` | `text` | — | 예 | 원본 웹 페이지 주소. CSV처럼 별도 URL이 없으면 NULL. |
| `fetched_at` | `timestamptz` | — | 아니오 | 이 출처 데이터를 수집·갱신한 시각. |
| `content_hash` | `varchar(64)` | — | 아니오 | 원본 내용의 SHA-256 해시. 동일 내용 재적재를 판별한다. |
| `confidence` | `numeric(5,4)` | — | 예 | 제공자가 보고한 신뢰도(0~1). 사람의 사실 검증 완료를 뜻하지 않는다. |
| `review_status` | `varchar(16)` | — | 아니오 | 검수 상태: unreviewed / approved / rejected. 단순 적재 시 unreviewed. |
| `attributes` | `jsonb` | — | 아니오 | 출처별 원본 내용 JSONB. CSV의 리뷰·주종_원문 등을 보존한다. |
| `created_at` | `timestamptz` | — | 아니오 | 출처 기록 생성 시각. |
| `updated_at` | `timestamptz` | — | 아니오 | 출처 기록 수정 시각. |

- FK: `product_id` → `products(id)`, 삭제 규칙 `CASCADE`.

## product_reviews — 사용자 리뷰

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `uuid` | PK | 아니오 | 리뷰 ID. |
| `user_id` | `varchar(36)` | FK | 아니오 | 작성자. users.id 참조, 회원 삭제 시 CASCADE. |
| `product_id` | `text` | FK | 아니오 | 리뷰 상품. products.id 참조, 리뷰가 있으면 상품 삭제 RESTRICT. |
| `review_type` | `varchar(8)` | — | 아니오 | short(슬라이더) / long(본문). |
| `body` | `text` | — | 예 | 긴 리뷰 본문. 짧은 리뷰는 NULL. |
| `content_version` | `integer` | — | 아니오 | 본문·작성 방식이 바뀔 때마다 증가. 늦은 분석 결과 차단용. |
| `analysis_status` | `varchar(16)` | — | 아니오 | not_required / pending / processing / succeeded / no_flavor / failed. |
| `analysis_attempts` | `integer` | — | 아니오 | 긴 리뷰 분석 시도 수. |
| `analysis_error_code` | `text` | — | 예 | 마지막 분석 실패 코드. |
| `analysis_available_at` | `timestamptz` | — | 예 | 분석 작업자가 가져갈 수 있는 시각(대기·임대 만료·재시도 예정). NULL이면 자동 처리 대상 아님. |
| `analyzed_at` | `timestamptz` | — | 예 | 분석 완료 시각. |
| `created_at` | `timestamptz` | — | 아니오 | 작성 시각. |
| `updated_at` | `timestamptz` | — | 아니오 | 수정 시각. |

- `UNIQUE(user_id, product_id)`: 사용자당 상품 리뷰 1개. `UNIQUE(id, product_id)`: 평가 행의 복합 FK 대상.
- CHECK: 짧은 리뷰는 본문 NULL·`not_required`, 긴 리뷰는 공백 아닌 본문·분석 상태 필수.

## flavor_observations — 향미 평가(집계 단위)

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `uuid` | PK | 아니오 | 평가 ID. |
| `product_id` | `text` | FK | 아니오 | 평가 대상 상품. products.id 참조, CASCADE. |
| `source_type` | `varchar(20)` | — | 아니오 | short_review / long_review_llm / product_ai. 모두 가중치 1. |
| `review_id` | `uuid` | FK, UK | 예 | 리뷰 기반 평가의 리뷰. (review_id, product_id) → product_reviews(id, product_id), CASCADE. |
| `source_key` | `text` | — | 예 | 상품 AI 평가 식별자. product_ai만 필수. |
| `sweet` ~ `peat_smoky` | `smallint` ×15 | — | 예 | `flavor/axes.py` 순서의 15개 항목, 0~10. NULL은 평가하지 않음. |
| `review_content_version` | `integer` | — | 예 | 긴 리뷰 분석 시점의 content_version. |
| `model_name` | `text` | — | 예 | LLM 모델. LLM 출처는 필수. |
| `prompt_version` | `text` | — | 예 | 프롬프트 버전. LLM 출처는 필수. |
| `input_hash` | `varchar(64)` | — | 예 | 분석 입력의 SHA-256. |
| `evidence` | `jsonb` | — | 아니오 | 항목별 근거. 객체만 허용. |
| `created_at` | `timestamptz` | — | 아니오 | 생성 시각. |
| `updated_at` | `timestamptz` | — | 아니오 | 교체 시각. |

- 부분 UNIQUE `(product_id, source_key) WHERE source_type='product_ai'`. 인덱스 `(product_id, source_type)`.
- CHECK: 모든 항목이 NULL인 행 금지, 출처별 review_id/source_key/review_content_version 일치.
- 항목별 평균은 저장하지 않고 이 테이블의 SUM/COUNT로 계산한다.

## external_reviews — 외부 리뷰 원문 (0005)

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `id` | `text` | PK | 아니오 | 내보낸 데이터셋의 review_id. |
| `product_id` | `text` | FK | 아니오 | 상품. products.id 참조, CASCADE. |
| `source` | `text` | — | 아니오 | 원 사이트(connosr, whisky_advocate, wine_enthusiast, vivino_winesensed 등). |
| `text_type` | `varchar(16)` | — | 아니오 | expert_review(→ product_ai 점수) / user_review(→ external_review 점수, 사용자 리뷰 수에 포함). |
| `lang` | `varchar(8)` | — | 아니오 | 언어. 현재 전부 en. |
| `body` | `text` | — | 아니오 | 리뷰 원문. |
| `source_url` | `text` | — | 예 | 원문 주소. |
| `source_rating` | `numeric(6,2)` | — | 예 | 원 사이트 100점 평점(Connosr). 보관만 하고 화면·집계에 쓰지 않음. |
| `imported_at` | `timestamptz` | — | 아니오 | 적재 시각. |

`products`에 추가된 컬럼(0005): `name_orig`(원본 상품명), `style_orig`(스타일 원문, 한글 스타일은 `variety`), `vintage`(1800~2100), `wine_key`, `abv_estimated`(도수 추정 여부), `image_url`, `image_source`.

## product_term_stats — 전역 검색 통계 · 집계 뷰

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `token` | `text` | UK | 예 | 정규화한 검색 단어. 빈 문자열 행은 corpus 전체 건수 보관용이다. |
| `document_frequency` | `bigint` | — | 예 | 활성 상품 중 해당 단어를 doc_tokens에 포함하는 상품 수. |
| `corpus_size` | `bigint` | — | 예 | token이 빈 문자열인 행에만 전체 활성 상품 수가 들어간다. 일반 단어 행은 NULL. |


## alembic_version — DB 변경 버전 · 관리용

| 컬럼 | 실제 DB 타입 | 키 | NULL 허용 | 설명 |
|---|---|---|---|---|
| `version_num` | `varchar(32)` | PK | 아니오 | 현재 적용된 Alembic revision. 현재 값은 0005_export_dataset. |
