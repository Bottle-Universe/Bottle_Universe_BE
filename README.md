# Bottle Universe Backend

Bottle Universe의 FastAPI 백엔드입니다. 기존 라벨 인식·상품 매칭·향미 기능과 회원 인증 API를 포함합니다.

## 문서

- [백엔드 현황 및 구현 로드맵](docs/backend-status-and-roadmap.md)
- [상품 DB 적재·조회 실행 가이드](docs/product-catalog.md)
- [사용자 리뷰·향미 집계 명세](docs/reviews-flavor-api.md)
- [현재 구현된 DB ERD와 전체 컬럼 설명](docs/database-current-schema.md)
- [현재 DB Mermaid ERD 원본](docs/database-current-erd.mmd)
- [전체 데이터베이스 구성 계획](docs/database-design-plan.md)
- [데이터베이스 스펙 v0.1](docs/database-spec.md)
- [Mermaid ERD 원본](docs/database-erd.mmd)
- [소셜 로그인 연동 명세](docs/social-login-api.md)
- [이메일 가입·인증 명세](docs/email-auth-api.md)
- [인증 연동 남은 작업 체크리스트](docs/auth-integration-checklist.md)
- [프론트 전달용 인증 연동 문서 v0.2](docs/frontend-auth-handoff.md)

## 로컬 실행

Python 3.9 이상과 Docker가 필요합니다.

```bash
cp .env.example .env
docker compose up -d postgres
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
alembic upgrade head
uvicorn bottleuniverse.api:app --reload
```

API는 PostgreSQL 상품 저장소를 사용하며 시작할 때 CSV나 전체 상품 인덱스를 메모리에 적재하지 않습니다. `alembic upgrade head` 후 아래 명령으로 상품을 적재합니다. CSV는 로컬 입력이며 Git·Docker 이미지에는 포함하지 않습니다.

```bash
python -m bottleuniverse.products.import_csv --input /path/to/catalog.csv --report reports/validation.json --dry-run
python -m bottleuniverse.products.import_csv --input /path/to/catalog.csv --report reports/import.json
```

DB가 비어 있거나 사용할 수 없으면 `/health`는 `degraded`, 검색·스캔은 `503 catalog_unavailable`을 반환합니다. 상품이 적재되면 CSV 없이 API를 기동할 수 있습니다. `/health`의 `ok`는 상품 저장소 준비 상태이며 AI·향미 모델의 준비 여부는 별도 필드를 확인합니다.

## 인증 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/v1/auth/email/signup` | 이메일 가입 및 인증 메일 발송 |
| POST | `/v1/auth/email/resend` | 인증 메일 재발송 |
| POST | `/v1/auth/email/verify` | 이메일 인증 후 토큰 발급 |
| POST | `/v1/auth/email/login` | 이메일·비밀번호 로그인 |
| POST | `/v1/auth/oauth/google` | Google authorization code 로그인/가입 |
| POST | `/v1/auth/oauth/kakao` | Kakao authorization code 로그인/가입 |
| POST | `/v1/auth/oauth/apple` | Apple identity token·authorization code 로그인/가입 |
| POST | `/v1/auth/refresh` | refresh token 회전 및 재발급 |
| POST | `/v1/auth/logout` | refresh session 폐기 |
| GET | `/v1/auth/me` | 현재 사용자 조회 |
| DELETE | `/v1/auth/me` | 회원 탈퇴(연관 데이터 삭제·토큰 폐기·Apple revoke/Kakao unlink) |

이메일 가입과 소셜 신규 가입은 2~20자의 고유 닉네임을 받습니다. 닉네임에는 한글, 영문, 숫자, 밑줄을 사용할 수 있으며 유니코드 정규화와 영문 대소문자 무시 기준으로 중복을 막습니다. 기존 소셜 사용자의 로그인 요청에서는 닉네임을 생략할 수 있습니다.

비밀번호는 Argon2로 해시합니다. 이메일 인증 토큰과 refresh token은 원문을 저장하지 않고 SHA-256 digest만 저장합니다. access token은 15분 JWT이고 refresh token은 기본 30일이며 사용할 때마다 교체됩니다.

소셜 로그인에서 앱은 provider의 authorization code, 등록한 `redirect_uri`, PKCE를 썼다면 `code_verifier`를 서버에 전달합니다. 서버가 provider secret으로 코드를 교환하고 사용자 프로필을 확인합니다. Google과 Kakao 개발자 콘솔의 redirect URI는 앱이 실제로 보내는 값과 완전히 같아야 합니다.

기존 소셜 사용자가 닉네임을 동봉해도 기존 닉네임을 유지합니다. 비활성 계정은 소셜 이메일 연결, 로그인, 갱신과 사용자 조회에서 차단합니다. v0.2부터 오류 본문은 `{"error":{"code":"stable_error_code","message":"..."}}`로 통일했습니다. 요청 검증 오류는 입력 원문을 포함하지 않습니다.

로컬에서는 `EMAIL_BACKEND=console`이므로 인증 URL이 서버 로그에 출력됩니다. 개발 기본 링크는 `bottleuniverse://verify?token=...`이고, Android 앱이 토큰을 받아 `/v1/auth/email/verify`에 POST합니다. 메일 링크는 `EMAIL_VERIFICATION_URL`로 지정합니다. 운영 환경은 HTTPS App Link와 `EMAIL_BACKEND=smtp`·SMTP 설정이 필요하며 개발 JWT secret을 사용할 수 없습니다.

`GOOGLE_REDIRECT_URIS`, `KAKAO_REDIRECT_URIS`, `CORS_ALLOWED_ORIGINS`는 JSON 배열 환경변수입니다. 개발 기본값은 기존 Swagger callback과 provider별 `http://localhost:8081/oauth/{provider}/callback`, CORS는 `http://localhost:8081`입니다. 설정한 목록은 기본값을 대체하고, 허용되지 않은 redirect URI는 provider 교환 전에 `400 invalid_redirect_uri`로 거절합니다. production에는 localhost 기본값을 추가하지 않습니다. 환경변수를 변경하면 서버를 재시작해야 합니다.

## 리뷰·향미 집계 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/v1/products/{product_id}/reviews` | 상품 리뷰 목록(커서) |
| POST | `/v1/products/{product_id}/reviews` | 리뷰 작성(짧은 리뷰 또는 긴 리뷰). 로그인 필요 |
| GET·PUT·DELETE | `/v1/products/{product_id}/reviews/me` | 내 리뷰 조회·교체·삭제 |
| POST | `/v1/products/{product_id}/reviews/me/analysis/retry` | 분석 실패한 내 긴 리뷰 재분석 요청 |
| GET | `/v1/users/me/reviews` | 내 리뷰 목록 |
| GET | `/v1/products/{product_id}/flavor` | 15개 항목별 평균·평가 수, 리뷰 부족·AI 포함 표시 |
| GET | `/v1/products/{product_id}/recommendations` | 향미가 비슷한 상품 추천(추천 이유, 리뷰 부족·AI 포함·다른 주종 표시) |

별점·만족도는 받지 않습니다. 짧은 리뷰는 항목별 0~10 정수이며 미입력은 `null`입니다. 세 출처(짧은 리뷰·긴 리뷰 LLM 추출·상품 AI)를 같은 가중치로 `합계/평가 수` 집계합니다. 추천 규칙과 기준값은 [명세 9절](docs/reviews-flavor-api.md#9-상품-기반-추천)을 참고하세요.

긴 리뷰는 별도 작업자가 Claude로 분석합니다. API 서버와 같은 `DATABASE_URL`과 Anthropic 자격 증명이 필요합니다. 모델·재시도 설정은 `.env.example`의 `REVIEW_ANALYSIS_*`를 참고하세요. BizRouter 같은 Anthropic 호환 게이트웨이를 쓰려면 `REVIEW_ANALYSIS_BASE_URL`과 `BIZROUTER_API_KEY`를 설정합니다([명세 7절](docs/reviews-flavor-api.md#bizrouter-경유-선택)).

리뷰·향미 데이터는 내보낸 데이터셋으로 교체합니다: `python -m bottleuniverse.reviews.import_export --dir <폴더> --dry-run` 후 같은 명령에서 `--dry-run`을 빼고 실행([명세 10절](docs/reviews-flavor-api.md#10-내보낸-데이터셋으로-교체-2026-11-21)). 상품 AI 향미 점수 파일은 `python -m bottleuniverse.reviews.import_product_flavor --input data/flavor/manual_product_flavor_v1.json`로 적재합니다([명세 8절](docs/reviews-flavor-api.md#8-상품-ai-향미-점수)).

```bash
python -m bottleuniverse.reviews.worker          # 계속 실행
python -m bottleuniverse.reviews.worker --once   # 쌓인 것만 처리하고 종료
``` 기준값은 `FLAVOR_MIN_USER_REVIEWS`, `RECOMMEND_MIN_COMMON_AXES`(기본 3)로 조정합니다.

## 검증

```bash
pytest
```

인증 테스트는 SQLite 격리 DB와 가짜 소셜 프로필을 사용하므로 실제 메일·Google·Kakao 호출을 만들지 않습니다. 상품·리뷰 PostgreSQL 통합 테스트는 `TEST_DATABASE_URL`을 명시해야 실행되며, 해당 DB 안에 고유 임시 스키마를 만들고 종료 시 제거합니다. 별도 테스트 DB를 사용하세요. CI에서는 일회용 PostgreSQL 서비스에서 모두 실행합니다.

```bash
TEST_DATABASE_URL=postgresql+psycopg://bottle:bottle@localhost:55435/catalog_test pytest -q
python tools/verify_catalog.py --report reports/catalog-api-check.json
```

## 개발 컨벤션

### 브랜치와 Pull Request

- `main`은 실행 가능한 상태를 유지하고 기능 작업은 별도 브랜치에서 진행합니다.
- 브랜치 이름은 `<type>/<짧은-설명>` 형식을 사용합니다.
  - 예: `feat/product-search`, `fix/refresh-rotation`, `docs/oauth-guide`
- 하나의 PR에는 하나의 목적만 담고, API 변경과 무관한 대규모 정리를 섞지 않습니다.
- PR 설명에는 변경 이유, 주요 동작, API·DB·환경변수 영향, 검증 결과를 기록합니다.
- API 요청·응답이 바뀌면 관련 Markdown 명세와 Swagger schema를 같은 PR에서 수정합니다.
- DB schema가 바뀌면 SQLAlchemy model과 Alembic migration을 같은 PR에 포함합니다.

### 커밋

커밋 메시지는 `<type>: <영문 요약>` 형식을 사용합니다. 요약은 명령형 현재시제로 작성하고 마침표를 붙이지 않습니다.

| type | 용도 | 예시 |
|---|---|---|
| `feat` | 사용자에게 보이는 기능 추가 | `feat: require unique nickname on signup` |
| `fix` | 버그 수정 | `fix: reject reused refresh tokens` |
| `refactor` | 외부 동작을 바꾸지 않는 구조 개선 | `refactor: extract product repository` |
| `test` | 테스트 추가·수정 | `test: cover social account linking` |
| `docs` | 문서만 변경 | `docs: describe OAuth callback flow` |
| `chore` | 설정, 의존성, 개발 도구 작업 | `chore: update Python dependencies` |
| `ci` | CI workflow 변경 | `ci: run migrations on PostgreSQL` |

- 논리적으로 독립된 변경은 별도 커밋으로 나눕니다.
- 테스트가 깨진 중간 상태, Secret, 개인 `.env`, 실제 OAuth code와 token은 커밋하지 않습니다.
- 이미 공유되거나 배포된 migration 파일은 수정하지 않고 새 revision을 추가합니다.

### Python 코드

- Python 3.9 이상과 타입 힌트를 기준으로 작성합니다.
- 들여쓰기는 공백 4칸, 함수·변수·모듈은 `snake_case`, 클래스는 `PascalCase`, 상수는 `UPPER_SNAKE_CASE`를 사용합니다.
- router는 HTTP 입력·출력, service는 업무 규칙, repository는 DB 접근, adapter는 외부 서비스 연동을 담당합니다.
- 광범위한 `except Exception`은 외부 API fallback 경계에서만 사용하고 내부 오류를 조용히 숨기지 않습니다.
- 로그에는 비밀번호, Secret, authorization code, access/refresh token과 이미지 원문을 남기지 않습니다.

### API

- 새 공개 API는 `/v1` 아래에 추가하고 JSON 필드는 `snake_case`를 사용합니다.
- 인증이 필요한 API는 `Authorization: Bearer <access_token>`을 사용합니다.
- 업무·요청 검증 오류는 `{"error": {"code": "stable_error_code", "message": "..."}}` 형식으로 반환합니다. 프론트는 `code`로 분기하고 검증 오류에 입력 원문을 포함하지 않습니다.
- HTTP status는 성공 `200/201/202`, 입력 오류 `400/422`, 인증 `401`, 권한 `403`, 충돌 `409`, 일시적 서비스 불가 `503`을 사용합니다.
- 기존 요청·응답 필드를 변경하거나 제거할 때는 프론트 담당자와 계약을 먼저 갱신합니다.

### 데이터베이스와 환경변수

- DB 변경은 Alembic으로만 관리하고 운영 DB에서 수동 DDL을 실행하지 않습니다.
- migration은 빈 DB의 `upgrade head`와 기존 revision에서의 upgrade를 모두 검증합니다.
- 설정은 환경변수로 주입하고 `.env.example`에는 변수 이름과 안전한 예시만 기록합니다.
- Client Secret, JWT Secret, DB 비밀번호와 운영 키는 배포 환경의 Secret Manager에 저장합니다.

### 완료 기준

변경을 완료하기 전에 다음을 확인합니다.

```bash
git diff --check
.venv/bin/pytest -q
.venv/bin/alembic upgrade head
```

- 새 동작을 검증하는 의미 있는 테스트가 통과해야 합니다.
- migration과 OpenAPI 문서가 실제 코드와 일치해야 합니다.
- `git status`에 의도하지 않은 파일이나 비밀값이 없어야 합니다.
- 사용자 또는 프론트에 영향을 주는 변경은 관련 문서에 반영해야 합니다.
