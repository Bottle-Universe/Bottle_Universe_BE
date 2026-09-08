# Bottle Universe 소셜 로그인 연동 명세

- 문서 버전: 0.1
- 작성일: 2026-09-08
- 대상: 인프라 담당자, Android 프론트엔드 담당자
- 백엔드 저장소: `Bottle-Universe/Bottle_Universe_BE`
- 현재 상태: 백엔드 미배포, 로컬 개발 환경에서 API 제공

## 1. 현재 구현 상태

백엔드는 Google과 Kakao의 OAuth 2.0 authorization code를 받아 provider 토큰과 사용자 프로필로 교환한 뒤 Bottle Universe의 access token과 refresh token을 발급한다.

| 항목 | 상태 |
|---|---|
| Google 클라이언트 설정 및 토큰 서버 통신 | 확인 완료 |
| Google 로컬 실계정 전체 흐름 | 성공 (`POST /v1/auth/oauth/google` 200) |
| Kakao 로컬 실계정 전체 흐름 | 성공 (`POST /v1/auth/oauth/kakao` 200) |
| 소셜 계정 생성 및 재로그인 자동 테스트 | 통과 |
| 가입 요청의 고유 닉네임 검증 | 구현 완료 |
| PostgreSQL 인증 테이블 마이그레이션 | 로컬 적용 완료 |
| 운영 서버 및 운영 도메인 | 미정 |

로컬 Swagger는 백엔드 실행 후 `http://localhost:8000/docs`에서 확인할 수 있다.

## 2. 전체 로그인 흐름

```mermaid
sequenceDiagram
    participant U as 사용자
    participant A as Android 앱
    participant P as Google/Kakao
    participant B as Bottle Universe API
    participant D as PostgreSQL

    U->>A: 소셜 로그인 선택
    A->>A: state와 PKCE 사용 시 verifier/challenge 생성
    A->>P: Authorization 요청
    P->>U: 로그인 및 동의
    P-->>A: redirect_uri로 code와 state 반환
    A->>A: state 검증
    A->>B: code, redirect_uri, 선택적 code_verifier 전송
    B->>P: code를 provider token으로 교환
    B->>P: 사용자 프로필 조회
    B->>D: 사용자/소셜 계정 조회 또는 생성
    B-->>A: Bottle Universe access/refresh token 반환
```

`state`는 프론트가 생성하고 callback에서 반드시 비교한다. 현재 백엔드 요청에는 `state` 필드가 없으므로 프론트 검증을 통과한 code만 백엔드에 전송한다.

`code_verifier`는 authorization 요청에서 PKCE code challenge를 사용한 경우에만 전송한다. PKCE를 사용하지 않았다면 필드 자체를 생략한다. 임의 문자열이나 Swagger 기본값인 `"string"`을 보내면 provider가 code 교환을 거절한다.

## 3. API 공통 규칙

| 구분 | 값 |
|---|---|
| 로컬 Base URL | `http://localhost:8000` |
| 운영 Base URL | 인프라 확정 필요. 예: `https://api.<서비스도메인>` |
| Content-Type | `application/json` |
| 인증 헤더 | `Authorization: Bearer <access_token>` |
| access token | JWT HS256, 기본 유효기간 15분 |
| refresh token | 불투명 토큰, 기본 유효기간 30일, 갱신 시 회전 |

운영 환경에서는 HTTPS만 허용한다. authorization code, provider token, Bottle Universe token을 URL query, 분석 이벤트, 오류 수집 도구 또는 일반 로그에 남기지 않는다.

## 4. Google 로그인/가입

### `POST /v1/auth/oauth/google`

Google에서 받은 일회용 authorization code를 Bottle Universe 토큰으로 교환한다. 최초 호출은 회원가입과 로그인을 함께 처리하고, 이후 동일 Google 계정으로 호출하면 기존 사용자를 반환한다.

요청:

```json
{
  "code": "authorization-code-from-google",
  "redirect_uri": "https://<프론트인증도메인>/oauth/google/callback",
  "nickname": "BottleFriend"
}
```

PKCE를 사용한 요청:

```json
{
  "code": "authorization-code-from-google",
  "redirect_uri": "https://<프론트인증도메인>/oauth/google/callback",
  "code_verifier": "authorization-request에서-사용한-원본-verifier",
  "nickname": "BottleFriend"
}
```

요청 필드:

| 필드 | 타입 | 필수 | 설명 |
|---|---|---:|---|
| `code` | string | O | Google이 callback으로 전달한 일회용 authorization code |
| `redirect_uri` | string | O | authorization 요청에 사용한 값과 완전히 동일해야 함 |
| `code_verifier` | string | X | PKCE를 사용한 경우에만 원본 verifier 전송, 최대 256자 |
| `nickname` | string | 신규 가입 시 O | 2~20자 고유 닉네임. 기존 소셜 계정 로그인에서는 생략 가능 |

## 5. Kakao 로그인/가입

### `POST /v1/auth/oauth/kakao`

Kakao에서 받은 일회용 authorization code를 Bottle Universe 토큰으로 교환한다. 최초 호출은 회원가입과 로그인을 함께 처리한다.

요청:

```json
{
  "code": "authorization-code-from-kakao",
  "redirect_uri": "https://<프론트인증도메인>/oauth/kakao/callback",
  "nickname": "BottleFriend"
}
```

필드 규칙은 Google API와 같다. Kakao 로그인에서 PKCE를 적용했다면 동일하게 `code_verifier`를 추가한다.

## 6. 소셜 로그인 성공 응답

Google과 Kakao의 성공 응답은 같다.

```json
{
  "access_token": "bottle-universe-access-token",
  "refresh_token": "bottle-universe-refresh-token",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "UUID",
    "email": "user@example.com",
    "display_name": "사용자 이름",
    "nickname": "BottleFriend",
    "is_email_verified": true
  }
}
```

Kakao에서 이메일 제공 동의를 받지 않았거나 유효한 이메일을 제공하지 않으면 `email`은 `null`, `is_email_verified`는 `false`일 수 있다. 닉네임은 모든 사용자에게 존재한다.

계정 연결 규칙:

1. 동일 provider와 provider 사용자 ID가 존재하면 기존 계정으로 로그인한다.
2. provider가 검증한 이메일이 기존 Bottle Universe 계정과 같으면 해당 계정에 소셜 계정을 연결한다.
3. 검증된 이메일이 없으면 가입 요청의 고유 닉네임으로 이메일이 없는 새 사용자를 생성할 수 있다.

## 7. 토큰 사용 API

### 내 정보 조회

`GET /v1/auth/me`

```http
Authorization: Bearer <access_token>
```

성공 응답:

```json
{
  "id": "UUID",
  "email": "user@example.com",
  "display_name": "사용자 이름",
  "nickname": "BottleFriend",
  "is_email_verified": true
}
```

### 토큰 갱신

`POST /v1/auth/refresh`

```json
{
  "refresh_token": "현재-refresh-token"
}
```

성공 시 로그인 응답과 같은 형식으로 새 access token과 새 refresh token을 반환한다. 기존 refresh token은 즉시 폐기되므로 프론트는 응답을 원자적으로 저장해야 한다.

### 로그아웃

`POST /v1/auth/logout`

```json
{
  "refresh_token": "현재-refresh-token"
}
```

성공 응답:

```json
{
  "message": "logged_out"
}
```

## 8. 오류 응답

오류 본문은 FastAPI의 `detail` 안에 서비스 오류 코드가 들어간다.

```json
{
  "detail": {
    "code": "oauth_exchange_failed",
    "message": "OAuth token exchange failed"
  }
}
```

| HTTP | code 또는 유형 | 프론트 처리 |
|---:|---|---|
| 401 | `oauth_exchange_failed` | code 만료·재사용, redirect URI 불일치, 잘못된 PKCE 여부 확인 후 provider 로그인부터 다시 시작 |
| 401 | `missing_access_token` | 로그인 화면으로 이동 |
| 401 | `invalid_access_token` | refresh를 한 번 시도하고 실패하면 로그인 화면으로 이동 |
| 401 | `invalid_refresh_token` | 로컬 토큰 삭제 후 로그인 화면으로 이동 |
| 403 | `user_unavailable` | 사용 불가 계정 안내 후 로컬 토큰 삭제 |
| 409 | `social_account_conflict` | 일반 오류 안내 후 서버 로그 확인 요청 |
| 409 | `nickname_already_taken` | 다른 닉네임 입력 요청 |
| 422 | `nickname_required` | 소셜 신규 가입 요청에 닉네임을 포함한 뒤 새 authorization code로 다시 요청 |
| 422 | `invalid_nickname` | 2~20자 한글·영문·숫자·밑줄 규칙 안내 |
| 422 | 요청 검증 오류 | 필수 필드, JSON 문법, 길이 확인. provider 로그인 재시도 전에 요청 구성부터 수정 |

authorization code는 짧게 유효하고 한 번만 사용할 수 있다. 실패 후에는 새 provider 로그인을 시작해 새 code를 받는 것을 기본 정책으로 한다.

## 9. Android 프론트 담당자 전달 사항

### 개발 전에 확정할 값

- Android `applicationId`/패키지명
- debug, release, Play App Signing의 SHA-1/SHA-256 인증서 지문
- 운영 OAuth callback URI
- Android App Link를 쓸 경우 callback 도메인과 `assetlinks.json` 소유 주체
- Google/Kakao에서 요청할 사용자 동의 항목

### 구현 체크리스트

1. provider SDK 또는 시스템 브라우저로 authorization code flow를 시작한다.
2. 매 로그인마다 예측 불가능한 `state`를 생성하고 callback에서 검증한다.
3. PKCE를 사용한다면 verifier를 안전하게 임시 보관하고 challenge는 `S256`을 사용한다.
4. callback의 `code`를 URL decode한 뒤 백엔드로 한 번만 전송한다.
5. `redirect_uri`는 provider authorization 요청에 사용한 문자열과 동일하게 전송한다.
6. access token은 짧게 보관하고 refresh token은 Android Keystore 기반 암호화 저장소에 보관한다.
7. 소셜 가입 화면은 provider 인증 전에 닉네임을 받고 OAuth API 요청에 함께 전송한다. 기존 사용자 로그인은 닉네임을 생략한다.
8. API가 401을 반환하면 refresh를 동시에 여러 번 호출하지 않도록 단일 갱신 흐름을 둔다.
9. refresh 성공 시 access/refresh token 두 값을 함께 교체한다.
10. 로그아웃 성공 여부와 관계없이 기기에서 두 토큰을 제거한다.
11. code, verifier, provider token, Bottle Universe token을 Logcat과 오류 리포트에 기록하지 않는다.

Android 앱은 CORS의 적용 대상이 아니지만, 개발 중 웹 화면이나 Expo Web을 함께 사용하면 해당 origin을 인프라 담당자에게 전달해야 한다.

## 10. Google Console 설정

인프라와 프론트가 다음 두 클라이언트의 역할을 구분한다.

| 클라이언트 | 용도 | 필요한 값 |
|---|---|---|
| Android OAuth client | 설치된 Android 앱 식별 | 패키지명, SHA-1 인증서 지문 |
| Web application OAuth client | 백엔드 authorization code 교환 | Client ID, Client Secret, 승인된 redirect URI |

필수 작업:

- OAuth 동의 화면 앱 이름, 지원 이메일, 개인정보처리방침을 운영 정보로 설정
- 개발 중이면 테스트 사용자 등록, 출시 시 게시 상태와 검증 요구 여부 확인
- 필요한 scope는 우선 `openid`, `email`, `profile`로 제한
- 운영 callback URI를 Web client의 승인된 redirect URI에 정확히 등록
- backend 환경변수 `GOOGLE_CLIENT_ID`에는 백엔드 교환에 쓰는 Web client ID 설정
- `GOOGLE_CLIENT_SECRET`은 Secret Manager에만 저장하고 Android 앱에 포함하지 않음

## 11. Kakao Developers 설정

필수 작업:

- 플랫폼의 Android 패키지명과 키 해시 등록
- 카카오 로그인 활성화
- 운영 callback URI를 Redirect URI에 정확히 등록
- 동의 항목에서 닉네임과 이메일의 필수/선택/이용 중 동의 정책 확정
- backend의 `KAKAO_CLIENT_ID`에는 REST API 키 설정
- Client Secret 기능을 활성화했다면 `KAKAO_CLIENT_SECRET`에 같은 값을 저장
- Native App Key와 REST API Key를 혼동하지 않음

이메일은 Kakao 계정과 사용자 동의 상태에 따라 제공되지 않을 수 있다.

## 12. 인프라 담당자 전달 사항

### 필수 환경변수

```dotenv
APP_ENV=production
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:5432/<database>
JWT_SECRET=<최소-32자-이상의-무작위-비밀값>
ACCESS_TOKEN_MINUTES=15
REFRESH_TOKEN_DAYS=30
PUBLIC_APP_URL=https://api.<서비스도메인>
GOOGLE_CLIENT_ID=<google-web-client-id>
GOOGLE_CLIENT_SECRET=<google-web-client-secret>
KAKAO_CLIENT_ID=<kakao-rest-api-key>
KAKAO_CLIENT_SECRET=<활성화한-경우에만>
```

환경변수 실제 값은 저장소, Docker 이미지, CI 로그, 프론트 빌드 설정에 넣지 않는다. 배포 플랫폼의 Secret Manager를 사용하고 운영/스테이징 값을 분리한다.

### 배포 체크리스트

1. PostgreSQL 16을 준비하고 배포 전에 `alembic upgrade head`를 실행한다.
2. API와 OAuth callback 관련 모든 구간에 TLS를 적용한다.
3. 운영 callback URL을 확정해 Google/Kakao 콘솔과 프론트에 동일한 문자열로 전달한다.
4. 현재 `allow_origins=["*"]`인 CORS를 웹 프론트 origin 확정 후 명시적 allowlist로 변경한다.
5. `/v1/auth/oauth/*`와 `/v1/auth/refresh`에 IP·계정 기반 rate limit을 적용한다.
6. reverse proxy와 APM에서 query string과 `Authorization` 헤더를 마스킹한다. OAuth callback URL의 query에는 authorization code가 포함될 수 있다.
7. 애플리케이션 로그에 request body를 남기지 않는다.
8. 운영 배포 후 `/health`, DB 연결, 마이그레이션 revision, provider별 로그인, refresh 회전, logout을 점검한다.
9. JWT secret을 변경하면 기존 access token이 모두 무효화된다는 점을 배포 계획에 반영한다.
10. provider secret 유출 시 즉시 provider 콘솔에서 재발급하고 Secret Manager 값을 교체한다.

## 13. 배포 전 합의가 필요한 항목

현재 API 계약에서 아래 값은 아직 확정되지 않았다.

| 항목 | 결정 주체 | 결정 결과 |
|---|---|---|
| 운영 API Base URL | 인프라 | 미정 |
| Google 운영 callback URI | 인프라 + 프론트 | 미정 |
| Kakao 운영 callback URI | 인프라 + 프론트 | 미정 |
| Android 패키지명 | 프론트 | 미정 |
| debug/release/Play 서명 지문 | 프론트 | 미정 |
| App Link 도메인 및 `assetlinks.json` | 인프라 + 프론트 | 미정 |
| 웹 프론트 CORS origin | 프론트 + 인프라 | 해당 시 미정 |
| Kakao 이메일 미제공 사용자의 추가 정보 입력 UX | 프론트 + 기획 | 미정 |

운영 callback URI가 확정되면 Google/Kakao 콘솔, Android 코드, 백엔드에 전송하는 `redirect_uri`가 모두 동일한지 함께 검수한다.

## 14. 인수 테스트 기준

- Google 신규 사용자 로그인 시 200과 Bottle Universe 토큰을 받는다.
- Kakao 신규 사용자 로그인 시 200과 Bottle Universe 토큰을 받는다.
- 같은 provider 계정으로 재로그인해도 사용자 ID가 바뀌지 않는다.
- 검증된 동일 이메일의 이메일 계정과 소셜 계정이 중복 생성되지 않는다.
- 이메일이 없는 Kakao 사용자도 앱이 오류 없이 처리한다.
- 이메일 가입에서 닉네임이 필수이며 대소문자만 다른 중복 닉네임이 거절된다.
- 소셜 신규 가입 요청은 닉네임을 포함하고 기존 계정 로그인에서는 생략할 수 있다.
- access token으로 `/v1/auth/me`를 조회할 수 있다.
- refresh 후 기존 refresh token은 401, 새 refresh token은 정상 동작한다.
- logout 후 사용한 refresh token은 401을 반환한다.
- 만료·재사용 code와 잘못된 redirect URI는 401로 처리된다.
- 로그와 모니터링 시스템에 code, token, client secret이 남지 않는다.
