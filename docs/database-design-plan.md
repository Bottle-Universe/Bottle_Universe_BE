# Bottle Universe 전체 데이터베이스 구성 계획

- 설계일: 2026-10-06 · 구현 현황 갱신: 2026-11-01
- 기준: 현재 `fix/auth-frontend-integration` 코드, 실제 로컬 DB 스키마, 기존 청사진
- 문서 성격: 단계별 설계. 상품·출처와 DB 검색은 2026-11-01 구현했으며, 나머지 신규 테이블·정책은 후속 계획이다. [상품 실행 가이드](product-catalog.md) 참고.
- 범위: 인증, 상품, 데이터 출처, 향미 우주, 개인 기록, 커뮤니티, 친구
- 타입·제약·정책의 상세 결정은 [DB 스펙 v0.1](database-spec.md), 컬럼 포함 관계도는 [Mermaid ERD](database-erd.mmd)를 기준으로 한다. 이 계획 문서의 초기 제안 중 아래에 갱신한 항목은 상세 스펙을 따른다.

## 1. 현재 상태와 목표

로컬 `localhost:5433/bottle_universe`에 `0002_products`까지 적용했다. 기존 인증 테이블 4개에 `products`, `product_sources`와 전역 검색 통계 materialized view를 추가했다. 회원 인증 데이터는 유지했다.

제공된 CSV 168,319행을 검증해 지원 주종 168,261건을 적재했다. 미지원 증류주 58건은 보고했고 도수 누락 4,462건은 NULL로 보존했다. API는 CSV나 전체 메모리 인덱스 없이 DB로 조회한다. 기존 CLI/Matcher는 오프라인 비교용으로 유지한다. 향미 `vector` 확장은 아직 활성화하지 않았다.

목표는 **한 PostgreSQL DB에서 업무 데이터를 관리하고, 필요한 기능 순서대로 스키마를 확장하는 것**이다. 인증 데이터와 상품 데이터를 서로 다른 DB로 나누지 않는다. 개발·스테이징·운영은 환경별 DB와 자격 증명을 분리한다.

기존 청사진의 `products + JSONB + 전문검색 + pgvector` 방향을 따른다. 추가 제안은 출처와 향미 버전을 별도 테이블로 관리하고, 커뮤니티·친구 데이터를 회원 ID로 연결하는 것이다. 전체 구성을 설계하되 후속 기능의 테이블과 API를 지금 한꺼번에 만들지는 않는다.

## 2. 데이터와 관계의 기본 규칙

| 항목 | 제안 |
|---|---|
| 회원 식별 | 모든 관계는 `users.id`로 연결. 닉네임·이메일을 FK로 사용하지 않음 |
| 기존 인증 ID | 현재 `varchar(36)` 유지. 불필요한 일괄 UUID 타입 변경을 먼저 하지 않음 |
| 신규 독립 ID | UUID 사용. 회원 FK는 기존 회원 PK와 같은 `varchar(36)`, 상품 FK는 `text` |
| 상품 ID | 정상적인 기존 CSV ID를 `text` PK로 보존. 빈 ID·중복·충돌은 적재 전에 보고 |
| 시간 | `timestamptz`, UTC 기준 저장. 표시 시간대는 프론트에서 변환 |
| 중복 방지 | 사전 조회와 함께 DB의 UNIQUE/PK로 동시 요청까지 방어 |
| 필수 관계 | FK + 조회에 필요한 인덱스. 삭제 동작을 테이블마다 명시 |
| 가변 속성 | 주종별 부가 속성만 JSONB. 회원·상품·친구 관계는 관계형 컬럼/FK |
| 이미지·모델 | 파일 본문 대신 객체 스토리지 key나 artifact URI 저장. 스캔 원본 이미지는 기본 보관하지 않음 |
| 토큰·비밀번호 | 기존 해시 저장 유지. JWT·OAuth code·refresh 원문을 DB에 추가 저장하지 않음 |
| 조회 | 목록은 `(created_at, id)` 등 안정적인 정렬과 커서 페이지네이션 적용 |

## 3. 테이블 구성

### 3.1 회원·인증 — 기존 유지, 세션 보강

| 테이블 | 핵심 데이터 | 상태 |
|---|---|---|
| `users` | ID, 이메일, 비밀번호 해시, 닉네임·정규화 키, 표시 이름, 인증·활성 상태 | 구현 완료 |
| `social_accounts` | `user_id`, provider, provider 사용자 ID, provider 이메일 | 구현 완료 |
| `email_verifications` | `user_id`, 토큰 해시, 만료·사용 시각 | 구현 완료 |
| `refresh_sessions` | 토큰 해시, 사용자, 만료·폐기·교체 관계 | 구현 완료, 동시 갱신 보강 필요 |
| `refresh_session_families` | UUID PK, `user_id`, 최초 발급·절대 만료·전체 폐기 시각 | 신규 제안 |

- `users.email`, `users.nickname_key`, `(provider, provider_subject)`의 현재 고유성 유지.
- 닉네임은 현재 NFKC 정규화·공백 제거·casefold 정책과 2~20자 규칙 유지. 친구·게시글에는 회원 ID를 저장하고 화면에서 현재 닉네임을 조인한다.
- `refresh_sessions.family_id`를 family FK로 추가하고 `replaced_by_id`의 자기 참조 FK·고유성도 검토한다. 기존 데이터의 정상 교체 체인을 먼저 검사·backfill한 뒤 제약을 적용한다. 회원과 세션을 임의로 삭제해 migration을 통과시키지 않는다.
- 같은 family의 갱신·재사용 감지·로그아웃은 family 행 잠금과 하나의 트랜잭션으로 직렬화한다. 부모 family를 먼저 잠근 뒤 현재 토큰을 다시 검사해 동시 갱신을 차단한다.
- 폐기된 토큰 재사용 시 해당 family 전체를 폐기한다. 앱은 refresh 요청을 한 번씩 실행하고, 네트워크 재시도로 사용한 토큰을 다시 보내는 경우도 연동 테스트한다.
- **현재 정책은 access 15분, refresh 30일 미사용 만료**다. 상세 DB 스펙 v0.1의 목표 기본값으로 절대 만료 90일을 선택했다. 현행 코드에는 미적용이며 표준 권장값도 아니다. 갱신 만료는 설정된 절대 만료를 넘지 않도록 한다.
- 이번 보강은 기존 인증 API 내부에서 처리한다. 세션 조회·전체 기기 로그아웃 API는 실제 기능 요구가 생겼을 때 추가한다.

### 3.2 상품과 출처 — 구현 완료, 품질 개선은 후속

**`products`**: 앱에 제공하는 대표 상품 정보.

| 컬럼 | 타입/규칙 | 설명 |
|---|---|---|
| `id` | text PK | 기존 정상 ID 유지 |
| `name` | text NOT NULL, 공백 이름 금지 | 상품명 |
| `brand`, `category`, `variety` | text | 기존 Product와 응답 호환 유지 |
| `country`, `region` | text | 원산지와 지역 |
| `abv` | numeric, NULL 허용, 0~100 | 도수 |
| `price_usd` | numeric, NULL 허용, 0 이상 | 원본 참고 가격. 실시간 판매 가격으로 취급하지 않음 |
| `rating`, `rating_scale_max` | numeric, NULL 허용 | 원본 평점과 최대 척도를 함께 보관. 척도 미확인 값은 출처 attributes에 보존 |
| `description` | text | 상품 설명 |
| `attributes` | jsonb NOT NULL, 기본 `{}`, 객체만 허용 | producer, age, vintage, cask 등 |
| `source` | text | 기존 API의 출처 필드 유지 |
| `search_text`, `doc_tokens` | text, text[] | 현재 정규화 규칙으로 만든 검색 문자열·문서 토큰 |
| `search_doc` | tsvector | 전문검색용 파생 데이터 |
| `is_active` | boolean | 중복 정리·폐기 시 참조를 보존하며 노출 중단 |
| `created_at`, `updated_at` | timestamptz | 적재·갱신 시각 |

초기에는 주종별 상품 테이블이나 brand/country 참조 테이블을 별도로 늘리지 않는다. 실제 필터·통계에서 자주 쓰는 속성은 데이터 분포 확인 후 정식 컬럼으로 승격한다.

**`product_sources`**: 하나의 상품에 연결된 외부 출처와 수집 정보.

- `id UUID PK`, `product_id FK`, `source_name`, `source_key`, `source_url`, `fetched_at`, `content_hash`, `confidence`, `review_status`, 제한된 `attributes JSONB`.
- `UNIQUE(source_name, source_key)`. `source_key`는 외부 ID 또는 명시적으로 정규화한 URL에서 만든 안정적인 값으로 정한다. 반복 수집은 같은 출처 행을 갱신한다.
- 상품 이름만 같다고 합치지 않는다. 제조사·표현명·연산·빈티지 차이를 검증하며, 기존 ID 충돌은 거절/격리 보고한다. 신규 웹 상품은 충돌하지 않는 별도 ID namespace를 사용한다.
- AI 보강 결과는 `review_status='unreviewed'`로 구분한다. 검증된 대표값을 덮어쓰는 우선순위는 출처 신뢰도·확인 시각 기준으로 명시한다. provider confidence를 검증된 사실로 취급하지 않는다.
- DB upsert로 기존 `cache_bronze.csv` append를 대체한다. 외부 응답 전체·HTML 전체를 영구 적재하지 않는다.

검색 구성:

- `GIN(search_doc)`를 기본 검색 인덱스로 사용한다. PostgreSQL은 전문검색에 GIN을 권장한다. [PostgreSQL 16 공식 문서](https://www.postgresql.org/docs/16/textsearch-indexes.html)
- 초기 `simple` 검색 설정과 기존 `normalize.py`의 한·영 별칭 정규화를 함께 적용한다. 한글 형태소 분석이나 OCR 오탈자 처리가 FTS만으로 해결된다고 가정하지 않는다.
- 한글·영문·CJK fixture에서 후보 누락을 측정한다. 필요하면 `pg_trgm`과 이름 검색 인덱스를 추가한다. 이 확장은 문자열 유사도와 검색 인덱스를 제공한다. [PostgreSQL pg_trgm 문서](https://www.postgresql.org/docs/16/pgtrgm.html)
- 기존 Matcher의 TF-IDF는 전체 상품의 DF/IDF에 의존한다. 후보 몇 개로 Matcher를 재생성하면 기존 점수가 달라지므로, `doc_tokens`로 집계한 `product_term_stats` materialized view와 전체 상품 수를 사용한다. 적재·검수 반영 배치에서 통계를 갱신하고 API는 작은 통계와 제한된 후보만 읽는다.
- 후보 생성은 OR 토큰 검색과 필요한 필터를 사용하고, 기존 속성 보정·상태 판정은 먼저 유지한다. SQL 후보가 달라지는 영향은 골드셋으로 검증한다. source/name 변경 시 파생 검색 데이터도 같은 저장 경로에서 갱신한다.

### 3.3 향미 우주 — 원본 점수와 좌표의 버전 관리

청사진의 단일 `products.flavor_coord` 대신 아래 두 테이블을 제안한다. 상품 정보와 모델 업데이트를 분리하고 이전 모델 결과로 되돌릴 수 있게 한다.

**`flavor_models`**

- `id UUID PK`, `version UNIQUE`, `axis_schema_version`, `vectorizer_version`, `normalization_version`, `baseline_version`, `reducer_type`, `seed`, `artifact_uri`, `artifact_checksum`, `status`, `created_at`, `activated_at`.
- status는 `building/ready/active/retired` 등으로 명시하고 active 버전은 최대 한 개가 되도록 부분 고유 인덱스를 둔다.
- 향미 축 순서·결측 채움·스케일링도 모델 버전에 포함한다. text 입력 내용의 변경은 결과 해시로 추적한다.

**`product_flavors`**

- 복합 PK/FK `(product_id, model_id)`.
- `scores JSONB`: 현재 15축의 0~10 점수. 미언급 값은 `null` 그대로 저장한다.
- `flavor_vector vector(15)`: 모델에 정의된 baseline으로 결측을 채운 수치 배열.
- `coordinates vector(3)`: 해당 고정 UMAP/PCA 모델로 계산한 화면 표시 좌표.
- `coverage`, `input_hash`, `computed_at`.
- API의 현재 `flavor`와 `{x,y,z}` 응답은 repository에서 변환해 유지한다.

3D 투영 좌표와 15축 원본은 서로 다른 정보다. 화면의 가까운 별 조회에는 3D 좌표를, 향미 추천에는 원본 15축 기반 거리도 평가해 사용한다. 단순한 3D 거리만으로 향미 추천 품질을 보장하지 않는다.

먼저 exact nearest-neighbor를 기준으로 정확도·p95·메모리를 측정한다. 필요할 때 HNSW/IVFFlat을 비교한다. pgvector의 근사 인덱스는 정확도와 속도의 교환이 있고 IVFFlat에는 적재 후 학습·탐색 파라미터 설정이 필요하므로, 특정 인덱스를 무조건 충분하다고 확정하지 않는다. [pgvector 공식 문서](https://github.com/pgvector/pgvector#indexing)

새 모델은 별도 버전으로 backfill → 검증 → active 전환한다. 새 버전이 일부만 채워진 상태로 전환하지 않는다. 실패하면 기존 active 모델을 유지하며, 신규 상품은 고정 모델에 transform한다.

### 3.4 개인 활동 — 기능 채택 시 구현

**`scan_histories`**

- `id UUID PK`, `user_id FK NOT NULL`, `matched_product_id FK NULL`, `result_status`, `extraction JSONB`, 제한된 후보 ID·점수 snapshot, `model_version`, `created_at`.
- 확정 상품이 없으면 `matched_product_id`는 NULL이다. AMBIGUOUS/MISS를 임의의 상품에 연결하지 않는다. 검색 점수와 추출 confidence는 별도 값으로 저장한다.
- `(user_id, created_at DESC, id DESC)` 인덱스로 본인 기록 조회.
- 기존 익명 스캔 경로를 유지한다. 기록 기능은 로그인된 요청에 대해 저장하고, 익명 스캔에 가짜 회원을 만들지 않는다. 이 저장 동작은 프론트와 기록 기능을 합의한 후 적용한다.
- raw image/base64, OAuth 값, AI 응답 전체는 기록하지 않는다. 저장·삭제·보존 기간은 기능 공개 전에 확정한다.

**`user_products`**: 관심 상품/마셔 본 상품을 관리하는 도감·보관함 제안.

- `(user_id, product_id)` 복합 PK/FK, `is_favorite`, `tasted_at NULL`, `created_at`, `updated_at`.
- 관심 표시와 마셔 봄은 독립적으로 표현한다. 둘 다 없으면 관계 행을 제거하는 규칙으로 빈 행 누적을 막는다.
- 도감 UI 요구가 확정될 때 migration과 API를 추가한다.

**`product_reviews`**: 공개 상품 리뷰 기능 제안.

- `id UUID PK`, `user_id FK`, `product_id FK`, `rating`, `body`, `created_at`, `updated_at`.
- 초기 제안은 `UNIQUE(user_id, product_id)`로 사용자당 상품 리뷰 한 개를 수정하는 방식이다. 여러 시음 기록이 필요하면 이 제약을 적용하기 전에 별도 기록 모델을 설계한다.
- 사용자 평점은 원본 `products.rating`과 구분한다. 상세 스펙은 0.5~5.0의 0.5 단위로 정했다. 평균은 최초에는 집계 조회하고, 부하가 생기면 집계 캐시를 추가한다. 프론트 입력도 같은 척도를 사용한다.

### 3.5 커뮤니티 — 기능 구현 시 추가

| 테이블 | 핵심 데이터 | 관계·제약 |
|---|---|---|
| `posts` | UUID PK, author FK, 선택적 product FK, 제목·내용, 작성·수정·삭제 시각 | 상품 없는 일반 게시글 허용 |
| `comments` | UUID PK, post FK, author FK, 내용, 작성·수정·삭제 시각 | 초기 제안은 평면 댓글. 대댓글 채택 시 부모 관계 설계 |
| `post_likes` | `user_id`, `post_id`, 작성 시각 | 두 FK의 복합 PK로 좋아요 중복 방지 |

- 게시글/댓글에 작성자 닉네임을 기준 데이터로 복제하지 않고 `users.id`를 조인한다. 공개 응답에는 이메일·인증 상태·소셜 계정 정보를 넣지 않는다.
- 목록 인덱스는 살아 있는 게시글의 `(created_at DESC, id DESC)`, 댓글의 `(post_id, created_at, id)`를 기준으로 한다. 필요한 상품별 목록에는 `(product_id, created_at DESC, id DESC)`를 추가한다.
- 게시글/댓글의 soft delete와 실제 내용 제거를 구분한다. 조회에서는 삭제·비활성 작성자·차단 정책을 적용한다. 좋아요 수를 저장 컬럼으로 중복 관리하지 않고 초기에는 집계한다.
- 커뮤니티 기능이 확정되기 전 신고·알림·첨부파일·별도 댓글 좋아요 테이블을 선행 생성하지 않는다. 공개 출시 전에 필요한 신고/관리 범위는 별도 확정한다.

### 3.6 친구·차단 — 닉네임 가입을 활용하는 후속 기능

**`friend_connections`**: 요청과 수락 상태를 한 테이블에서 관리하는 초기 제안.

- `(user_low_id, user_high_id)` 복합 PK/FK, `requested_by_id FK`, `status`, `created_at`, `accepted_at NULL`.
- 회원 ID를 정렬해 저장하고 `CHECK(user_low_id < user_high_id)`로 자기 자신 연결과 A→B/B→A 중복을 방지한다.
- `requested_by_id`는 두 회원 중 하나여야 한다. status는 `pending/accepted`; 거절·취소·친구 해제는 관계 행 제거 방식으로 시작한다. 요청 이력이 필요하면 후속 테이블을 설계한다.
- 수락은 실제 수신자만 할 수 있다. 요청을 다시 보냈다고 자동 수락하지 않는다.
- 양쪽 회원별 조회를 위해 low/high 쪽 인덱스를 각각 둔다. 닉네임 검색 결과로 찾은 회원 ID를 관계에 저장한다.

**`user_blocks`**

- `(blocker_id, blocked_id)` 복합 PK/FK, `created_at`, `CHECK(blocker_id <> blocked_id)`.
- 차단 방향은 유지하되, 어느 방향의 차단이든 친구 요청/수락을 막고 기존 친구 관계를 같은 트랜잭션에서 제거한다.
- 두 사용자의 정렬된 pair를 기준으로 모든 친구·차단 쓰기에 같은 transaction advisory lock을 적용한다. 아직 행이 없을 때 발생하는 차단/친구 요청 경합까지 직렬화한다.
- 차단 후 게시글·댓글의 표시 범위는 기능 정책을 확정해 공통 조회 조건으로 적용한다.

## 4. 관계 개요

아래는 현재 테이블과 제안 테이블을 함께 표시한 목표 관계다. 신규 테이블이 현재 DB에 존재한다는 뜻은 아니다.

```mermaid
erDiagram
    users ||--o{ social_accounts : connects
    users ||--o{ email_verifications : verifies
    users ||--o{ refresh_session_families : opens
    refresh_session_families ||--o{ refresh_sessions : rotates
    products ||--o{ product_sources : has
    products ||--o{ product_flavors : has
    flavor_models ||--o{ product_flavors : computes
    users ||--o{ scan_histories : scans
    products |o..o{ scan_histories : matches
    users ||--o{ user_products : saves
    products ||--o{ user_products : saved
    users ||--o{ product_reviews : writes
    products ||--o{ product_reviews : reviewed
    users |o..o{ posts : authors
    products |o..o{ posts : mentions
    posts ||--o{ comments : contains
    users |o..o{ comments : authors
    users ||--o{ post_likes : likes
    posts ||--o{ post_likes : receives
    users ||--o{ friend_connections : participates
    users ||--o{ user_blocks : participates
```

## 5. 삭제와 보존

| 대상 | 제안 정책 |
|---|---|
| 회원 | 먼저 비활성화하고 세션 폐기. hard delete/익명화는 기능 정책 확정 후 처리 |
| 회원 hard delete 시 인증·개인 기록·리뷰·좋아요·친구·차단 | FK CASCADE. 삭제된 리뷰의 평점 집계도 다시 반영 |
| 회원 hard delete 시 게시글·댓글 | 작성자 FK SET NULL이 가능한 설계로 두고, 내용 삭제/익명화는 명시적 정책과 삭제 작업으로 처리 |
| 상품 | 정상 경로는 `is_active=false`; 개인 기록·리뷰가 참조하는 상품 hard delete는 RESTRICT |
| 게시글 hard delete | 댓글·좋아요 CASCADE. soft delete는 자동 CASCADE가 아니므로 조회 조건으로 숨김 |
| 향미 모델 | 참조 중인 모델은 RESTRICT. 이전 버전 보존 후 사용하지 않는 버전만 명시적으로 정리 |
| 토큰 기록 | 만료·폐기 데이터는 배치 정리. 재사용 감지에 필요한 토큰 해시는 family가 유효한 동안 유지 |

soft delete만으로 개인정보가 삭제됐다고 간주하지 않는다. 게시물 내용과 스캔 추출값의 실제 보존 기간은 공개 전에 정한다. 현재 세션과 회원 데이터에 파괴적인 정리를 자동 적용하지 않는다.

## 6. 구현 순서와 완료 기준

revision 번호는 현재 `0001_auth` 이후의 예시이며 실제 병행 migration 순서에 맞춰 조정한다. 기존 적용된 revision을 수정하지 않는다.

| 순서 | 구현 범위 | 완료 기준 |
|---|---|---|
| 1 | `0002_products`: products·product_sources·검색 통계/인덱스, fixture/CSV 적재기, DB repository | 재적재 중복 없음, DB만으로 조회·기동, 기존 조회 응답과 골드셋 비교 통과 |
| 2 | 인증 세션 family·자기 참조 보강 | 기존 회원/세션 migration 검증, 동시 refresh·재사용·로그아웃 경합 검증, 만료 정책 확정 |
| 3 | 향미 모델·상품 향미 결과, vector 확장·backfill | 원본 15축/결측 보존, 모델 단위 좌표 전환·롤백, 거리 검색 측정 |
| 4 | 채택한 스캔 이력·도감·리뷰 기능 | 본인 데이터 접근 제한, 중복 저장 방지, 삭제·보존 정책, 프론트 E2E |
| 5 | 친구·차단과 커뮤니티 | 양방향 중복/자기 요청 차단, 수락 권한, 차단 경합, 게시글·댓글 권한과 페이지네이션 검증 |

운영 DB 연결·백업·권한·migration 배포 작업은 1~3과 병행 준비하고 첫 운영 배포 전에 완료한다. 친구·커뮤니티 완료까지 배포 준비를 미루지 않는다.

## 7. 바로 다음 작업: 상품 DB 전환

1. 실제 상품 CSV와 컬럼·데이터 이용 범위 확보. 대표 fixture를 만들고 원본 건수, ID 충돌, 빈 이름, category, 숫자 값, JSON 유효성을 확인한다.
2. 제품 schema·정규화·출처 ID 규칙을 고정하고 `0002_products` 작성. vector 확장은 향미 테이블을 추가할 때 활성화한다.
3. stage 적재 → 검증 → 트랜잭션 upsert로 반영하는 도구 작성. 큰 입력은 COPY/배치로 처리한다. 입력·성공·갱신·중복·거절 건수와 거절 원인을 report에 기록한다.
4. 작은 fixture를 두 번 적재해 고유성·갱신 규칙 검증. 검증 실패 시 기존 정상 상품 데이터를 보존한다. importer가 회원 테이블을 변경하지 않도록 한다.
5. DB Product repository로 후보를 읽고, 기존 Product dataclass/직렬화·매칭 상태를 유지한다. TF-IDF 통계를 후보 내 통계로 바꾸지 않도록 한다.
6. 웹 보강 저장을 DB upsert로 옮긴다. 상품·출처·검색 파생값은 일관된 트랜잭션으로 반영하고 통계 갱신을 배치로 수행한다.
7. `/health`에 실제 DB 연결과 상품 데이터 준비 상태를 반영한다. 현재 고정 `auth=ready` 문자열만으로 DB 정상 상태를 판정하지 않는다.
8. CSV 로딩 없이 기존 `/lookup`, `/scan`, `/scan_base64`를 검증한다. DB 전환 자체를 위해 새 공개 API를 만들지 않는다.

이 단계의 산출물은 migration, 상품 ORM/repository, importer와 report, PostgreSQL 통합 테스트, 갱신된 실행 문서다. 실제 원본이 없으면 fixture 검증 완료와 전체 적재 완료를 구분해서 보고한다.

## 8. 운영과 검증

- 개발 환경은 현재 PostgreSQL 16 계열을 유지하고 배포 DB의 확장·버전 호환성을 확인한다. `vector`/필요한 `pg_trgm` 활성화 권한은 migration 역할에서 확인한다.
- migration 역할과 API 실행 역할을 분리한다. API 역할은 필요한 DML만 허용하고 DDL·확장 설치 권한은 주지 않는다. DB는 앱 실행 환경에서 접근하도록 네트워크를 제한한다.
- 환경별 DATABASE_URL은 Secret으로 주입하고 연결 문자열·쿼리 파라미터의 민감값은 로그에 남기지 않는다. TLS·연결 풀 크기는 배포 DB 연결 한도에 맞춘다.
- 각 앱 컨테이너의 entrypoint가 동시에 migration하지 않도록 운영 배포의 단일 migration 단계로 정리한다. 대규모 backfill은 schema migration과 별도 배치로 실행한다.
- PostgreSQL 제약·JSONB·vector·row/advisory lock은 실제 PostgreSQL에서 통합 테스트한다. 기존 SQLite 테스트만으로 동시성이나 pgvector 동작을 보증하지 않는다.
- 빈 DB → head와 기존 `0001_auth` 데이터 보유 DB → head를 모두 검증한다. 실패·롤백 시나리오와 backfill 재실행도 포함한다.
- 검색은 이름·연산·빈티지·한영 별칭·오탈자 fixture의 결과와 p50/p95, 전체 적재 시 메모리와 DB 크기를 측정한다. 성능 수치는 측정 전 보장하지 않는다.
- DB 백업을 별도 DB로 복구해 검증한다. 허용 가능한 데이터 유실 시간(RPO), 복구 시간(RTO), 보관 기간은 첫 배포 전에 확정한다.
- 리프레시 세션의 기준 데이터는 계속 PostgreSQL에 둔다. Redis는 조회 부하·공유 rate limit 등 실제 필요가 확인될 때 추가하며, 이번 DB 전환의 필수 구성에는 포함하지 않는다.

## 9. 후속 기능 구현 전에 확정할 항목

| 항목 | 계획의 기본 제안 | 확정 시점 |
|---|---|---|
| 원본 상품 데이터 검사 | ID 보존, 주종 4개 표기, 평점+최대 척도는 상세 스펙대로 매핑; 충돌·미확인 값 보고 | 상품 적재 전 |
| refresh 절대 만료 적용 | DB 스펙 기본 90일, 현행 30일 미사용 만료와 구분 | 인증 세션 보강 시 설정·검증 |
| 도감·관심 상품 | 두 상태를 한 관계 행으로 관리 | 해당 프론트 화면 확정 시 |
| 리뷰 프론트 연동 | 사용자당 상품 리뷰 한 개, 0.5~5.0의 0.5 단위 | 리뷰 구현 시 같은 입력 규격 적용 |
| 커뮤니티 | 일반 게시글 + 평면 댓글 + 게시글 좋아요 | 커뮤니티 기능 범위 확정 시 |
| 친구 | 상호 수락 방식, 거절/취소 기록은 초기 미보관 | 친구 기능 확정 시 |
| 삭제·보존 | 개인 기록 삭제, 공개 콘텐츠 익명화/삭제 정책 분리 | 기능 공개 전 |
| 향미 거리와 모델 | 현행 15축·3D 모두 보존, 실제 품질로 선택 | 향미 추천 공개 전 |

채팅·푸시 알림·신고 관리·이미지 첨부·별도 AI 작업 큐 테이블은 요구가 확정될 때 추가 설계한다.
