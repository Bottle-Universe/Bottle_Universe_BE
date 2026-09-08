# Bottle Universe Backend

Bottle Universe의 FastAPI 백엔드입니다. 기존 라벨 인식·상품 매칭·향미 기능과 회원 인증 API를 포함합니다.

## 문서

- [백엔드 현황 및 구현 로드맵](docs/backend-status-and-roadmap.md)
- [소셜 로그인 연동 명세](docs/social-login-api.md)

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

상품 CSV가 없어도 인증 API와 `/health`는 기동합니다. 이때 `/health`는 `degraded`이고 기존 검색·스캔 API는 준비되지 않습니다.

## 인증 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/v1/auth/email/signup` | 이메일 가입 및 인증 메일 발송 |
| POST | `/v1/auth/email/resend` | 인증 메일 재발송 |
| POST | `/v1/auth/email/verify` | 이메일 인증 후 토큰 발급 |
| POST | `/v1/auth/email/login` | 이메일·비밀번호 로그인 |
| POST | `/v1/auth/oauth/google` | Google authorization code 로그인/가입 |
| POST | `/v1/auth/oauth/kakao` | Kakao authorization code 로그인/가입 |
| POST | `/v1/auth/refresh` | refresh token 회전 및 재발급 |
| POST | `/v1/auth/logout` | refresh session 폐기 |
| GET | `/v1/auth/me` | 현재 사용자 조회 |

이메일 가입과 소셜 신규 가입은 2~20자의 고유 닉네임을 받습니다. 닉네임에는 한글, 영문, 숫자, 밑줄을 사용할 수 있으며 유니코드 정규화와 영문 대소문자 무시 기준으로 중복을 막습니다. 기존 소셜 사용자의 로그인 요청에서는 닉네임을 생략할 수 있습니다.

비밀번호는 Argon2로 해시합니다. 이메일 인증 토큰과 refresh token은 원문을 저장하지 않고 SHA-256 digest만 저장합니다. access token은 15분 JWT이고 refresh token은 기본 30일이며 사용할 때마다 교체됩니다.

소셜 로그인에서 앱은 provider의 authorization code, 등록한 `redirect_uri`, PKCE를 썼다면 `code_verifier`를 서버에 전달합니다. 서버가 provider secret으로 코드를 교환하고 사용자 프로필을 확인합니다. Google과 Kakao 개발자 콘솔의 redirect URI는 앱이 실제로 보내는 값과 완전히 같아야 합니다.

로컬에서는 `EMAIL_BACKEND=console`이므로 인증 URL이 서버 로그에 출력됩니다. 운영 환경은 `EMAIL_BACKEND=smtp`와 SMTP 환경변수를 설정해야 합니다. 운영 환경에서는 32자 이상의 무작위 `JWT_SECRET`을 사용해야 합니다.

## 검증

```bash
pytest
```

테스트는 SQLite 격리 DB와 가짜 소셜 프로필을 사용하므로 실제 메일·Google·Kakao 호출을 만들지 않습니다.
