# Bottle Universe 백엔드 현황 및 구현 로드맵

- 인증 구현 갱신일: 2026-10-01 (상품·AI·향미 현황은 2026-09-09 점검 기준)
- 저장소: `Bottle-Universe/Bottle_Universe_BE`
- 담당 범위: 백엔드 API, 데이터베이스, 인증, AI 연동, 배포 기반
- 참고 문서: `bottle_universe_blueprint.md`, `docs/social-login-api.md`, `docs/email-auth-api.md`

## 1. 현재 결론

1단계인 백엔드 저장소 분리와 인증 기반 구현은 완료됐다. 이메일 가입·인증·로그인, Google·Kakao 로그인/가입, 고유 닉네임, access/refresh token, 로그아웃과 사용자 조회가 구현되어 있다. Google과 Kakao 모두 로컬 실계정 로그인에 성공했다.

2026-10-01에는 프론트 연동을 위한 인증 계약 v0.2를 반영했다. 비활성 계정의 소셜 이메일 연결을 차단하고, 오류 envelope, provider별 redirect URI/CORS 허용 목록, 설정 가능한 이메일 인증 링크와 SMTP 실패 응답을 구현했다. Android OAuth는 HTTPS App Link로 앱이 code를 받고 `state`를 검증한 뒤 기존 POST API를 호출하는 구조다. 이전 실계정 성공과 별도로 새 Expo Web/Android 흐름 및 실제 PKCE는 설정 완료 후 다시 검증한다.

당장 프론트 연동을 진행하려면 개발용 `http://localhost:8081/oauth/{google,kakao}/callback`을 각 provider 콘솔에 등록하고 서버를 기동해야 한다. 백엔드 허용 목록은 반영되어 있지만 콘솔 등록은 프론트 문서상 대기이며 현재 완료 여부를 직접 확인하지 않았다. 상세 순서와 담당자는 [인증 연동 체크리스트](auth-integration-checklist.md)에 정리했다.

전체 서비스는 아직 배포 가능한 상태가 아니다. 현재 PostgreSQL에는 인증 테이블만 있고 상품 데이터는 CSV 기반 인메모리 구조에 남아 있다. 저장소에 원본 상품 CSV가 없어 `/health`는 `degraded`, 상품 조회와 스캔 API는 `503 catalog_unavailable` 상태다. AI API 키가 없는 현재 로컬 환경에서는 이미지 인식·웹 검색·향미 벡터화가 Stub으로 동작하며, 저장된 향미 모델은 선택 의존성 부족으로 로드되지 않는다.

다음 구현의 중심은 **상품 데이터를 PostgreSQL로 옮기고 조회 경로를 SQL 기반으로 전환하는 것**이다. 이 작업이 완료되어야 스캔, AI 보강, 향미 우주와 실제 프론트 연동을 안정적으로 검증할 수 있다.

## 2. 현재 아키텍처

```mermaid
flowchart LR
    A[Android 앱] -->|HTTP/JSON| B[FastAPI]
    B --> C[인증 API]
    C --> D[(PostgreSQL 16)]
    B --> E[라벨 추출]
    E --> F[CSV 인메모리 Matcher]
    F --> G[웹 검색 보강]
    F --> H[향미 벡터/3D 좌표]
    E -. API 키 없음 .-> I[Stub]
    G -. API 키 없음 .-> I
    H -. 모델 의존성 없음 .-> I
```

### 실행 환경

| 항목 | 현재 값 |
|---|---|
| API 프레임워크 | FastAPI |
| Python | 3.9 이상 |
| ORM/마이그레이션 | SQLAlchemy 2, Alembic |
| 로컬 DB | Colima의 `pgvector/pgvector:pg16` 컨테이너 |
| 로컬 DB 포트 | 호스트 `5433` → 컨테이너 `5432` |
| API 문서 | Swagger `/docs`, OpenAPI `/openapi.json` |
| 테스트 | Pytest 43개 통과. 격리 SQLite·가짜 provider/SMTP 기반 |
| CI | GitHub Actions에서 PostgreSQL 16 서비스, 테스트와 Alembic 실행 |
| 운영 서버 | 미배포 |

## 3. 구현 완료 사항

### 3.1 저장소와 개발 기반

- 백엔드 전용 비공개 GitHub 저장소 생성
- FastAPI 패키지 및 실행 구조 정리
- `.env.example` 제공, 실제 `.env`는 Git에서 제외
- Docker Compose PostgreSQL 16/pgvector 개발 환경 제공
- Alembic 마이그레이션 기반 구성
- GitHub Actions에서 테스트와 PostgreSQL 마이그레이션 검증
- `.env`의 `DATABASE_URL`이 앱과 Alembic에 실제 반영되도록 로딩 수정

### 3.2 이메일 인증

| 기능 | API | 상태 |
|---|---|---|
| 이메일 가입 | `POST /v1/auth/email/signup` | 완료 |
| 인증 메일 재발송 | `POST /v1/auth/email/resend` | 완료 |
| 이메일 인증 | `POST /v1/auth/email/verify` | 완료 |
| 이메일 로그인 | `POST /v1/auth/email/login` | 완료 |

- 비밀번호는 Argon2로 해시한다.
- 이메일 가입은 2~20자의 고유 닉네임을 필수로 받는다.
- 닉네임은 한글·영문·숫자·밑줄만 허용하며 NFKC 정규화와 영문 대소문자 무시 기준으로 중복을 막는다.
- 이메일은 공백 제거와 소문자 변환 후 저장한다.
- 인증 토큰은 원문 대신 SHA-256 digest를 저장한다.
- 인증 토큰 유효기간은 24시간이다.
- 인증 전 이메일 로그인은 `403 email_not_verified`로 차단한다.
- 로컬 메일 backend는 console이며 운영 SMTP는 아직 연결하지 않았다.
- 링크는 `EMAIL_VERIFICATION_URL`로 설정한다. 개발 기본값은 `bottleuniverse://verify`, 운영은 HTTPS App Link다.
- SMTP 실패는 `503 email_delivery_failed`로 처리하며 계정 생성 후 실패했다면 재발송으로 복구한다.
- 링크 수신 → token POST → 로그인 응답 계약은 `docs/email-auth-api.md`에 기재했다.

### 3.3 소셜 로그인

| 기능 | API | 상태 |
|---|---|---|
| Google 로그인/가입 | `POST /v1/auth/oauth/google` | 로컬 실계정 성공 |
| Kakao 로그인/가입 | `POST /v1/auth/oauth/kakao` | 로컬 실계정 성공 |

프론트가 provider에서 받은 authorization code, 동일한 `redirect_uri`, PKCE 사용 시 `code_verifier`를 백엔드에 전달한다. 백엔드는 provider token과 프로필을 조회한 뒤 내부 사용자와 소셜 계정을 생성하거나 기존 계정을 반환한다.

계정 연결 규칙은 다음과 같다.

1. 같은 provider 사용자 ID가 있으면 기존 계정으로 로그인한다.
2. provider가 검증한 이메일이 기존 계정과 같으면 기존 계정에 연결한다.
3. 검증된 이메일이 없으면 이메일이 `null`인 사용자를 만들 수 있다.

모든 소셜 조회·이메일 연결·토큰 발급 경로에서 비활성 계정을 차단한다. 허용 목록 밖의 `redirect_uri`는 provider code 교환 전에 `400 invalid_redirect_uri`로 거절한다. 기존 사용자 요청에 동봉한 닉네임은 스키마 검증 후 무시하고 기존 값을 유지한다.

세부 계약은 `docs/social-login-api.md`를 기준으로 한다.

소셜 신규 가입 요청은 provider 표시 이름과 별개로 커뮤니티 식별자인 `nickname`을 함께 받는다. 기존 소셜 계정 로그인 요청에서는 닉네임을 생략할 수 있다.

### 3.4 Bottle Universe 토큰

| 항목 | 현재 정책 |
|---|---|
| Access Token | HS256 JWT, 15분 |
| Refresh Token | 무작위 불투명 토큰, 30일 |
| 서버 저장 | Refresh Token 원문 대신 SHA-256 digest |
| 갱신 | 사용할 때마다 새 Refresh Token 발급, 이전 토큰 폐기 |
| 로그아웃 | 전달받은 Refresh Token 세션 폐기 |

관련 API:

- `POST /v1/auth/refresh`
- `POST /v1/auth/logout`
- `GET /v1/auth/me`

현재 30일은 갱신할 때마다 다시 계산되는 미사용 만료 방식이다. 계속 이용하는 사용자의 세션은 무기한 연장될 수 있으며 절대 만료는 아직 없다.

### 3.5 인증 데이터 모델

배포 전이므로 Alembic revision `0001_auth`가 인증 테이블과 사용자 닉네임 컬럼·고유 인덱스를 함께 생성한다.

| 테이블 | 목적 |
|---|---|
| `users` | 이메일, 비밀번호 hash, 표시 이름, 고유 닉네임, 인증/활성 상태 |
| `social_accounts` | provider와 provider 사용자 ID를 내부 사용자에 연결 |
| `email_verifications` | 이메일 인증 token digest, 만료·사용 시각 |
| `refresh_sessions` | Refresh Token digest, 만료·폐기·교체 관계 |

## 4. 현재 API 스펙

### 4.1 운영 상태

| 메서드 | 경로 | 역할 | 현재 상태 |
|---|---|---|---|
| GET | `/health` | 데이터셋, 인증, extractor, enricher, flavor 상태 | 동작. 현재 `degraded` |

현재 로컬 응답의 핵심 상태는 다음과 같다.

```json
{
  "status": "degraded",
  "dataset_size": 0,
  "auth": "ready",
  "extractor": "stub",
  "enricher": null,
  "flavor": {
    "vectorizer": "stub",
    "fitted": false
  }
}
```

### 4.2 상품 조회와 스캔

| 메서드 | 경로 | 요청 | 응답/상태 |
|---|---|---|---|
| POST | `/lookup` | 라벨에서 추출된 상품 필드 | `HIT`, `AMBIGUOUS`, `LOW_CONFIDENCE`, `ENRICHED`, `MISS` |
| POST | `/scan` | multipart 이미지와 선택적 힌트 | `{extraction, result}` |
| POST | `/scan_base64` | JSON base64 이미지 | `{extraction, result}` |

추출 필드는 `producer`, `brand`, `expression`, `age`, `abv`, `cask`, `vintage`, `category`, `country`다. `/scan`과 `/scan_base64`는 이미지에서 추출한 결과와 상품 매칭 결과를 함께 반환한다.

현재 제약:

- 상품 CSV가 없어 세 API 모두 실제 상품 조회 불가
- 서버 시작 시 전체 CSV를 메모리에 적재하는 구조
- 웹 검색 결과를 PostgreSQL이 아닌 `cache_bronze.csv`에 append
- `/scan`은 API 키가 없으면 이미지 자체를 분석하지 않고 힌트만 통과시키는 Stub 사용
- `/scan_base64`의 손상된 base64가 명시적 400이 아니라 빈 이미지로 처리됨

### 4.3 향미 API

| 메서드 | 경로 | 역할 | 현재 상태 |
|---|---|---|---|
| POST | `/flavor/vectorize` | 리뷰를 15차원 향미 점수로 변환 | Stub 동작 가능, LLM 미검증 |
| POST | `/flavor/position` | 향미 점수를 3D 좌표로 변환 | 모델 미학습 상태에서 409 |

향미 축은 단맛, 산미, 감칠맛, 탄닌, 바디, 탄산, 알코올감, 피니시, 과일, 꽃/허브, 견과/로스팅, 나무/바닐라, 향신료, 효모/흙, 피트/스모크의 15개다.

현재 저장소에 `flavor_embedder.pkl`은 있으나 로컬 기본 설치에는 UMAP 의존성이 없어 로드에 실패한다. 선택 의존성을 설치하거나 운영 모델 포맷을 다시 생성하고 검증해야 한다.

## 5. 현재 품질과 보안 상태

### 완료된 보호

- 비밀번호 Argon2 hash
- 이메일 인증과 Refresh Token의 digest 저장
- 짧은 Access Token
- Refresh Token 회전과 로그아웃 폐기
- 운영 모드에서 32자 미만 JWT secret 거부
- 운영 모드에서 알려진 개발 JWT secret, console 메일, custom scheme 메일 링크 거부
- OAuth provider secret을 백엔드 환경변수로만 사용
- 인증 실패 시 provider 세부 응답을 클라이언트에 그대로 노출하지 않음
- provider별 `GOOGLE_REDIRECT_URIS`/`KAKAO_REDIRECT_URIS` exact match 검사
- `CORS_ALLOWED_ORIGINS` 허용 목록 및 production HTTPS 설정 검증
- 공통 `{error:{code,message}}` 응답, 요청 검증 오류에서 입력 원문 제거
- 비활성 계정 로그인·연결·refresh·me 차단 (`403 user_unavailable`)
- OAuth `state`는 프론트 생성·검증, Android HTTPS App Link callback 계약 확정

### 운영 전 반드시 보강할 항목

| 우선순위 | 항목 | 현재 문제 | 목표 |
|---:|---|---|---|
| P0 | Refresh Token family 재사용 감지 | 폐기된 이전 토큰이 재사용돼도 후속 세션을 모두 폐기하지 않음 | 토큰 family 전체 폐기 및 재로그인 요구 |
| P0 | 세션 절대 만료 | 활동 사용자는 30일 만료가 계속 연장됨 | 30일 미사용 만료 + 90일 절대 만료를 초기 정책으로 적용 |
| P0 | 운영 origin/callback 적용 | 허용 목록 구현 완료, 운영 문자열 미정 | 도메인 결정 후 콘솔·프론트·서버 목록 동시 설정 |
| P0 | Secret 관리 | 로컬 `.env`만 준비됨 | 운영 Secret Manager와 키 회전 절차 구성 |
| P0 | HTTPS | 로컬 HTTP만 사용 | 운영 전 구간 TLS |
| P1 | Rate limit | 인증/스캔 API 제한 없음 | 로그인·가입·refresh·AI API별 제한 |
| P1 | 전체 기기 로그아웃 | 현재 전달한 한 세션만 폐기 | 사용자 전체 세션 폐기 API 추가 |
| P1 | Android OAuth 실기기 통합 | App Link·프론트 state 검증 계약 확정, 실기기 미검증 | assetlinks와 운영 URI 설정 후 정상/변조 state·PKCE 검증 |
| P1 | 로그 마스킹 | callback query와 request body가 로그에 남을 수 있음 | code/token/header/query 마스킹 |
| P1 | 오류 계약 프론트 반영 | 백엔드 v0.2 공통 error envelope 적용 완료 | `error.code` 및 `/me`의 비활성 403 처리 통합 검증 |

## 6. 목표 아키텍처

```mermaid
flowchart LR
    A[Android 앱] -->|HTTPS| B[Reverse Proxy/TLS]
    B --> C[FastAPI 컨테이너]
    C --> D[(PostgreSQL 16 + pgvector)]
    C --> E[Google/Kakao OAuth]
    C --> F[메일 서비스]
    C --> G[Anthropic API]
    D --> H[users/social/sessions]
    D --> I[products/search_doc/flavor_coord]
```

목표 원칙:

- FastAPI는 로컬 파일과 프로세스 메모리에 상태를 쌓지 않는 stateless API로 운영한다.
- 사용자, 세션, 상품, 웹 보강 결과, 향미 좌표의 기준 데이터는 PostgreSQL에 저장한다.
- 원본 병 이미지는 MVP에서 기본 저장하지 않는다. 저장 요구가 생기면 객체 스토리지와 보존 정책을 별도로 설계한다.
- AI 호출 실패가 전체 API 장애로 번지지 않게 timeout, 제한된 retry, fallback과 관측 지표를 둔다.
- 외부 API와 프론트가 사용하는 계약은 `/v1` 아래에서 버전 관리한다.

## 7. 단계별 구현 계획

### 단계 1 — 인증 기반 안정화

상태: 핵심 기능 완료, 운영 보강 남음.

남은 작업:

1. 운영 SMTP 또는 트랜잭션 메일 서비스 연결
2. Refresh Token family ID, 최초 발급 시각, 절대 만료 컬럼 추가
3. 폐기 토큰 재사용 시 family 전체 폐기
4. 모든 기기 로그아웃과 세션 목록/관리 정책 결정
5. 운영 CORS 목록 적용, rate limit, 로그 마스킹
6. Android 운영 callback URI·assetlinks 설정 후 PKCE·`state` 실기기 검증
7. 실제 SMTP 수신과 provider API 통합 검증 (가짜 응답 기반 테스트는 추가 완료)

완료 기준:

- 이메일·Google·Kakao 신규/재로그인 성공
- 30일 미사용 만료와 90일 절대 만료가 테스트로 검증됨
- Refresh Token 재사용 시 해당 family가 폐기됨
- 운영 Secret이 저장소와 로그에 나타나지 않음
- 프론트가 동일 문서만 보고 로그인·갱신·로그아웃을 구현 가능

### 단계 2 — 상품 PostgreSQL 스키마와 적재

상태: 다음 작업.

구현 순서:

1. `0002_products` Alembic migration 작성
2. PostgreSQL에서 `vector` extension 활성화
3. `products` 테이블과 `source`, `attributes JSONB`, `search_doc`, `flavor_coord vector(3)` 정의
4. 소형 fixture 적재기로 스키마와 중복 처리 검증
5. CSV → PostgreSQL bulk import 도구 작성
6. 행 수, 필수값, 카테고리, 중복 ID, 숫자 범위를 검증하는 import report 생성
7. 검색 및 향미 인덱스 생성

권장 `products` 핵심 컬럼:

| 컬럼 | 타입 | 용도 |
|---|---|---|
| `id` | text PK | 기존 상품 ID 유지 |
| `name`, `brand`, `category`, `variety` | text | 표시와 검색 |
| `abv`, `price_usd`, `rating` | numeric | 정렬·필터 |
| `country`, `region` | text | 지역 탐색 |
| `description` | text | 상세 정보와 향미 입력 |
| `attributes` | jsonb | age, vintage, cask 등 가변 필드 |
| `source` | text | `gold`, `web_ondemand` 등 출처 |
| `search_doc` | tsvector | 전문검색 |
| `flavor_coord` | vector(3) | 향미 근접 검색 |

완료 기준:

- 새 DB에서 `alembic upgrade head` 한 번으로 전체 스키마 생성
- fixture와 전체 CSV 적재를 반복 실행해도 중복/손상 없음
- 적재 결과 건수와 검증 report가 원본과 일치
- 서버가 CSV 없이 DB만으로 시작 가능

### 단계 3 — 상품 조회를 DB 기반으로 전환

상태: 단계 2 이후.

구현 순서:

1. Product repository 인터페이스와 SQLAlchemy 구현 추가
2. 후보 생성은 PostgreSQL FTS와 구조화 필터로 전환
3. 기존 Python rerank와 임계값 판정은 먼저 유지
4. 기존 `/lookup` 응답의 `HIT`, `AMBIGUOUS`, `LOW_CONFIDENCE`, `ENRICHED`, `MISS` 계약 유지
5. 웹 검색 결과 write-back을 CSV append에서 DB upsert로 변경
6. 실제 라벨 골드셋으로 정확도와 latency 측정
7. 충분한 근거가 생긴 뒤 FTS와 텍스트 embedding 방식을 비교

초기 전환에서는 알고리즘까지 동시에 바꾸지 않는다. 데이터 저장소만 교체하고 기존 rerank를 유지해야 결과 차이의 원인을 구분할 수 있다.

완료 기준:

- `/health`가 상품 DB 연결과 상품 수를 보고
- 서버 시작 시 17만 건 전체를 메모리에 올리지 않음
- 기존 fixture에 대한 응답 status와 상위 후보가 허용 범위 안에서 유지
- 조회 latency의 p50/p95 측정값 확보
- 웹 보강 결과가 중복 없이 DB에 저장됨

### 단계 4 — 이미지 인식과 웹 보강 안정화

상태: 코드 골격 존재, 실서비스 검증 부족.

구현 순서:

1. `ANTHROPIC_API_KEY`를 개발/스테이징 Secret으로 연결
2. 이미지 크기·MIME·base64 유효성 제한과 명시적 400 오류 추가
3. Claude Vision 추출 결과를 실제 라벨 이미지 세트로 평가
4. provider timeout, 제한된 retry, 호출량과 비용 지표 추가
5. 낮은 confidence는 재촬영을 유도하고 웹 검색을 호출하지 않는 정책 검증
6. 웹 보강 결과에 출처, 확인 시각, confidence를 저장
7. 관리자 검수 전 `web_low` 데이터를 gold와 구분

완료 기준:

- 지원 이미지 형식과 최대 크기가 문서화되고 서버에서 검증됨
- 라벨 골드셋 기준 필드별 추출 정확도 report 확보
- 외부 API 장애 시 정해진 시간 안에 fallback 응답
- 요청당 AI 비용과 실패율을 관측 가능

### 단계 5 — 향미 우주 DB 통합

상태: 15축 벡터와 3D 임베더 코드 존재, 운영 모델 미검증.

구현 순서:

1. UMAP을 운영 의존성에 포함할지 PCA를 표준으로 삼을지 결정
2. 고정 코퍼스로 향미 모델을 재학습하고 artifact 버전 부여
3. 전체 상품 `flavor_coord` backfill 작업 작성
4. pgvector HNSW 또는 IVFFlat 인덱스 성능 비교
5. 신규 상품은 고정 모델의 `transform`만 사용
6. 모델 버전이 바뀔 때 전체 좌표 재계산과 롤백 절차 구성

완료 기준:

- 같은 모델 버전에서 동일 입력 좌표가 재현됨
- 전체 상품 좌표 backfill 성공
- 근접 향미 검색 정확도와 latency 기준 충족
- 모델 artifact와 DB 좌표 버전이 일치

### 단계 6 — 배포 기반 구축

상태: 미착수.

블루프린트는 EC2 + Docker + Caddy + RDS PostgreSQL을 목표로 제시한다. 실제 생성 전 계정의 현재 비용 정책과 예상 사용량을 다시 확인하고 최종 구성을 확정한다.

구현 순서:

1. staging과 production 환경 분리
2. Dockerfile, production compose 또는 배포 정의 작성
3. 관리형 PostgreSQL과 private network/security group 구성
4. Secret Manager 연결
5. 도메인, TLS, reverse proxy와 timeout 구성
6. 배포 전에 자동 migration 실행
7. 로그, 오류 추적, uptime, DB/AI 지표 구성
8. backup과 복구 절차 검증
9. 최소 권한 IAM과 운영 접근 절차 정리

완료 기준:

- 공개 HTTPS URL에서 `/health`와 Swagger 접근 정책이 의도대로 동작
- DB는 API 실행 환경에서만 접근 가능
- 새 배포와 rollback 절차가 문서화되고 재현 가능
- 백업에서 복구하는 실제 연습 완료
- 로그에 Secret, OAuth code, token, 이미지 원문이 남지 않음

### 단계 7 — Android 통합과 출시 준비

상태: API 계약 전달 완료, 운영 URL 미정.

구현 순서:

1. 운영 API Base URL과 provider callback URI 확정
2. 현재 브라우저 흐름의 Google Web client/Kakao REST 키와 redirect 설정 완료 (네이티브 SDK 도입 시 Android client/키 해시 별도 검토)
3. 프론트의 PKCE, `state`, 보안 토큰 저장 검수
4. 인증, 스캔, 조회, 향미 API의 staging E2E 테스트
5. 네트워크 오류, code 만료, token 만료, 이메일 미제공 UX 확인
6. API 버전과 오류 코드를 프론트와 동결
7. 출시 전 부하·비용·보안 점검

완료 기준:

- 실제 release 서명 앱에서 Google/Kakao 로그인 성공
- 앱 재시작, token 갱신, 로그아웃이 안정적으로 동작
- 스캔부터 상품 결과까지 staging E2E 성공
- 프론트와 백엔드가 같은 API 명세 버전을 사용

## 8. 우선순위 백로그

### P0 — 다음 배포를 막는 작업

- `products` migration과 CSV import
- CSV 없는 DB 조회 경로
- Refresh Token 절대 만료와 family 재사용 감지
- 운영 OAuth callback/API 도메인 결정
- SMTP 연결
- HTTPS, Secret Manager, CORS allowlist
- 입력 이미지 제한과 오류 처리

### P1 — MVP 품질

- 실제 라벨 이미지 기반 인식 정확도 평가
- 웹 보강 DB upsert와 출처 관리
- 프론트의 v0.2 오류 envelope 처리 통합 검증
- 인증·상품·AI 통합 테스트 확대
- rate limit, 로그 마스킹, 관측 지표
- 전체 기기 로그아웃
- 향미 모델/좌표 버전 관리

### P2 — 운영 최적화

- 텍스트 embedding과 PostgreSQL FTS 비교
- pgvector 인덱스 튜닝
- 관리자 데이터 검수 기능
- 자동 배포와 무중단/rollback 개선
- AI 결과 캐시와 비용 최적화

## 9. 테스트 전략

현재 자동 테스트 43개는 이메일 가입·인증·재발송·로그인, 소셜 신규/기존 사용자, 비활성 계정, refresh/logout, redirect 허용 목록, CORS, 공통 오류·OpenAPI, 운영 설정, SMTP 실패와 PKCE verifier 전달을 다룬다. DB는 SQLite로 격리하고 외부 provider/SMTP 호출은 대체하므로 실제 수신·PKCE·App Link 검증을 대신하지 않는다. 앞으로는 다음 계층으로 확장한다.

| 계층 | 대상 | 원칙 |
|---|---|---|
| 단위 테스트 | 정규화, 점수 계산, 토큰 보안, 오류 매핑 | 외부 서비스 없이 빠르게 실행 |
| DB 통합 테스트 | migration, repository, refresh 회전, account linking | PostgreSQL/pgvector에서 실행 |
| 계약 테스트 | 모든 요청·응답 schema와 오류 code | 프론트 명세 변경 감지 |
| 외부 연동 테스트 | Google, Kakao, SMTP, Anthropic | staging에서 제한적으로 실행 |
| E2E | Android 로그인 → 스캔 → 상품 결과 | release 후보마다 핵심 경로 실행 |
| 성능 테스트 | 검색 p95, 이미지 처리 시간, 동시 refresh | 배포 전 목표치와 함께 기록 |

CI에서는 외부 실계정 Secret 없이 fake provider로 결정적 테스트를 유지하고, staging 검증만 실제 provider를 사용한다.

## 10. API와 코드 구조 개선 방향

현재 `api.py`에 기존 상품/향미 엔드포인트가 모여 있고 인증만 별도 router로 분리되어 있다. 기능을 추가하기 전에 다음 구조로 점진적으로 분리한다.

```text
bottleuniverse/
  api.py
  core/           # 설정, DB, 오류, 로깅
  auth/           # 사용자와 인증
  products/       # 상품 model/repository/service/router
  scan/           # 이미지 검증과 라벨 추출
  flavor/         # 향미 벡터와 좌표
  integrations/   # Google, Kakao, SMTP, Anthropic adapter
```

리팩터링 원칙:

- router는 입력 검증과 HTTP 응답 변환만 담당한다.
- service는 업무 규칙을 담당한다.
- repository는 SQL과 영속화를 담당한다.
- 외부 provider는 adapter로 감싸 테스트에서 교체한다.
- 설정은 하나의 typed settings에서 관리한다.
- 새 기능은 `/v1` 경로를 사용하고 기존 경로 변경은 프론트와 합의 후 호환 기간을 둔다.

## 11. 주요 결정과 미정 항목

| 결정 | 선택지 | 제안 |
|---|---|---|
| 운영 API/인증 도메인 | 단일 API 도메인 또는 인증 전용 도메인 | MVP는 단일 API 도메인 |
| Android OAuth callback | HTTPS App Link 확정 | 앱이 code/state 수신·검증 후 백엔드 POST. 운영 호스트·URI 미정 |
| OAuth state 책임 | 프론트 생성·검증 확정 | 백엔드 callback API 추가 없이 기존 요청 유지 |
| 이메일 인증 링크 | 개발 custom scheme, 운영 HTTPS App Link | 운영 호스트·`/auth/verify-email` 라우팅·intent filter 설정 필요 |
| API 오류 envelope | v0.2 `{error:{code,message}}` 적용 완료 | 프론트 처리와 통합 검증 |
| Refresh 세션 정책 | 30일 sliding만 또는 idle+absolute | idle 30일 + absolute 90일 |
| 메일 서비스 | SMTP, SES, 트랜잭션 메일 SaaS | 배포 환경과 비용 확인 후 선택 |
| 검색 | PostgreSQL FTS 또는 text embedding | FTS + 기존 rerank부터 시작 |
| 향미 검색 인덱스 | HNSW 또는 IVFFlat | 데이터 적재 후 benchmark로 결정 |
| 이미지 저장 | 미저장 또는 객체 스토리지 | MVP 기본 미저장 |
| 배포 | EC2 직접 운영 또는 관리형 컨테이너 | 예상 비용·운영 부담 확인 후 결정 |

## 12. 바로 착수할 작업 순서

인증 연동은 먼저 변경사항·v0.2 명세 공유 → 개발용 redirect URI 콘솔 등록 → 프론트/백엔드 client ID 대조·서버 기동 → Expo Web E2E를 진행한다. 도메인 개설 전에도 이 경로를 검증할 수 있다. 아래는 그와 함께 진행할 상품·운영 구현 순서다.

1. `0002_products` migration과 작은 fixture를 만든다.
2. CSV import 명령과 검증 report를 만든다.
3. Product repository를 추가하고 `/lookup`을 DB 후보조회로 바꾼다.
4. 동시에 인증의 절대 만료와 token family 재사용 감지를 보강한다.
5. 확정된 패키지명 `com.bottleuniverse.app`과 App Link 구조에 맞춰 운영 도메인·URI·release/Play 서명 지문을 설정한다.
6. SMTP와 staging Secret을 연결한다.
7. 이미지 입력 제한과 실제 Claude Vision 테스트를 추가한다.
8. staging 배포 후 Android E2E로 인증 → 스캔 → 상품 조회를 검증한다.

이 순서에서는 먼저 데이터 기반을 완성하고 그 위에서 AI와 배포를 검증한다. 상품 DB 없이 AI 정확도나 서버 성능을 먼저 조정하면 실제 병목과 품질을 판단하기 어렵다.
