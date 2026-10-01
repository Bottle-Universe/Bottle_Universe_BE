# Bottle Universe 이메일 가입·인증 API

- 문서 버전: 0.2
- 갱신일: 2026-10-01
- 대상: Android/Expo Web 프론트, 인프라
- 로컬 Base URL: `http://localhost:8000`
- 소셜/토큰 API: [소셜 로그인 명세](social-login-api.md)

모든 요청은 `Content-Type: application/json`이다. 오류 본문은 `{ "error": { "code": "...", "message": "..." } }`이며 요청 검증 오류에만 선택적 `error.fields`가 붙는다.

## 1. 이메일 가입

`POST /v1/auth/email/signup`

```json
{
  "email": "user@example.com",
  "password": "long-enough-password",
  "nickname": "BottleFriend",
  "display_name": "사용자 이름"
}
```

| 필드 | 필수 | 규칙 |
|---|---:|---|
| `email` | O | 유효한 이메일 주소. 저장 시 소문자로 정규화 |
| `password` | O | 10~128자 |
| `nickname` | O | 2~20자 한글 완성형·영문·숫자·밑줄. NFKC 정규화와 대소문자 무시 기준 전체 사용자에서 고유 |
| `display_name` | X | 생략 또는 null 가능. 문자열은 1~100자 |

성공: `202 Accepted`

```json
{"message": "verification_email_sent"}
```

가입 응답에는 토큰이 없다. 이메일 인증 전 로그인은 `403 email_not_verified`다. `202`는 메일 서버 전송 요청이 완료되었다는 의미이며 수신함 도착을 보장하지 않는다.

메일 전송 오류는 `503 email_delivery_failed`다. 이때 계정은 이미 생성되어 있을 수 있으므로 가입을 반복하지 않고 `/email/resend`를 사용한다.

## 2. 인증 메일 재발송

`POST /v1/auth/email/resend`

```json
{"email": "user@example.com"}
```

성공: `202 Accepted`

```json
{"message": "verification_email_sent_if_eligible"}
```

활성 상태이고 비밀번호가 있으며 이메일 미인증인 계정에만 발송한다. 존재하지 않는 계정, 비활성 계정, 이미 인증된 계정, 이메일 비밀번호가 없는 소셜 계정에도 같은 `202`를 반환하여 계정 상태를 노출하지 않는다. 따라서 성공 응답만으로 실제 발송 여부를 판단하지 않는다.

새 토큰 생성 시 이전 미사용 인증 토큰을 폐기한다. 실제 발송을 시도했지만 SMTP가 실패하면 `503 email_delivery_failed`이고, 재발송 API로 다시 시도한다.

## 3. 이메일 링크와 앱 처리

메일의 링크는 `EMAIL_VERIFICATION_URL`에 `?token=<일회용 토큰>`을 붙인 값이다. `PUBLIC_APP_URL`과 별도 설정이며 URL 원문에 query/fragment/인증정보를 넣지 않는다.

개발 기본값은 현재 Android 프론트가 받는 형태다.

```text
bottleuniverse://verify?token=<인증 토큰>
```

운영 설정 예시:

```dotenv
EMAIL_VERIFICATION_URL=https://auth.<서비스도메인>/auth/verify-email
```

운영은 HTTPS App Link를 사용한다. 프론트는 `/auth/verify-email` 경로의 intent filter와 라우팅을 추가하고, 인프라는 해당 호스트의 `assetlinks.json`을 배포한다. 앱이 받은 token을 `/v1/auth/email/verify`에 POST하고 성공 응답을 저장한다. OAuth의 `state`나 `code_verifier`는 이메일 인증에 사용하지 않는다.

GET으로 링크를 여는 것만으로 백엔드가 인증하지 않는다. 메일 스캐너/링크 미리보기는 토큰을 소모하지 않으며 앱의 POST 요청이 인증을 완료한다. API 서버에 인증 완료용 GET 페이지는 추가하지 않았다. 앱 미설치 또는 App Link 미검증 시 표시할 웹 안내 페이지는 인증 호스트에서 별도로 제공해야 한다.

Expo Web은 custom scheme을 처리하지 못하므로 해당 프론트에 인증 화면을 연결한 후 개발 설정을 그 화면의 URL로 바꾼다. 예: `EMAIL_VERIFICATION_URL=http://localhost:8081/auth/verify-email`. URL query 파서가 이미 decode한 토큰을 다시 decode하지 않고 POST한다.

인증 토큰은 24시간 유효하고 한 번만 사용할 수 있다. 재발송 시 이전 링크는 무효화된다. 링크/query는 운영 접근 로그와 오류 리포트에서 마스킹한다. `EMAIL_BACKEND=console`의 링크 출력은 로컬 개발용이고 production에서는 허용하지 않는다.

## 4. 이메일 인증 완료

`POST /v1/auth/email/verify`

```json
{"token": "메일-링크에서-받은-일회용-토큰"}
```

`token` 문자열은 20~256자다. 성공: `200 OK`, 소셜 로그인과 같은 응답으로 즉시 로그인한다.

```json
{
  "access_token": "bottle-universe-access-token",
  "refresh_token": "bottle-universe-refresh-token",
  "token_type": "bearer",
  "expires_in": 900,
  "user": {
    "id": "UUID",
    "email": "user@example.com",
    "display_name": null,
    "nickname": "BottleFriend",
    "is_email_verified": true
  }
}
```

토큰 두 값을 함께 저장한다. `expires_in`은 초 단위다. invalid/expired/used 인증 토큰은 `400 invalid_or_expired_verification_token`이다. 길이/type 오류는 `422 validation_error`다.

## 5. 이메일 로그인

`POST /v1/auth/email/login`

```json
{"email": "user@example.com", "password": "long-enough-password"}
```

로그인 password 요청 길이는 1~128자다. 성공은 인증 완료와 동일한 `200` 토큰·사용자 응답이다. 잘못된 이메일/비밀번호 또는 이메일 비밀번호가 없는 소셜 전용 계정은 `401 invalid_credentials`, 비활성 계정은 `403 user_unavailable`, 미인증 계정은 `403 email_not_verified`다.

## 6. 오류 코드

| HTTP | `error.code` | 관련 API | 프론트 처리 |
|---:|---|---|---|
| 400 | `invalid_or_expired_verification_token` | verify | 링크 무효 안내 후 재발송 |
| 401 | `invalid_credentials` | login | 입력 확인. refresh를 호출하지 않음 |
| 403 | `email_not_verified` | login | 인증 안내·재발송 |
| 403 | `user_unavailable` | login, verify | 계정 사용 불가 안내 |
| 409 | `email_already_registered` | signup | 로그인 또는 인증 메일 재발송으로 안내 |
| 409 | `nickname_already_taken` | signup | 다른 닉네임 입력 |
| 422 | `invalid_nickname` | signup | 허용 문자·닉네임 규칙 확인 |
| 422 | `validation_error` | 모든 요청 | 필수 필드·형식·길이·JSON 확인 |
| 503 | `email_delivery_failed` | signup, resend | 잠시 후 resend 사용 |
| 500 | `internal_server_error` | 모든 API | 일반 오류 안내 |

`email_conflict`라는 코드는 사용하지 않는다. 검증 오류는 제출한 password/token 원문을 반환하지 않는다.

## 7. 검증 범위

자동 테스트는 격리된 SQLite DB, 가짜 SMTP와 provider 응답을 사용한다. 가입 → 링크 토큰 수신 → 인증 → 로그인 → refresh → logout, 인증 토큰 재사용 거절, 재발송 후 이전 링크 무효화, SMTP 실패 후 재발송 복구, 비활성 계정 차단을 검증한다.

실제 SMTP 수신, Android 링크 복귀, 운영 App Link 검증은 SMTP/도메인/서명 지문 설정 이후 프론트·인프라와 함께 수행한다.
