# Bottle Universe 소셜 로그인 연동 명세

- 문서 버전: 0.3
- 작성일: 2026-09-08
- 갱신일: 2026-12-19
- 대상: 인프라 담당자, Android·iOS 프론트엔드 담당자
- 백엔드 저장소: `Bottle-Universe/Bottle_Universe_BE`
- 현재 상태: 백엔드 미배포, 로컬 개발 환경에서 API 제공

## 1. 현재 구현 상태

백엔드는 Google과 Kakao의 OAuth 2.0 authorization code를 받아 provider 토큰과 사용자 프로필로 교환한 뒤 Bottle Universe의 access token과 refresh token을 발급한다.

| 항목 | 상태 |
|---|---|
| Google 클라이언트 설정 및 토큰 서버 통신 | 확인 완료 |
| Google 로컬 실계정 전체 흐름 | 성공 (`POST /v1/auth/oauth/google` 200) |
| Kakao 로컬 실계정 전체 흐름 | 성공 (`POST /v1/auth/oauth/kakao` 200) |
| Apple 로그인 (`POST /v1/auth/oauth/apple`) | JWKS(RS256)·nonce 검증, ES256 client secret code 교환, 단위 테스트 통과 (실기기 검증은 Apple `.p8` 키 발급 후 진행) |
| 계정 삭제 (`DELETE /v1/auth/me`) | 연관 데이터 영구 삭제, Apple `/auth/revoke` 필수 호출, Kakao unlink(선택 키 설정 시), 자동 테스트 통과 |
| 소셜 계정 생성 및 재로그인 자동 테스트 | 통과 |
| 가입 요청의 고유 닉네임 검증 | 구현 완료 |
| 기존 계정의 닉네임 동봉 처리 | 요청 스키마 검증 후 무시, 기존 닉네임 유지 |
| 비활성 계정 | 소셜 로그인·이메일 연결·refresh·me에서 차단 |
| 오류 본문 | 공통 `error.code`, `error.message` 적용 |
| provider별 redirect URI 및 CORS 허용 목록 | 환경변수 설정과 서버 검사 구현 |
| Google/Kakao PKCE verifier 전달 | 외부 HTTP 요청을 대체한 자동 테스트 통과, 실제 provider PKCE 검증은 별도 필요 |
| PostgreSQL 인증 테이블 마이그레이션 | 로컬 적용 완료 |
| 운영 서버 및 운영 도메인 | 미정 |

로컬 Swagger는 백엔드 실행 후 `http://localhost:8000/docs`에서 확인할 수 있다.

Google/Kakao 실계정 성공은 이전 로컬 테스트 결과다. 이번 변경 후 Expo Web 및 Android 실기기로 전체 흐름을 다시 검증해야 한다. 이메일 API는 [이메일 가입·인증 명세](email-auth-api.md)를 참고한다.

지금 필요한 개발용 콘솔 등록부터 운영 작업까지의 순서와 담당자는 [인증 연동 체크리스트](auth-integration-checklist.md)를 기준으로 한다. 백엔드 허용 목록 구현 완료와 Google/Kakao 콘솔 등록 완료는 별개다.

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

Android callback은 **HTTPS App Link**로 확정했다. 앱이 code/state를 받은 후 백엔드 POST API를 호출한다. 백엔드는 OAuth callback을 받거나 Bottle Universe 토큰을 딥링크로 전달하지 않는다. Android 패키지명은 `com.bottleuniverse.app`이다.

`code_verifier`는 authorization 요청에서 PKCE code challenge를 사용한 경우에만 전송한다. PKCE를 사용하지 않았다면 필드 자체를 생략한다. 임의 문자열이나 Swagger 기본값인 `"string"`은 전송하지 않는다.

## 3. API 공통 규칙

| 구분 | 값 |
|---|---|
| 로컬 Base URL | `http://localhost:8000` |
| 운영 Base URL | 인프라 확정 필요. 예: `https://api.<서비스도메인>` |
| Content-Type | `application/json` |
| 인증 헤더 | `Authorization: Bearer <access_token>` |
| access token | JWT HS256, 기본 유효기간 15분 |
| refresh token | 불투명 토큰, 기본 유효기간 30일, 갱신 시 회전 |

운영 환경에서는 HTTPS만 허용한다. provider token과 Bottle Universe token을 URL query에 넣지 않는다. code/token은 분석 이벤트, 오류 수집 도구 또는 일반 로그에 남기지 않는다.

provider가 callback query에 넣는 일회용 code/state는 프로토콜상 필요하다. 앱은 처리 후 callback URL을 정리하고, callback 호스트의 접근 로그는 query를 마스킹한다. Bottle Universe 토큰은 JSON 응답으로만 전달한다.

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

기존 소셜 계정 또는 검증된 이메일로 연결되는 기존 계정에서는 동봉한 `nickname`을 무시한다. 다른 사용자가 이미 사용 중인 닉네임을 보내도 기존 계정으로 로그인하며 저장된 닉네임은 바뀌지 않는다. 다만 JSON 타입·2~20자 길이 등의 요청 스키마 검증은 먼저 수행하므로 위반 시 `422 validation_error`를 반환한다.

신규 사용자가 닉네임 없이 요청하면 `422 nickname_required`를 반환한다. 성공 응답에 `is_new_user` 필드는 없다. `nickname_required` 단계에서는 provider code가 이미 교환되었으므로 닉네임 입력 후 새 OAuth 로그인을 시작해야 한다.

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

Kakao의 [공식 OIDC 메타데이터 문서](https://developers.kakao.com/docs/ko/kakaologin/rest-api#oidc-get-metadata)에는 `S256` 지원이 명시되어 있다. 백엔드의 verifier 전달은 자동 테스트로 확인했다. 이전 Kakao 실계정 성공에 PKCE가 포함되었다는 검증 기록은 없으므로, 실제 연동 시 올바른 verifier의 성공과 잘못된 verifier의 거절을 모두 확인한다. scope는 Google 설정을 그대로 복사하지 않고 Kakao 콘솔 동의항목 ID로 구성한다.

## 5-1. Apple 로그인/가입 (iOS)

### `POST /v1/auth/oauth/apple`

iOS `ASAuthorizationAppleIDProvider`(Sign in with Apple)로 받은 `identity_token`과 `authorization_code`를 검증·교환해 Bottle Universe 토큰을 발급한다.

요청:

```json
{
  "identity_token": "<Apple JWT>",
  "authorization_code": "<Apple single-use authorization code>",
  "nonce": "<raw unhashed nonce>",
  "full_name": "홍길동",
  "nickname": "BottleFriend"
}
```

요청 필드:

| 필드 | 타입 | 필수 | 설명 |
|---|---|---:|---|
| `identity_token` | string | O | Apple이 발급한 OIDC JWT (`RS256`). 서버가 Apple JWKS(`https://appleid.apple.com/auth/keys`)로 서명, `iss`, `aud(=APPLE_CLIENT_ID)`, `exp`, `sub`, `nonce`를 검증 |
| `authorization_code` | string | O | 서버가 ES256 client secret JWT로 Apple `/auth/token`과 교환해 `refresh_token`을 저장(추후 계정 삭제 시 `/auth/revoke`에 사용) |
| `nonce` | string | O | 앱이 생성한 원본 nonce 문자열. 앱은 Apple 요청에 `SHA-256 hex(nonce)`를 전달하고 서버는 `identity_token`의 `nonce` claim과 상수 시간 비교 |
| `full_name` | string | X | Apple 최초 로그인 시 제공되는 이름. `display_name` 초기값으로 저장(최대 100자) |
| `nickname` | string | 신규 가입 시 O | 2~20자 고유 닉네임. 기존 계정 로그인에서는 생략 가능 |

처리 규칙:

- Apple `sub`를 사용자 식별자(`social_accounts.provider='apple'`, `provider_subject=sub`)로 사용한다.
- 사설 릴레이 이메일(`privaterelay.appleid.com`)과 이메일 미제공(`email=null`, `is_email_verified=false`)을 모두 허용한다.
- 신규 계정이고 `nickname`이 없으면 `422 nickname_required`를 반환한다. 백엔드는 Apple `/auth/token` 교환 전에 가입 가능 여부와 닉네임을 먼저 검사한다.
- 성공 응답은 Google/Kakao와 동일한 `TokenOut` 형식이다(`provider_refresh_token`은 응답에 노출하지 않음).

필요한 서버 환경변수 (Apple Developer Console에서 발급):

- `APPLE_CLIENT_ID`: iOS Bundle ID (`com.bottleuniverse.app`)
- `APPLE_TEAM_ID`: 10자리 Apple Developer Team ID
- `APPLE_KEY_ID`: Sign in with Apple 권한이 포함된 Auth Key ID
- `APPLE_PRIVATE_KEY`: `.p8` 개인키 PEM 원문 (단일 행 환경변수에서는 줄바꿈을 `\n`으로 이스케이프)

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

모든 연결 경로에서 비활성 계정은 `403 user_unavailable`로 거절한다.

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

유효한 refresh 세션의 사용자가 없거나 비활성 상태이면 `403 user_unavailable`이다. refresh 자체가 만료·폐기되었거나 존재하지 않으면 `401 invalid_refresh_token`이다.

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

### 계정 삭제 (회원 탈퇴)

`DELETE /v1/auth/me`

```http
Authorization: Bearer <access_token>
```

요청 본문 없음. 성공 시 `204 No Content`를 반환한다.

처리 순서 및 범위:

1. Apple 연동 계정에 저장된 `provider_refresh_token`이 있으면 Apple `https://appleid.apple.com/auth/revoke`를 호출한다. Apple revoke가 실패하면 로컬 계정을 삭제하지 않고 `503 provider_revoke_failed`를 반환해 사용자가 재시도할 수 있게 한다.
2. Kakao 연동 계정이고 서버에 `KAKAO_ADMIN_KEY`가 설정되어 있으면 `https://kapi.kakao.com/v1/user/unlink`를 best-effort로 호출한다(실패 시 경고 로그만 남기고 탈퇴 진행).
3. 하나의 트랜잭션에서 `flavor_observations`(사용자 리뷰 연계분), `product_reviews`, `user_products`, `scan_histories`, `email_verifications`, `refresh_sessions`, `social_accounts`, `users` 행을 영구 삭제한다(PostgreSQL FK `ON DELETE CASCADE`와 동일).
4. 삭제 즉시 기존 access token과 refresh token 모두 `401`로 거절된다.

## 8. 오류 응답

v0.2부터 서비스 오류와 요청 검증 오류를 다음 본문으로 통일한다. `detail` 형식은 더 이상 반환하지 않는다. 프론트는 `error.code`를 분기 기준으로 사용하고 `message` 문자열에 의존하지 않는다.

```json
{
  "error": {
    "code": "oauth_exchange_failed",
    "message": "OAuth authentication failed; please start again"
  }
}
```

| HTTP | code 또는 유형 | 프론트 처리 |
|---:|---|---|
| 400 | `invalid_redirect_uri` | provider별 서버 허용 목록·콘솔·authorization·POST 값을 확인. provider 교환 전 거절하므로 이 오류 자체는 code를 소모하지 않음 |
| 401 | `oauth_exchange_failed` | code 만료·재사용, redirect URI 불일치, 잘못된 PKCE 여부 확인 후 provider 로그인부터 다시 시작 |
| 401 | `missing_access_token` | 로그인 화면으로 이동 |
| 401 | `invalid_access_token` | refresh를 한 번 시도하고 실패하면 로그인 화면으로 이동 |
| 401 | `invalid_refresh_token` | 로컬 토큰 삭제 후 로그인 화면으로 이동 |
| 403 | `user_unavailable` | 소셜 로그인·refresh·me에서 사용 불가 계정 안내 후 로컬 토큰 삭제. refresh 재시도하지 않음 |
| 409 | `social_account_conflict` | 일반 오류 안내 후 서버 로그 확인 요청 |
| 409 | `nickname_already_taken` | 다른 닉네임 입력 요청 |
| 422 | `nickname_required` | 소셜 신규 가입 요청에 닉네임을 포함한 뒤 새 authorization code로 다시 요청 |
| 422 | `invalid_nickname` | 2~20자 한글·영문·숫자·밑줄 규칙 안내 |
| 422 | `validation_error` | 필수 필드, JSON 문법, 길이 확인. `error.fields`로 잘못된 필드 위치 확인 |
| 404 | `not_found` | API 경로 확인 |
| 405 | `method_not_allowed` | HTTP 메서드 확인 |
| 500 | `internal_server_error` | 일반 오류 안내. refresh 또는 OAuth 재시도 반복 금지 |
| 503 | `provider_revoke_failed` | 계정 삭제 중 Apple 토큰 폐기 실패. 로컬 계정은 유지되므로 잠시 후 탈퇴 재시도 안내 |

요청 검증 오류 예시:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "fields": [{"location": ["body", "nickname"], "type": "string_too_short"}]
  }
}
```

검증 오류는 입력 원문과 provider의 상세 응답을 포함하지 않는다. 성공 응답은 v0.1과 같다. 이메일 전용 오류는 [이메일 명세](email-auth-api.md)에 기재했다.

authorization code는 짧게 유효하고 한 번만 사용할 수 있다. 실패 후에는 새 provider 로그인을 시작해 새 code를 받는 것을 기본 정책으로 한다.

## 9. Android 프론트 담당자 전달 사항

### 개발 전에 확정할 값

- Android `applicationId`/패키지명: `com.bottleuniverse.app` 확정
- debug, release, Play App Signing의 SHA-1/SHA-256 인증서 지문
- 운영 OAuth callback URI
- Android App Link를 쓸 경우 callback 도메인과 `assetlinks.json` 소유 주체
- Google/Kakao에서 요청할 사용자 동의 항목

### 구현 체크리스트

1. 현재 계약은 Web client ID/REST API 키와 시스템 브라우저의 authorization code flow다. 네이티브 provider SDK로 바꾸려면 별도 계약을 검토한다.
2. 매 로그인마다 예측 불가능한 `state`를 생성하고 callback에서 검증한다.
3. PKCE를 사용한다면 verifier를 안전하게 임시 보관하고 challenge는 `S256`을 사용한다.
4. callback query 파서가 반환한 `code`를 백엔드로 한 번만 전송한다. 이미 URL decode된 값을 다시 decode하지 않는다.
5. `redirect_uri`는 provider authorization 요청에 사용한 문자열과 동일하게 전송한다.
6. access token은 짧게 보관하고 refresh token은 Android Keystore 기반 암호화 저장소에 보관한다.
7. 소셜 가입 화면은 provider 인증 전에 닉네임을 받고 OAuth API 요청에 함께 전송한다. 기존 사용자 로그인은 닉네임을 생략한다.
8. 보호된 API의 `401 invalid_access_token`에서는 refresh를 한 번만 수행한다. OAuth의 `401 oauth_exchange_failed`나 `/refresh`의 오류로 refresh를 재귀 호출하지 않는다.
9. refresh 성공 시 access/refresh token 두 값을 함께 교체한다.
10. 로그아웃 성공 여부와 관계없이 기기에서 두 토큰을 제거한다.
11. code, verifier, provider token, Bottle Universe token을 Logcat과 오류 리포트에 기록하지 않는다.

Android 앱은 CORS의 적용 대상이 아니지만, 개발 중 웹 화면이나 Expo Web을 함께 사용하면 해당 origin을 인프라 담당자에게 전달해야 한다.

`GET /v1/auth/me`는 토큰 누락 시 `401 missing_access_token`, 잘못된/만료 토큰 또는 사용자 부재 시 `401 invalid_access_token`, 유효 토큰의 비활성 사용자는 `403 user_unavailable`이다.

## 10. Google Console 설정

현재 브라우저 + App Link + 서버 code 교환 방식은 Web application client를 사용한다. 앞선 v0.1의 Android client 필수 안내를 정정한다.

| 클라이언트 | 용도 | 필요한 값 |
|---|---|---|
| Android OAuth client | 현재 흐름에서는 사용하지 않음. 네이티브 Google 로그인 도입 시 검토 | 패키지명, SHA-1 인증서 지문 |
| Web application OAuth client | 백엔드 authorization code 교환 | Client ID, Client Secret, 승인된 redirect URI |

필수 작업:

- OAuth 동의 화면 앱 이름, 지원 이메일, 개인정보처리방침을 운영 정보로 설정
- 개발 중이면 테스트 사용자 등록, 출시 시 게시 상태와 검증 요구 여부 확인
- 필요한 scope는 우선 `openid`, `email`, `profile`로 제한
- 운영 callback URI를 Web client의 승인된 redirect URI에 정확히 등록
- backend 환경변수 `GOOGLE_CLIENT_ID`에는 백엔드 교환에 쓰는 Web client ID 설정
- 프론트 `EXPO_PUBLIC_GOOGLE_CLIENT_ID`와 백엔드 `GOOGLE_CLIENT_ID`는 같은 client의 값이어야 함
- `GOOGLE_CLIENT_SECRET`은 Secret Manager에만 저장하고 Android 앱에 포함하지 않음

## 11. Kakao Developers 설정

필수 작업:

- REST API 브라우저 흐름의 Redirect URI 등록. 네이티브 Kakao SDK를 사용하는 경우 Android 패키지명과 키 해시도 등록
- 카카오 로그인 활성화
- 운영 callback URI를 Redirect URI에 정확히 등록
- 동의 항목에서 닉네임과 이메일의 필수/선택/이용 중 동의 정책 확정
- backend의 `KAKAO_CLIENT_ID`에는 REST API 키 설정
- 프론트 `EXPO_PUBLIC_KAKAO_CLIENT_ID`와 백엔드는 같은 REST API 키 사용
- Client Secret 기능을 활성화했다면 `KAKAO_CLIENT_SECRET`에 같은 값을 저장
- Native App Key와 REST API Key를 혼동하지 않음

이메일은 Kakao 계정과 사용자 동의 상태에 따라 제공되지 않을 수 있다.

## 12. 인프라 담당자 전달 사항

### 지금 먼저: 개발용 redirect URI 콘솔 등록

프론트의 2026-09-29 전달 문서에서는 다음 두 URI의 등록이 대기 중이다. 현재 콘솔을 직접 확인하지 않았으므로 완료로 표시하지 않는다.

| Provider | 사용하는 client/설정 | 추가할 URI |
|---|---|---|
| Google | 프론트·백엔드가 함께 사용하는 Web application client의 승인된 리디렉션 URI | `http://localhost:8081/oauth/google/callback` |
| Kakao | 해당 앱 → 앱 → 플랫폼 키 → REST API 키 → 카카오 로그인 리다이렉트 URI | `http://localhost:8081/oauth/kakao/callback` |

기존 Swagger URI `http://localhost:8000/docs`는 위 URI를 대신하지 않는다. 백엔드 개발 허용 목록/CORS는 이미 지원하므로, 콘솔 저장 후 같은 client ID와 URI로 Expo Web 신규 가입·로그인을 검증한다. provider의 URI 등록 규칙은 [Google 공식 문서](https://developers.google.com/identity/protocols/oauth2/web-server#httprest), [Kakao 공식 문서](https://developers.kakao.com/docs/ko/kakaologin/rest-api#request-code)를 참고한다.

### 필수 환경변수

```dotenv
APP_ENV=production
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>:5432/<database>
JWT_SECRET=<최소-32자-이상의-무작위-비밀값>
ACCESS_TOKEN_MINUTES=15
REFRESH_TOKEN_DAYS=30
PUBLIC_APP_URL=https://api.<서비스도메인>
EMAIL_VERIFICATION_URL=https://auth.<서비스도메인>/auth/verify-email
GOOGLE_REDIRECT_URIS=["https://auth.<서비스도메인>/oauth/google/callback"]
KAKAO_REDIRECT_URIS=["https://auth.<서비스도메인>/oauth/kakao/callback"]
CORS_ALLOWED_ORIGINS=[]
EMAIL_BACKEND=smtp
SMTP_HOST=<메일-서비스-호스트>
GOOGLE_CLIENT_ID=<google-web-client-id>
GOOGLE_CLIENT_SECRET=<google-web-client-secret>
KAKAO_CLIENT_ID=<kakao-rest-api-key>
KAKAO_CLIENT_SECRET=<활성화한-경우에만>
```

환경변수 실제 값은 저장소, Docker 이미지, CI 로그, 프론트 빌드 설정에 넣지 않는다. 배포 플랫폼의 Secret Manager를 사용하고 운영/스테이징 값을 분리한다.

목록 환경변수는 JSON 배열이다. API 도메인과 이메일 인증 URL은 별도 설정이며 `PUBLIC_APP_URL`을 바꿔도 메일 링크는 바뀌지 않는다. 웹 운영 origin이 있다면 `CORS_ALLOWED_ORIGINS`에 명시한다. origin에는 경로·끝 슬래시를 넣지 않는다. Android 전용 운영 서비스는 빈 목록으로 둘 수 있다.

`APP_ENV=development`에서 목록을 설정하지 않으면 Google/Kakao 각각 기존 Swagger `http://localhost:8000/docs`와 다음 Expo Web callback을 허용한다. CORS 개발 기본값은 `http://localhost:8081`이다. 명시적 목록을 설정하면 기본 목록을 대체하며, `[]`를 설정하면 개발 기본값도 비활성화한다.

```dotenv
GOOGLE_REDIRECT_URIS=["http://localhost:8000/docs","http://localhost:8081/oauth/google/callback"]
KAKAO_REDIRECT_URIS=["http://localhost:8000/docs","http://localhost:8081/oauth/kakao/callback"]
CORS_ALLOWED_ORIGINS=["http://localhost:8081"]
EMAIL_VERIFICATION_URL=bottleuniverse://verify
```

production/staging에는 개발 기본값을 자동 추가하지 않는다. production에서 client를 설정한 provider는 HTTPS redirect 허용 목록이 필수다. production은 개발 JWT secret, HTTP URL, wildcard CORS, console 메일, custom scheme 인증 링크를 거절한다. 설정 변경 후 API 프로세스를 재시작한다.

Expo Web 테스트를 위해서는 콘솔에 `http://localhost:8081/oauth/google/callback`, `http://localhost:8081/oauth/kakao/callback`을 별도로 등록해야 한다. 이전 Swagger URI를 등록한 것만으로 새 callback이 허용되는 것은 아니다. 인증 API는 `http://localhost:8000`, 별도 스캔 서버는 포트 충돌을 피하도록 8001 등을 사용한다.

### 배포 체크리스트

1. PostgreSQL 16을 준비하고 배포 전에 `alembic upgrade head`를 실행한다.
2. API와 OAuth callback 관련 모든 구간에 TLS를 적용한다.
3. 운영 callback URL을 확정해 Google/Kakao 콘솔과 프론트에 동일한 문자열로 전달한다.
4. `GOOGLE_REDIRECT_URIS`, `KAKAO_REDIRECT_URIS`, `CORS_ALLOWED_ORIGINS`, `EMAIL_VERIFICATION_URL`에 운영 값을 설정한다. 개발 localhost 값은 운영 목록에 포함하지 않는다.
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
| OAuth callback 구조 | 백엔드 + 프론트 | Android HTTPS App Link 확정 |
| OAuth state 책임 | 프론트 | 앱에서 생성·검증 확정 |
| Google 운영 callback URI | 인프라 + 프론트 | 미정 |
| Kakao 운영 callback URI | 인프라 + 프론트 | 미정 |
| 개발용 Expo Web redirect URI | 콘솔 관리 권한자 + 프론트 | 백엔드 허용 완료. 2026-09-29 문서상 콘솔 등록 대기, 현재 완료 여부 미확인 |
| Android 패키지명 | 프론트 | `com.bottleuniverse.app` 확정 |
| debug/release/Play 서명 지문 | 프론트 | debug 전달 완료, EAS·Play 지문 대기. debug는 개발/스테이징용 |
| App Link 도메인 및 `assetlinks.json` | 인프라 + 프론트 | 미정 |
| 웹 프론트 CORS origin | 프론트 + 인프라 | 개발 `http://localhost:8081` 적용, 운영 해당 시 확정 필요 |
| 이메일 인증 링크 | 백엔드 + 프론트 + 인프라 | 개발 `bottleuniverse://verify`, 운영 HTTPS App Link 호스트·intent filter 필요 |
| 오류 envelope | 백엔드 + 프론트 | v0.2부터 `{error:{code,message}}` 적용 |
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
- 서버 목록에 없는 redirect URI는 provider 교환 전에 `400 invalid_redirect_uri`로 거절된다.
- 서버 목록에는 있지만 provider 설정과 불일치하거나 code가 만료·재사용된 경우 `401 oauth_exchange_failed`다.
- 기존 사용자가 가입 화면에서 다른 닉네임을 동봉해도 기존 사용자 ID·닉네임을 유지한다.
- 비활성 이메일 계정에 새 소셜 계정을 연결할 수 없으며 토큰이 발급되지 않는다.
- 비활성 사용자의 소셜 로그인·refresh·me는 `403 user_unavailable`이다.
- 실제 Google/Kakao에서 PKCE 정상 verifier는 성공, 잘못된 verifier는 거절되는지 확인한다.
- 로그와 모니터링 시스템에 code, token, client secret이 남지 않는다.

## 15. v0.1에서 변경된 계약

- 성공 응답 및 요청 필드는 유지한다.
- `detail.code` → `error.code`, 모든 오류에 `error.message`를 제공한다.
- FastAPI 검증 오류 배열 → `error.code=validation_error`, `error.fields`에 위치와 유형만 제공한다.
- `/me` 비활성 계정 응답이 `401 invalid_access_token` → `403 user_unavailable`로 바뀐다.
- 허용 목록에 없는 redirect URI는 `400 invalid_redirect_uri`다.
- 이메일 인증 링크는 `EMAIL_VERIFICATION_URL`로 설정한다. 기존 `PUBLIC_APP_URL + /auth/verify-email` 조합은 사용하지 않는다.
