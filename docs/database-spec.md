# Bottle Universe 데이터베이스 스펙 v0.1

- 작성일: 2026-10-06
- 문서 성격: **구현 기준으로 정한 목표 스펙**. 적용된 상품·출처 영역과 향후 인증 보강·향미·개인 기록·커뮤니티 계획을 구분한다.
- 적용 현황(2026-11-06): 인증 4개 + 상품·출처 2개 + 리뷰·향미 평가 2개와 검색 통계 materialized view 구현. 목표: 업무 테이블 17개 + 검색 통계 materialized view 1개. 상품 구현 기준과 검증 결과는 [실행 가이드](product-catalog.md)를 따른다.
- 앞선 [전체 구성 계획](database-design-plan.md)의 타입·정책 선택을 이 문서에서 구체화한다. 기존 인증·소셜 API 계약은 유지한다.
- [컬럼 포함 전체 Mermaid 원본](database-erd.mmd). 아래 관계도는 개요이며, 이어지는 테이블 명세가 SQL 타입·NULL·default·복합 제약의 기준이다.

## 1. 공통 스펙

| 항목 | 결정 |
|---|---|
| DBMS | PostgreSQL 16.x, UTF-8, DB session timezone UTC |
| DB/schema | 환경별 `bottle_universe` DB, 업무 schema `public` |
| 개발 연결 | 현재 localhost:5433. 컨테이너 내부 포트 5432. 운영 host/port는 환경 설정 |
| ORM/migration | SQLAlchemy 2.x + psycopg 3.x / Alembic |
| 기본 타입 | BOOLEAN, TEXT/VARCHAR, TIMESTAMPTZ, NUMERIC, JSONB |
| 상태값 | VARCHAR + CHECK. 초기에는 별도 PostgreSQL ENUM 타입을 사용하지 않음 |
| 기존 인증 PK | VARCHAR(36), canonical UUID v4 문자열 유지 |
| 신규 독립 PK | UUID, `gen_random_uuid()` default |
| 상품 PK | TEXT, 기존 정상 CSV ID 유지 |
| 복합 PK | 향미 결과·보관함·좋아요·친구·차단 관계 |
| 시간 | TIMESTAMPTZ 기본 정밀도 6. 저장/DB session UTC, 표시 시간대는 클라이언트 처리 |
| 평점 | 사용자 별점·만족도는 수집하지 않음. 사용자 향미 점수는 항목별 0~10 정수(NULL=평가 안 함). 외부 평점은 원본 값 + 최대 척도를 별도 보관 |
| 확장 | 향미 단계에서 `vector`; 이름 유사도 검색이 필요할 때 `pg_trgm` |
| 검색 | `simple` tsvector + GIN, 기존 별칭·오탈자 정규화. 전역 DF 통계 별도 집계 |
| 향미 | 원본 JSONB 15축, 결측 채움 VECTOR(15), 표시 좌표 VECTOR(3), 모델 버전 별도 관리 |
| 수정 시각 | updated_at default는 INSERT용. UPDATE는 공통 저장 경로가 명시적으로 갱신 |
| 신규 기능 | 해당 기능 단계에서 migration/API 추가. 설계된 17개를 한 번에 운영에 적용하지 않음 |

신규 UUID default에는 PostgreSQL 16의 내장 함수를 사용한다. [PostgreSQL UUID 함수](https://www.postgresql.org/docs/16/functions-uuid.html)

금액·평점은 정확한 십진 타입 NUMERIC을 사용한다. 정밀도를 넘는 입력이 DB에서 반올림될 수 있으므로 서비스/importer는 허용 소수 자릿수를 먼저 검증한다. [PostgreSQL 숫자 타입](https://www.postgresql.org/docs/16/datatype-numeric.html)

### 인증 정책의 설계 기본값

- Access JWT: 900초(15분). JWT 원문을 DB에 저장하지 않는다.
- Refresh: 발급/갱신 후 30일 미사용 만료, 최초 로그인부터 최대 90일 절대 만료.
- refresh 90일 절대 만료는 **이번 목표 스펙에서 선택한 기본값**이다. 현행 코드에는 아직 없으며 표준이 정한 기간도 아니다. 구현 시 설정으로 변경 가능하게 한다.
- 이메일 인증: 24시간, 토큰 해시 저장, 일회성 소비. 재발송 시 이전 미사용 토큰 무효화.

## 2. 전체 관계도

`||`: 정확히 하나, `|o`/`o|`: 없거나 하나, `o{`: 0개 이상. PK는 기본키, FK는 외래키, UK는 단일 고유키다. 복합 UNIQUE는 여러 컬럼 전체 조합에 적용되므로 개별 컬럼에 UK로 표시하지 않는다. 실선은 FK가 자식 PK를 구성하는 관계, 점선은 비식별 관계다. [Mermaid ERD 표기](https://mermaid.js.org/syntax/entityRelationshipDiagram.html)

파랑은 구현된 인증·상품·리뷰 테이블, 주황은 향후 family/FK를 보강할 refresh_sessions, 초록은 아직 구현하지 않은 신규 테이블이다. 색상은 테이블의 존재 상태를 구분하며 목표 CHECK/default까지 이미 적용됐다는 뜻은 아니다.

```mermaid
erDiagram
    direction LR
    users ||..o{ social_accounts : social_owner
    users ||..o{ email_verifications : verification_owner
    users ||..o{ refresh_session_families : family_owner
    users ||..o{ refresh_sessions : token_owner
    refresh_session_families ||..o{ refresh_sessions : family_member
    refresh_sessions |o..o| refresh_sessions : predecessor
    products ||..o{ product_sources : source_product
    products ||--o{ product_flavors : flavor_product
    flavor_models ||--o{ product_flavors : flavor_model
    users ||..o{ scan_histories : scan_owner
    products |o..o{ scan_histories : matched_product
    flavor_models |o..o{ scan_histories : scan_flavor_model
    users ||--o{ user_products : collection_owner
    products ||--o{ user_products : collected_product
    users ||..o{ product_reviews : review_author
    products ||..o{ product_reviews : reviewed_product
    products ||..o{ flavor_observations : observed_product
    product_reviews |o..o| flavor_observations : review_observation
    users |o..o{ posts : post_author
    products |o..o{ posts : post_product
    posts ||..o{ comments : comment_post
    users |o..o{ comments : comment_author
    users ||--o{ post_likes : like_owner
    posts ||--o{ post_likes : liked_post
    users ||--o{ friend_connections : friend_low
    users ||--o{ friend_connections : friend_high
    users ||..o{ friend_connections : friend_requester
    users ||--o{ user_blocks : blocker
    users ||--o{ user_blocks : blocked_user

    classDef existing fill:#eff6ff,stroke:#3b82f6,color:#172554
    classDef extended fill:#fff7ed,stroke:#f59e0b,color:#431407
    classDef planned fill:#ecfdf5,stroke:#10b981,color:#052e16
    class users,social_accounts,email_verifications,products,product_sources,product_reviews,flavor_observations,scan_histories,user_products existing
    class refresh_sessions extended
    class refresh_session_families,flavor_models,product_flavors,posts,comments,post_likes,friend_connections,user_blocks planned
```

## 3. 테이블 상세

NULL의 `아니오`는 NOT NULL이다. 표의 default와 신규 CHECK/FK는 목표 스펙이며 기존 DB에 이미 적용된 것으로 해석하지 않는다.

### 3.1. `users`

- 상태: 기존 · 제약/default 보강
- 용도: 회원의 기준 데이터

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | 아니오 | `앱 UUID v4 문자열` | 기존 회원 ID 유지 |
| `email` | `VARCHAR(320)` | UK | 예 | — | 정규화한 이메일; 소셜 미제공 시 NULL |
| `password_hash` | `VARCHAR(255)` | — | 예 | — | Argon2 해시; 소셜 전용 회원은 NULL |
| `display_name` | `VARCHAR(100)` | — | 예 | — | 표시 이름 |
| `nickname` | `VARCHAR(20)` | — | 아니오 | — | 표시용 고유 닉네임 |
| `nickname_key` | `VARCHAR(20)` | UK | 아니오 | — | NFKC + trim + casefold 키 |
| `is_email_verified` | `BOOLEAN` | — | 아니오 | `FALSE` | 이메일 인증 상태 |
| `is_active` | `BOOLEAN` | — | 아니오 | `TRUE` | 로그인·쓰기 가능 상태 |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (email)`
- `UNIQUE (nickname_key)`
- `CHECK (id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')`
- `CHECK (nickname ~ '^[A-Za-z0-9가-힣_]{2,20}$')`
- `CHECK (char_length(nickname_key) BETWEEN 2 AND 20)`

추가 인덱스:

- `닉네임 중복·정확 검색은 nickname_key UNIQUE 인덱스 사용`

업무 규칙:

- 이메일 UNIQUE는 NULL 여러 개를 허용한다. 닉네임 정규화 결과의 일치 여부는 애플리케이션에서 검증한다.
- id는 현재 API/DB와 호환되는 소문자 UUID 문자열이다. 회원 관계는 닉네임 대신 이 ID를 참조한다.

### 3.2. `social_accounts`

- 상태: 기존 · 제약/default 보강
- 용도: Google·Kakao 계정과 회원 연결

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | 아니오 | `앱 UUID v4 문자열` | — |
| `user_id` | `VARCHAR(36)` | FK | 아니오 | — | — |
| `provider` | `VARCHAR(20)` | — | 아니오 | — | google 또는 kakao |
| `provider_subject` | `VARCHAR(255)` | — | 아니오 | — | provider가 발급한 불변 사용자 ID |
| `email` | `VARCHAR(320)` | — | 예 | — | provider 이메일 snapshot |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (provider, provider_subject)`
- `CHECK (provider IN ('google','kakao'))`
- `CHECK (btrim(provider_subject) <> '')`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`

추가 인덱스:

- `(user_id)`

업무 규칙:

- (provider, provider_subject)가 복합 UNIQUE다. provider 또는 subject 각각이 UNIQUE라는 뜻은 아니다.
- provider 이메일 단독으로 새 연결을 허용하지 않고 기존 verified-email 업무 규칙을 유지한다.

### 3.3. `email_verifications`

- 상태: 기존 · 제약 보강
- 용도: 이메일 인증용 일회성 토큰

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | 아니오 | `앱 UUID v4 문자열` | — |
| `user_id` | `VARCHAR(36)` | FK | 아니오 | — | — |
| `token_hash` | `VARCHAR(64)` | UK | 아니오 | — | SHA-256 hex; 토큰 원문 미보관 |
| `expires_at` | `TIMESTAMPTZ` | — | 아니오 | — | 발급 시각 + 24시간 |
| `used_at` | `TIMESTAMPTZ` | — | 예 | — | 사용 또는 재발급 시 무효화 시각 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (token_hash)`
- `CHECK (token_hash ~ '^[0-9a-f]{64}$')`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`

추가 인덱스:

- `(user_id)`
- `(expires_at)`

업무 규칙:

- 재발급과 인증 소비는 회원 행을 먼저 잠그고 토큰을 재검사해 직렬화한다. 동시에 두 번 사용될 수 없도록 하나의 트랜잭션에서 반영한다.

### 3.4. `refresh_session_families`

- 상태: 신규
- 용도: 로그인 한 번에서 이어지는 refresh 교체 체인

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `user_id` | `VARCHAR(36)` | FK | 아니오 | — | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `absolute_expires_at` | `TIMESTAMPTZ` | — | 아니오 | — | 최초 발급 + 설계 기본값 90일 |
| `revoked_at` | `TIMESTAMPTZ` | — | 예 | — | family 전체 폐기 시각 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (id, user_id)`
- `CHECK (absolute_expires_at > created_at)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`

추가 인덱스:

- `(user_id, created_at DESC, id DESC)`
- `(absolute_expires_at)`

업무 규칙:

- UNIQUE(id,user_id)는 refresh_sessions의 복합 FK로 family와 회원의 일치를 강제하기 위한 참조 키다.
- 90일은 이 설계안의 기본 정책이다. 현재 코드에 적용된 값이나 표준 권고가 아니며 구현 시 환경 설정으로 조절한다.

### 3.5. `refresh_sessions`

- 상태: 기존 · family/자기참조 보강
- 용도: 개별 refresh 토큰의 만료·교체·폐기 기록

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | 아니오 | `앱 UUID v4 문자열` | — |
| `user_id` | `VARCHAR(36)` | FK | 아니오 | — | — |
| `family_id` | `UUID` | FK | 아니오 | — | 추가 컬럼; 기존 체인 backfill 후 NOT NULL |
| `token_hash` | `VARCHAR(64)` | UK | 아니오 | — | SHA-256 hex |
| `expires_at` | `TIMESTAMPTZ` | — | 아니오 | — | min(발급 + 30일, family 절대 만료) |
| `revoked_at` | `TIMESTAMPTZ` | — | 예 | — | — |
| `replaced_by_id` | `VARCHAR(36)` | FK, UK | 예 | — | 교체 후속 토큰; 같은 family만 참조 |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (token_hash)`
- `UNIQUE (replaced_by_id)`
- `UNIQUE (family_id, id)`
- `CHECK (token_hash ~ '^[0-9a-f]{64}$')`
- `CHECK (expires_at > created_at)`
- `CHECK (replaced_by_id IS NULL OR replaced_by_id <> id)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (family_id,user_id) REFERENCES refresh_session_families(id,user_id) ON DELETE CASCADE`
- `FOREIGN KEY (family_id,replaced_by_id) REFERENCES refresh_sessions(family_id,id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED`

추가 인덱스:

- `(user_id)`
- `(expires_at)`

업무 규칙:

- replaced_by_id 단일 UNIQUE에 의해 한 후속 토큰에 둘 이상의 이전 토큰이 연결되지 않는다. NULL은 여러 개 허용한다.
- 복합 자기참조 FK는 DEFERRABLE INITIALLY DEFERRED로 설정한다. 같은 트랜잭션의 교체 연결과 family 전체 삭제를 지원한다.
- family 행을 먼저 SELECT FOR UPDATE하고 사용자·family·토큰 상태를 다시 검사한다. 폐기 토큰 재사용은 family 전체 폐기로 처리한다.
- 토큰 만료가 family 절대 만료를 넘지 않는 규칙은 잠금 아래 서비스에서 검증한다. 다른 행을 참조하는 CHECK로 표현하지 않는다.

### 3.6. `products`

- 상태: 2026-11-01 구현 (`0002_products`)
- 용도: 대표 상품 정보와 검색용 파생 데이터

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `TEXT` | PK | 아니오 | — | 정상 CSV ID 보존; 신규 웹 상품은 별도 ID namespace |
| `name` | `TEXT` | — | 아니오 | — | 상품명 |
| `brand` | `TEXT` | — | 아니오 | `''` | — |
| `category` | `VARCHAR(20)` | — | 아니오 | — | 위스키/와인/맥주/사케; 기존 API 표기 유지 |
| `variety` | `TEXT` | — | 아니오 | `''` | — |
| `abv` | `NUMERIC(5,2)` | — | 예 | — | 도수 0~100 |
| `price_usd` | `NUMERIC(12,2)` | — | 예 | — | 원본 참고 가격; 실시간 판매가 아님 |
| `rating` | `NUMERIC(8,3)` | — | 예 | — | 외부 출처 평점 |
| `rating_scale_max` | `NUMERIC(8,3)` | — | 예 | — | 외부 평점의 최대값; rating과 함께 지정 |
| `country` | `TEXT` | — | 아니오 | `''` | — |
| `region` | `TEXT` | — | 아니오 | `''` | — |
| `description` | `TEXT` | — | 아니오 | `''` | — |
| `attributes` | `JSONB` | — | 아니오 | `'{}'::jsonb` | age/vintage/cask/producer 등 가변 속성 |
| `source` | `TEXT` | — | 아니오 | — | 현재 응답의 출처명 유지 |
| `search_text` | `TEXT` | — | 아니오 | `''` | 정규화된 match_key와 문서 문자열 |
| `doc_tokens` | `TEXT[]` | — | 아니오 | `'{}'::text[]` | 현재 doc_text의 토큰; 전역 DF 집계에 사용 |
| `search_tokens` | `TEXT[]` | — | 아니오 | `'{}'::text[]` | Python의 key/doc 토큰 합집합, 정확한 OR 후보 생성용 |
| `search_doc` | `TSVECTOR` | — | 아니오 | — | simple 설정 + 정규화한 OR 검색용 문서 |
| `is_active` | `BOOLEAN` | — | 아니오 | `TRUE` | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |

제약:

- `PRIMARY KEY (id)`
- `CHECK (btrim(id) <> '' AND btrim(name) <> '' AND btrim(source) <> '')`
- `CHECK (category IN ('위스키','와인','맥주','사케'))`
- `CHECK (abv IS NULL OR abv BETWEEN 0 AND 100)`
- `CHECK (price_usd IS NULL OR (price_usd >= 0 AND price_usd < 'Infinity'::numeric))`
- `CHECK ((rating IS NULL) = (rating_scale_max IS NULL))`
- `CHECK (rating IS NULL OR (rating >= 0 AND rating_scale_max > 0 AND rating_scale_max < 'Infinity'::numeric AND rating <= rating_scale_max))`
- `CHECK (jsonb_typeof(attributes) = 'object')`
- `CHECK (array_position(doc_tokens, NULL) IS NULL AND array_position(search_tokens, NULL) IS NULL)`

추가 인덱스:

- `GIN(search_doc)`
- `GIN(search_tokens)`
- `(category, id) WHERE is_active`
- `(country, id) WHERE is_active`

업무 규칙:

- 출처 컬럼은 실제 CSV 문자열 길이를 확인해 TEXT로 확장했다. 평점 척도를 알 수 없는 원본 값은 product_sources.attributes에 남기고 대표 rating/scale은 NULL로 둔다. 사용자 5점 리뷰와 혼합하지 않는다.
- 영문 주종은 적재 시 위 4개 API 표기로 매핑한다. 빈 값·미지원 주종은 격리 보고하고 임의 분류하지 않는다.
- 이름·설명·속성을 바꾸면 search_text/doc_tokens/search_doc도 같은 트랜잭션에서 갱신한다.
- NUMERIC은 CHECK의 유한 범위로 NaN/Infinity를 거절한다. importer에서도 범위 초과·과도한 소수 자릿수를 검증해 조용히 반올림/절삭하지 않는다.

### 3.7. `product_sources`

- 상태: 2026-11-01 구현 (`0002_products`)
- 용도: 상품 출처와 수집·검수 metadata

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `product_id` | `TEXT` | FK | 아니오 | — | — |
| `source_name` | `TEXT` | — | 아니오 | — | 데이터셋/provider 이름 |
| `source_key` | `TEXT` | — | 아니오 | — | 출처 안의 안정적인 ID 또는 정규화 URL hash |
| `source_url` | `TEXT` | — | 예 | — | 외부 출처 URL; CSV는 NULL 가능 |
| `fetched_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | — |
| `content_hash` | `VARCHAR(64)` | — | 아니오 | — | 정규화한 보관 데이터의 SHA-256 |
| `confidence` | `NUMERIC(5,4)` | — | 예 | — | 0~1; provider 신뢰도와 사실 검증 구분 |
| `review_status` | `VARCHAR(16)` | — | 아니오 | `'unreviewed'` | unreviewed/approved/rejected |
| `attributes` | `JSONB` | — | 아니오 | `'{}'::jsonb` | 필요한 원본 값과 평점 척도만 보관 |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (source_name, source_key)`
- `CHECK (btrim(source_name) <> '' AND btrim(source_key) <> '')`
- `CHECK (content_hash ~ '^[0-9a-f]{64}$')`
- `CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1)`
- `CHECK (review_status IN ('unreviewed','approved','rejected'))`
- `CHECK (jsonb_typeof(attributes) = 'object')`
- `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE`

추가 인덱스:

- `(product_id)`
- `(review_status, fetched_at DESC, id DESC)`

업무 규칙:

- 같은 출처 key는 upsert한다. 상품 이름만으로 다른 상품을 자동 병합하지 않는다.
- AI 결과는 기본 unreviewed다. approved 대표 데이터를 바꾸는 우선순위는 수집 서비스에서 적용한다.

### 3.8. `flavor_models`

- 상태: 신규
- 용도: 향미 변환 모델과 버전

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `version` | `VARCHAR(64)` | UK | 아니오 | — | — |
| `axis_schema_version` | `VARCHAR(32)` | — | 아니오 | — | 축 순서와 의미의 버전 |
| `vectorizer_version` | `VARCHAR(64)` | — | 아니오 | — | — |
| `normalization_version` | `VARCHAR(32)` | — | 아니오 | — | — |
| `baseline_version` | `VARCHAR(32)` | — | 아니오 | — | — |
| `reducer_type` | `VARCHAR(8)` | — | 아니오 | — | umap 또는 pca |
| `seed` | `INTEGER` | — | 아니오 | `42` | — |
| `parameters` | `JSONB` | — | 아니오 | `'{}'::jsonb` | fill/scaling/cube와 reducer 설정 |
| `artifact_uri` | `TEXT` | — | 예 | — | building 동안만 NULL 허용 |
| `artifact_checksum` | `VARCHAR(64)` | — | 예 | — | — |
| `status` | `VARCHAR(16)` | — | 아니오 | `'building'` | building/ready/active/retired |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `activated_at` | `TIMESTAMPTZ` | — | 예 | — | — |

제약:

- `PRIMARY KEY (id)`
- `UNIQUE (version)`
- `CHECK (btrim(version) <> '')`
- `CHECK (reducer_type IN ('umap','pca'))`
- `CHECK (status IN ('building','ready','active','retired'))`
- `CHECK (jsonb_typeof(parameters) = 'object')`
- `CHECK (artifact_checksum IS NULL OR artifact_checksum ~ '^[0-9a-f]{64}$')`
- `CHECK (status = 'building' OR (artifact_uri IS NOT NULL AND btrim(artifact_uri) <> '' AND artifact_checksum IS NOT NULL))`
- `CHECK (status <> 'active' OR activated_at IS NOT NULL)`

추가 인덱스:

- `UNIQUE(status) WHERE status = 'active'`

업무 규칙:

- active 모델 최대 1개. 기존 모델 retire와 새 모델 active 변경은 하나의 트랜잭션에서 수행한다.
- 15축 순서·결측 baseline·스케일링·코퍼스 기준은 immutable 버전에 포함한다. 기존 버전 결과를 덮어쓰지 않는다.

### 3.9. `product_flavors`

- 상태: 신규
- 용도: 상품별 모델 버전의 향미 점수와 좌표

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `product_id` | `TEXT` | PK, FK | 아니오 | — | — |
| `model_id` | `UUID` | PK, FK | 아니오 | — | — |
| `scores` | `JSONB` | — | 아니오 | — | 정확히 15축; 각 값은 정수 0~10 또는 null |
| `flavor_vector` | `VECTOR(15)` | — | 아니오 | — | baseline으로 결측을 채운 15차원 값 |
| `coordinates` | `VECTOR(3)` | — | 아니오 | — | 같은 모델에서 계산한 화면 좌표 |
| `known_axis_count` | `SMALLINT` | — | 아니오 | — | 실제 알려진 축 개수 0~15 |
| `coverage` | `NUMERIC(5,4)` | — | 아니오 | `GENERATED STORED` | known_axis_count / 15.0에서 생성 |
| `input_hash` | `VARCHAR(64)` | — | 아니오 | — | 입력 텍스트/전처리 조건 SHA-256 |
| `computed_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | — |

제약:

- `PRIMARY KEY (product_id, model_id)`
- `CHECK (jsonb_typeof(scores) = 'object')`
- `CHECK (known_axis_count BETWEEN 0 AND 15)`
- `CHECK (input_hash ~ '^[0-9a-f]{64}$')`
- `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE`
- `FOREIGN KEY (model_id) REFERENCES flavor_models(id) ON DELETE RESTRICT`

추가 인덱스:

- `(model_id, product_id)`

업무 규칙:

- coverage 생성식은 (known_axis_count::numeric / 15)::numeric(5,4). 별도로 입력하지 않는다.
- 15개 키의 정확한 집합, 값의 정수 범위, known_axis_count와 벡터/좌표의 일치는 계산 서비스에서 검증하고 같은 행으로 저장한다.
- 결과 행이 없으면 미계산 상태다. NULL 점수를 0점으로 원본에 덮어쓰지 않는다. coverage=0 결과는 추천 기준에서 제외한다.
- 근사 벡터 인덱스는 최초 스펙에 고정하지 않는다. exact 검색을 기준으로 거리·recall·p95를 측정한 뒤 migration으로 추가한다.

### 3.10. `scan_histories`

- 상태: 구현(`0006_personal_records`). `flavor_model_id`와 그 FK·인덱스는 `flavor_models` 구현 때 추가한다.
- 용도: 로그인 회원의 스캔 결과 이력

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `user_id` | `VARCHAR(36)` | FK | 아니오 | — | — |
| `matched_product_id` | `TEXT` | FK | 예 | — | 확정 결과가 없으면 NULL |
| `result_status` | `VARCHAR(20)` | — | 아니오 | — | 기존 lookup의 5가지 상태 |
| `extraction` | `JSONB` | — | 아니오 | `'{}'::jsonb` | 정제한 라벨 추출 정보 |
| `candidates` | `JSONB` | — | 아니오 | `'[]'::jsonb` | 최대 10개 후보 ID·점수 snapshot |
| `match_score` | `NUMERIC(12,6)` | — | 예 | — | 매칭 점수; 0~1 확률로 제한하지 않음 |
| `extraction_confidence` | `NUMERIC(5,4)` | — | 예 | — | 추출 confidence 0~1 |
| `flavor_model_id` | `UUID` | FK | 예 | — | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |

제약:

- `PRIMARY KEY (id)`
- `CHECK (result_status IN ('HIT','AMBIGUOUS','LOW_CONFIDENCE','ENRICHED','MISS'))`
- `CHECK (jsonb_typeof(extraction) = 'object')`
- `CHECK (jsonb_typeof(candidates) = 'array' AND jsonb_array_length(candidates) <= 10)`
- `CHECK (match_score IS NULL OR (match_score >= 0 AND match_score < 1000000))`
- `CHECK (extraction_confidence IS NULL OR extraction_confidence BETWEEN 0 AND 1)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (matched_product_id) REFERENCES products(id) ON DELETE RESTRICT`
- `FOREIGN KEY (flavor_model_id) REFERENCES flavor_models(id) ON DELETE RESTRICT`

추가 인덱스:

- `(user_id, created_at DESC, id DESC)`
- `(matched_product_id)`
- `(flavor_model_id)`

업무 규칙:

- 후보 snapshot은 당시 진단 정보이므로 candidates 안의 ID는 FK가 아니다. 확정 상품 관계만 matched_product_id FK로 저장한다.
- 서버가 확정한 HIT/ENRICHED 결과를 연결한다. 다른 상태는 사용자 확인 기능을 별도 설계하기 전에는 matched_product_id를 NULL로 둔다.
- raw image/base64/AI 응답 전체는 저장하지 않는다. 익명 스캔에는 이력 행을 생성하지 않는다.

### 3.11. `user_products`

- 상태: 구현(`0006_personal_records`). 마셔 본 목록용 부분 인덱스 `(user_id, tasted_at DESC, product_id) WHERE tasted_at IS NOT NULL`을 추가했다.
- 용도: 관심 상품과 마셔 본 상품 관계

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `user_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | — |
| `product_id` | `TEXT` | PK, FK | 아니오 | — | — |
| `is_favorite` | `BOOLEAN` | — | 아니오 | `FALSE` | — |
| `tasted_at` | `TIMESTAMPTZ` | — | 예 | — | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |

제약:

- `PRIMARY KEY (user_id, product_id)`
- `CHECK (is_favorite OR tasted_at IS NOT NULL)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT`

추가 인덱스:

- `(user_id, updated_at DESC, product_id)`
- `(product_id)`

업무 규칙:

- 관심과 마셔 봄은 독립 상태다. 둘 다 해제하면 관계 행을 제거한다. 최초 관심 표시만으로 마셔 봄을 기록하지 않는다.

### 3.12. `product_reviews` · `flavor_observations`

- 상태: **구현됨** (`0003_reviews` 2026-11-06, 분석 대기열 `0004_review_analysis_queue` 2026-11-07). 별점·만족도는 수집하지 않는다(과거 0.5~5.0 평점 제안 폐기).
- 상세 컬럼·제약·API는 [리뷰·향미 집계 명세](reviews-flavor-api.md)를 기준으로 한다.

요약:

- `product_reviews`: 사용자·상품당 1행(`UNIQUE(user_id, product_id)`). `review_type`은 `short`(슬라이더) 또는 `long`(본문). 긴 리뷰는 `content_version`·`analysis_status`로 비동기 분석 상태를 관리한다. `user_id` CASCADE, `product_id` RESTRICT.
- `flavor_observations`: 집계에 들어가는 평가 1건 = 1행. 출처 `short_review`/`long_review_llm`/`product_ai`, 15개 항목 nullable SMALLINT(0~10). 리뷰당 1행(`UNIQUE(review_id)`), 상품 AI 평가는 `(product_id, source_key)`당 1행. LLM 출처는 `model_name`·`prompt_version` 필수.
- 항목별 평균은 저장하지 않고 `SUM/COUNT`로 조회 때 계산한다. 세 출처 모두 가중치 1, NULL 제외.

### 3.13. `posts`

- 상태: 신규
- 용도: 공개 커뮤니티 게시글

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `author_id` | `VARCHAR(36)` | FK | 예 | — | 회원 hard delete 후 NULL로 익명화 |
| `product_id` | `TEXT` | FK | 예 | — | 상품 없는 일반 게시글 허용 |
| `title` | `VARCHAR(200)` | — | 아니오 | — | 1~200자 |
| `body` | `TEXT` | — | 아니오 | — | 1~10,000자 |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |
| `deleted_at` | `TIMESTAMPTZ` | — | 예 | — | — |

제약:

- `PRIMARY KEY (id)`
- `CHECK (char_length(btrim(title)) BETWEEN 1 AND 200)`
- `CHECK (char_length(btrim(body)) BETWEEN 1 AND 10000)`
- `FOREIGN KEY (author_id) REFERENCES users(id) ON DELETE SET NULL`
- `FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE RESTRICT`

추가 인덱스:

- `(created_at DESC, id DESC) WHERE deleted_at IS NULL`
- `(author_id, created_at DESC, id DESC)`
- `(product_id, created_at DESC, id DESC)`

업무 규칙:

- 쓰기/수정은 활성 회원 본인만 허용한다. author_id의 NULL 허용은 탈퇴 데이터 처리용이며 익명 작성 허용을 뜻하지 않는다.
- 초기 공개 게시판 기준이다. 친구 전용·비공개 게시글을 추가할 때 visibility 규격과 조회 권한을 별도 migration/API 계약으로 추가한다.
- soft delete는 목록에서 제외한다. 실제 내용을 제거할 때는 삭제 안내 문자열로 치환해 공백 금지 제약과 함께 처리한다.

### 3.14. `comments`

- 상태: 신규
- 용도: 게시글의 평면 댓글

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `id` | `UUID` | PK | 아니오 | `gen_random_uuid()` | — |
| `post_id` | `UUID` | FK | 아니오 | — | — |
| `author_id` | `VARCHAR(36)` | FK | 예 | — | — |
| `body` | `TEXT` | — | 아니오 | — | 1~2,000자 |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `updated_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 수정 시각; UPDATE 때 애플리케이션에서 갱신 |
| `deleted_at` | `TIMESTAMPTZ` | — | 예 | — | — |

제약:

- `PRIMARY KEY (id)`
- `CHECK (char_length(btrim(body)) BETWEEN 1 AND 2000)`
- `FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE`
- `FOREIGN KEY (author_id) REFERENCES users(id) ON DELETE SET NULL`

추가 인덱스:

- `(post_id, created_at, id)`
- `(author_id)`

업무 규칙:

- 초기에는 평면 댓글만 지원한다. 삭제된 게시글에는 새 댓글을 작성할 수 없다. 기존 댓글도 게시글 상태와 함께 조회한다.

### 3.15. `post_likes`

- 상태: 신규
- 용도: 회원의 게시글 좋아요

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `user_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | — |
| `post_id` | `UUID` | PK, FK | 아니오 | — | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |

제약:

- `PRIMARY KEY (user_id, post_id)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE`

추가 인덱스:

- `(post_id)`

업무 규칙:

- 두 FK의 복합 PK로 중복 좋아요를 방지한다. 삭제되거나 접근할 수 없는 게시글에 좋아요를 추가하지 않는다.

### 3.16. `friend_connections`

- 상태: 신규
- 용도: 상호 친구 요청과 수락 상태

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `user_low_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | 정렬된 회원 ID의 작은 쪽 |
| `user_high_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | 정렬된 회원 ID의 큰 쪽 |
| `requested_by_id` | `VARCHAR(36)` | FK | 아니오 | — | 실제 요청자 |
| `status` | `VARCHAR(16)` | — | 아니오 | `'pending'` | pending 또는 accepted |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |
| `accepted_at` | `TIMESTAMPTZ` | — | 예 | — | — |

제약:

- `PRIMARY KEY (user_low_id, user_high_id)`
- `CHECK (user_low_id::uuid < user_high_id::uuid)`
- `CHECK (requested_by_id IN (user_low_id, user_high_id))`
- `CHECK (status IN ('pending','accepted'))`
- `CHECK ((status = 'pending' AND accepted_at IS NULL) OR (status = 'accepted' AND accepted_at IS NOT NULL))`
- `FOREIGN KEY (user_low_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (user_high_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (requested_by_id) REFERENCES users(id) ON DELETE CASCADE`

추가 인덱스:

- `(user_low_id, status, created_at DESC, user_high_id)`
- `(user_high_id, status, created_at DESC, user_low_id)`
- `(requested_by_id)`

업무 규칙:

- 소문자 canonical UUID ID를 UUID 순서로 정렬해 저장한다. 자기 요청과 A-B/B-A 중복을 DB에서도 막는다.
- 수신자만 수락할 수 있다. 거절·취소·해제는 관계 행을 삭제하고 재요청은 새 pending 행으로 생성한다.
- friend 쓰기와 차단 쓰기는 정렬된 pair를 기준으로 동일한 transaction advisory lock을 사용하고, 양방향 차단·활성 상태를 다시 검사한다.

### 3.17. `user_blocks`

- 상태: 신규
- 용도: 방향성을 갖는 회원 차단

| 컬럼 | SQL 타입 | 키 | NULL | default | 설명 |
|---|---|---|---|---|---|
| `blocker_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | — |
| `blocked_id` | `VARCHAR(36)` | PK, FK | 아니오 | — | — |
| `created_at` | `TIMESTAMPTZ` | — | 아니오 | `CURRENT_TIMESTAMP` | 생성 시각 |

제약:

- `PRIMARY KEY (blocker_id, blocked_id)`
- `CHECK (blocker_id <> blocked_id)`
- `FOREIGN KEY (blocker_id) REFERENCES users(id) ON DELETE CASCADE`
- `FOREIGN KEY (blocked_id) REFERENCES users(id) ON DELETE CASCADE`

추가 인덱스:

- `(blocked_id)`

업무 규칙:

- A가 B를 차단한 행과 B가 A를 차단한 행은 서로 다르다. 어느 방향의 차단이든 친구 요청/수락을 금지한다.
- 차단 행 생성과 기존 친구 관계 제거를 같은 pair 잠금·트랜잭션에서 처리한다.

## 4. 향미 축과 검색 통계 view

### 향미 축 v1

VECTOR(15)의 열 순서는 현재 `flavor/axes.py`와 동일하게 고정한다. JSONB scores는 아래 키를 모두 포함하며 미언급 축은 null이다. 버전 간 축 순서를 암묵적으로 섞지 않는다.

```text
sweet, acidity, umami, tannin, body,
carbonation, alcohol, finish, fruity, floral_herbal,
nutty_roasted, oak_vanilla, spicy, yeast_earthy, peat_smoky
```

### 검색 통계

`product_term_stats`는 18번째 업무 테이블이 아니라 재생성 가능한 materialized view다.

| 컬럼 | 타입 | 규칙 |
|---|---|---|
| `term` | TEXT | UNIQUE INDEX, NULL 불가 |
| `document_frequency` | BIGINT | active 상품 중 해당 doc_tokens 토큰을 포함한 상품 수 |

- 하나의 상품에서 같은 토큰이 여러 번 나와도 document_frequency는 한 번만 증가한다.
- 전체 상품 수 N은 active 상품 수를 사용한다. 기존 TF-IDF 공식을 유지하고 통계 버전/집계 시각을 서비스에서 추적한다.
- 최초 적재 후 REFRESH하고 데이터 반영 배치에서 갱신한다. 대량 변경 중에는 반영 시점·통계 시점 차이를 관측한다.
- 동시 REFRESH를 사용할 경우 `UNIQUE INDEX(term)`과 초기 채워진 view 상태를 먼저 갖춘다.
- FK와 Mermaid 관계에는 포함하지 않는다. 이 view는 products의 doc_tokens에서 파생된다.

## 5. 무결성과 동시성 적용 경계

| 규칙 | 적용 위치 |
|---|---|
| 회원·닉네임·provider 중복 | DB UNIQUE + 서비스 오류 변환 |
| FK·같은 family 회원/교체 연결 | DB FK + 복합 참조 제약 |
| nickname_key 정규화 일치 | 애플리케이션 normalize_nickname |
| refresh 1회 교체·재사용 감지 | family 행 잠금 → 상태 재검사 → 서비스 트랜잭션 |
| refresh 만료가 family 절대 만료 이하 | family 잠금 아래 서비스 계산/검증 |
| 이메일 인증 소비·재발송 경합 | 회원 행 잠금 → 토큰 상태 재검사 → 트랜잭션 |
| 향미 15축/known 수/벡터·좌표 일치 | 모델 버전에 따라 계산 서비스 검증, 한 행으로 저장 |
| 리뷰·좋아요·친구·차단 중복 | DB 복합 PK/UNIQUE |
| 자기 친구 요청·잘못된 요청자·수락 시각 | DB CHECK + 수신자 권한 검증 |
| 차단과 친구 요청/수락 경합 | 동일한 canonical pair advisory lock → 양방향 상태 재검사 |
| 작성자 본인 권한·삭제 게시글 접근 | 인증 서비스 및 resource 권한 검사 |
| 회원 비활성화와 새 쓰기 경합 | 회원 상태를 트랜잭션에서 재검사, 비활성화/세션 폐기와 일관된 잠금 순서 적용 |

CHECK가 다른 테이블 행을 검사한다고 가정하지 않는다. 차단·권한·모델 전환 같은 다중 행 업무 규칙은 서비스 트랜잭션에서 구현한다. 서비스 밖의 임의 DML은 허용하지 않는 운영 권한 구성을 전제로 한다.

## 6. 삭제 정책과 운영 조건

- 회원 비활성화 시 로그인을 차단하고 family를 폐기한다. 회원 hard delete 시 인증·개인 기록·리뷰·좋아요·친구·차단은 CASCADE, 게시글·댓글 작성자는 SET NULL이다.
- SET NULL만으로 본문 개인정보가 제거된 것은 아니다. 공개 콘텐츠 삭제/익명화 작업과 실제 보존 기간은 기능 공개 전에 확정한다.
- 상품은 is_active=false로 노출을 중단한다. 개인 기록·리뷰·게시글이 참조하는 상품의 hard delete는 RESTRICT한다. 상품 삭제가 가능한 경우만 출처·향미 행을 CASCADE한다.
- 게시글 soft delete는 댓글·좋아요의 FK CASCADE를 실행하지 않는다. 조회에 게시글 상태를 적용한다. hard delete는 댓글·좋아요를 CASCADE한다.
- 참조 중인 향미 모델은 RESTRICT한다. retired 모델과 토큰의 보존/청소는 별도 배치 정책으로 처리한다. 재사용 감지에 필요한 토큰 기록은 family 유효 기간 동안 유지한다.
- 앱에는 DML 권한, 단일 migration 작업에는 필요한 DDL/확장 권한을 부여한다. schema/backfill/import를 분리하고 인증 테이블을 상품 적재기로 수정하지 않는다.
- 개발/스테이징/운영 DB와 Secret을 분리한다. DB는 API 실행 환경에서 접근하도록 제한하고 백업의 별도 DB 복구를 검증한다.
- 초기 schema에는 별도 Redis, 메시지 큐, 파티셔닝, 근사 벡터 인덱스를 필수로 넣지 않는다. 부하와 기능 요구를 측정해 도입한다.

## 7. migration 적용 순서

| 순서 | 변경 | 검증 |
|---|---|---|
| 1 | products·product_sources·검색 view/인덱스 | 소형 fixture 재적재, CSV report, DB 조회 계약·검색 정확도 |
| 2 | 기존 인증 제약/default, refresh family/복합 FK | 기존 0001 데이터 검사·체인 backfill, 동시 refresh·인증 소비 |
| 3 | vector 확장, flavor_models·product_flavors | 15축 결측, 모델별 backfill, active 전환·롤백 |
| 4 | `0003_reviews`: product_reviews·flavor_observations (구현) / `0006_personal_records`: scan_histories·user_products (구현) | 회원별 접근, 중복·수치 제약, 삭제 동작, 집계 재계산 |
| 5 | friends/blocks·posts/comments/likes | 자기 요청, 역방향 중복, 차단 경합, 수락·작성 권한 |

빈 DB → head와 기존 인증 데이터 보유 DB → head를 실제 PostgreSQL에서 검증한다. 이미 적용된 `0001_auth`를 덮어쓰지 않으며 현재 사용자·세션을 임의로 삭제해 제약을 맞추지 않는다.

## 8. 컬럼 포함 전체 ERD

이 블록은 `database-erd.mmd`와 동일하다. 길이가 큰 전체 도표이므로 관계 개요는 §2, 정확한 NULL/default/복합 제약은 §3을 함께 확인한다.

```mermaid
erDiagram
    direction LR
    %% TARGET DB v0.1; existing auth tables are extended by future migrations

    users {
        varchar(36) id PK "NOT NULL; 기존 회원 ID 유지"
        varchar(320) email UK "NULL; 정규화한 이메일; 소셜 미제공 시 NULL"
        varchar(255) password_hash "NULL; Argon2 해시; 소셜 전용 회원은 NULL"
        varchar(100) display_name "NULL; 표시 이름"
        varchar(20) nickname "NOT NULL; 표시용 고유 닉네임"
        varchar(20) nickname_key UK "NOT NULL; NFKC + trim + casefold 키"
        boolean is_email_verified "NOT NULL; 이메일 인증 상태"
        boolean is_active "NOT NULL; 로그인·쓰기 가능 상태"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
    }

    social_accounts {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        varchar(20) provider "NOT NULL; google 또는 kakao"
        varchar(255) provider_subject "NOT NULL; provider가 발급한 불변 사용자 ID"
        varchar(320) email "NULL; provider 이메일 snapshot"
        timestamptz created_at "NOT NULL; 생성 시각"
    }

    email_verifications {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        varchar(64) token_hash UK "NOT NULL; SHA-256 hex; 토큰 원문 미보관"
        timestamptz expires_at "NOT NULL; 발급 시각 + 24시간"
        timestamptz used_at "NULL; 사용 또는 재발급 시 무효화 시각"
    }

    refresh_session_families {
        uuid id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz absolute_expires_at "NOT NULL; 최초 발급 + 설계 기본값 90일"
        timestamptz revoked_at "NULL; family 전체 폐기 시각"
    }

    refresh_sessions {
        varchar(36) id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        uuid family_id FK "NOT NULL; 추가 컬럼; 기존 체인 backfill 후 NOT NULL"
        varchar(64) token_hash UK "NOT NULL; SHA-256 hex"
        timestamptz expires_at "NOT NULL; min(발급 + 30일, family 절대 만료)"
        timestamptz revoked_at "NULL"
        varchar(36) replaced_by_id FK, UK "NULL; 교체 후속 토큰; 같은 family만 참조"
        timestamptz created_at "NOT NULL; 생성 시각"
    }

    products {
        text id PK "NOT NULL; 정상 CSV ID 보존; 신규 웹 상품은 별도 ID namespace"
        text name "NOT NULL; 상품명"
        text brand "NOT NULL"
        varchar(20) category "NOT NULL; 위스키/와인/맥주/사케; 기존 API 표기 유지"
        text variety "NOT NULL"
        numeric abv "NULL; numeric(5,2); 도수 0~100"
        numeric price_usd "NULL; numeric(12,2); 원본 참고 가격; 실시간 판매가 아님"
        numeric rating "NULL; numeric(8,3); 외부 출처 평점"
        numeric rating_scale_max "NULL; numeric(8,3); 외부 평점의 최대값; rating과 함께 지정"
        text country "NOT NULL"
        text region "NOT NULL"
        text description "NOT NULL"
        jsonb attributes "NOT NULL; age/vintage/cask/producer 등 가변 속성"
        text source "NOT NULL; 현재 응답의 출처명 유지"
        text search_text "NOT NULL; 정규화된 match_key와 문서 문자열"
        text[] doc_tokens "NOT NULL; 현재 doc_text의 토큰; 전역 DF 집계에 사용"
        text[] search_tokens "NOT NULL; 정규화 key/doc 토큰 합집합, GIN"
        tsvector search_doc "NOT NULL; simple 설정 + 정규화한 OR 검색용 문서"
        boolean is_active "NOT NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
    }

    product_sources {
        uuid id PK "NOT NULL"
        text product_id FK "NOT NULL"
        text source_name "NOT NULL; 데이터셋/provider 이름"
        text source_key "NOT NULL; 출처 안의 안정적인 ID 또는 정규화 URL hash"
        text source_url "NULL; 외부 출처 URL; CSV는 NULL 가능"
        timestamptz fetched_at "NOT NULL"
        varchar(64) content_hash "NOT NULL; 정규화한 보관 데이터의 SHA-256"
        numeric confidence "NULL; numeric(5,4); 0~1; provider 신뢰도와 사실 검증 구분"
        varchar(16) review_status "NOT NULL; unreviewed/approved/rejected"
        jsonb attributes "NOT NULL; 필요한 원본 값과 평점 척도만 보관"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
    }

    flavor_models {
        uuid id PK "NOT NULL"
        varchar(64) version UK "NOT NULL"
        varchar(32) axis_schema_version "NOT NULL; 축 순서와 의미의 버전"
        varchar(64) vectorizer_version "NOT NULL"
        varchar(32) normalization_version "NOT NULL"
        varchar(32) baseline_version "NOT NULL"
        varchar(8) reducer_type "NOT NULL; umap 또는 pca"
        integer seed "NOT NULL"
        jsonb parameters "NOT NULL; fill/scaling/cube와 reducer 설정"
        text artifact_uri "NULL; building 동안만 NULL 허용"
        varchar(64) artifact_checksum "NULL"
        varchar(16) status "NOT NULL; building/ready/active/retired"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz activated_at "NULL"
    }

    product_flavors {
        text product_id PK, FK "NOT NULL"
        uuid model_id PK, FK "NOT NULL"
        jsonb scores "NOT NULL; 정확히 15축; 각 값은 정수 0~10 또는 null"
        vector(15) flavor_vector "NOT NULL; baseline으로 결측을 채운 15차원 값"
        vector(3) coordinates "NOT NULL; 같은 모델에서 계산한 화면 좌표"
        smallint known_axis_count "NOT NULL; 실제 알려진 축 개수 0~15"
        numeric coverage "NOT NULL; numeric(5,4); known_axis_count / 15.0에서 생성"
        varchar(64) input_hash "NOT NULL; 입력 텍스트/전처리 조건 SHA-256"
        timestamptz computed_at "NOT NULL"
    }

    scan_histories {
        uuid id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL"
        text matched_product_id FK "NULL; 확정 결과가 없으면 NULL"
        varchar(20) result_status "NOT NULL; 기존 lookup의 5가지 상태"
        jsonb extraction "NOT NULL; 정제한 라벨 추출 정보"
        jsonb candidates "NOT NULL; 최대 10개 후보 ID·점수 snapshot"
        numeric match_score "NULL; numeric(12,6); 매칭 점수; 0~1 확률로 제한하지 않음"
        numeric extraction_confidence "NULL; numeric(5,4); 추출 confidence 0~1"
        uuid flavor_model_id FK "NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
    }

    user_products {
        varchar(36) user_id PK, FK "NOT NULL"
        text product_id PK, FK "NOT NULL"
        boolean is_favorite "NOT NULL"
        timestamptz tasted_at "NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
    }

    product_reviews {
        uuid id PK "NOT NULL"
        varchar(36) user_id FK "NOT NULL; UNIQUE(user_id, product_id)"
        text product_id FK "NOT NULL; RESTRICT"
        varchar(8) review_type "NOT NULL; short/long"
        text body "NULL; 긴 리뷰 본문만"
        integer content_version "NOT NULL; 본문·방식 변경 시 증가"
        varchar(16) analysis_status "NOT NULL; not_required/pending/processing/succeeded/no_flavor/failed"
        integer analysis_attempts "NOT NULL"
        text analysis_error_code "NULL"
        timestamptz analysis_available_at "NULL; 작업자 대기·임대·재시도 시각"
        timestamptz analyzed_at "NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각"
    }

    flavor_observations {
        uuid id PK "NOT NULL"
        text product_id FK "NOT NULL"
        varchar(20) source_type "NOT NULL; short_review/long_review_llm/product_ai"
        uuid review_id FK "NULL; UNIQUE; (review_id, product_id) 복합 FK"
        text source_key "NULL; product_ai 식별자"
        smallint sweetness_to_peaty_smoky "NULL; 15개 항목 컬럼, 0~10"
        integer review_content_version "NULL"
        text model_name "NULL; LLM 출처 필수"
        text prompt_version "NULL; LLM 출처 필수"
        varchar(64) input_hash "NULL"
        jsonb evidence "NOT NULL"
        timestamptz created_at "NOT NULL"
        timestamptz updated_at "NOT NULL"
    }

    posts {
        uuid id PK "NOT NULL"
        varchar(36) author_id FK "NULL; 회원 hard delete 후 NULL로 익명화"
        text product_id FK "NULL; 상품 없는 일반 게시글 허용"
        varchar(200) title "NOT NULL; 1~200자"
        text body "NOT NULL; 1~10,000자"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
        timestamptz deleted_at "NULL"
    }

    comments {
        uuid id PK "NOT NULL"
        uuid post_id FK "NOT NULL"
        varchar(36) author_id FK "NULL"
        text body "NOT NULL; 1~2,000자"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz updated_at "NOT NULL; 수정 시각; UPDATE 때 애플리케이션에서 갱신"
        timestamptz deleted_at "NULL"
    }

    post_likes {
        varchar(36) user_id PK, FK "NOT NULL"
        uuid post_id PK, FK "NOT NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
    }

    friend_connections {
        varchar(36) user_low_id PK, FK "NOT NULL; 정렬된 회원 ID의 작은 쪽"
        varchar(36) user_high_id PK, FK "NOT NULL; 정렬된 회원 ID의 큰 쪽"
        varchar(36) requested_by_id FK "NOT NULL; 실제 요청자"
        varchar(16) status "NOT NULL; pending 또는 accepted"
        timestamptz created_at "NOT NULL; 생성 시각"
        timestamptz accepted_at "NULL"
    }

    user_blocks {
        varchar(36) blocker_id PK, FK "NOT NULL"
        varchar(36) blocked_id PK, FK "NOT NULL"
        timestamptz created_at "NOT NULL; 생성 시각"
    }

    users ||..o{ social_accounts : social_owner
    users ||..o{ email_verifications : verification_owner
    users ||..o{ refresh_session_families : family_owner
    users ||..o{ refresh_sessions : token_owner
    refresh_session_families ||..o{ refresh_sessions : family_member
    refresh_sessions |o..o| refresh_sessions : predecessor
    products ||..o{ product_sources : source_product
    products ||--o{ product_flavors : flavor_product
    flavor_models ||--o{ product_flavors : flavor_model
    users ||..o{ scan_histories : scan_owner
    products |o..o{ scan_histories : matched_product
    flavor_models |o..o{ scan_histories : scan_flavor_model
    users ||--o{ user_products : collection_owner
    products ||--o{ user_products : collected_product
    users ||..o{ product_reviews : review_author
    products ||..o{ product_reviews : reviewed_product
    products ||..o{ flavor_observations : observed_product
    product_reviews |o..o| flavor_observations : review_observation
    users |o..o{ posts : post_author
    products |o..o{ posts : post_product
    posts ||..o{ comments : comment_post
    users |o..o{ comments : comment_author
    users ||--o{ post_likes : like_owner
    posts ||--o{ post_likes : liked_post
    users ||--o{ friend_connections : friend_low
    users ||--o{ friend_connections : friend_high
    users ||..o{ friend_connections : friend_requester
    users ||--o{ user_blocks : blocker
    users ||--o{ user_blocks : blocked_user

    classDef existing fill:#eff6ff,stroke:#3b82f6,color:#172554
    classDef extended fill:#fff7ed,stroke:#f59e0b,color:#431407
    classDef planned fill:#ecfdf5,stroke:#10b981,color:#052e16
    class users,social_accounts,email_verifications,products,product_sources,product_reviews,flavor_observations,scan_histories,user_products existing
    class refresh_sessions extended
    class refresh_session_families,flavor_models,product_flavors,posts,comments,post_likes,friend_connections,user_blocks planned
```
