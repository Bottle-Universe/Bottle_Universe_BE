# Bottle Universe 인증 연동 — 프론트 전달사항 v0.2

- 작성일: 2026-10-01
- 작성: 백엔드
- 대상: Android/Expo Web 프론트 담당자
- 적용 브랜치: `fix/auth-frontend-integration`
- 목적: 2026-09-29 전달사항의 백엔드 질의 답변, 개발 연동 설정, API 계약 및 남은 검증 공유

백엔드 인증 계약 v0.2를 위 브랜치의 코드와 문서에 반영했습니다. 운영 서버는 아직 미배포입니다. 연동 시 해당 브랜치로 실행하고 `/openapi.json`의 버전 `0.2.0`을 확인해 주세요. 아래 계약은 **v0.2 백엔드 실행 환경**을 기준으로 적용합니다.

## 1. 지금 필요한 작업과 현재 상태

개발용 redirect URI를 콘솔에 등록한 뒤 Expo Web으로 실제 백엔드 연동을 검증하는 것이 우선입니다. 운영 도메인 개설을 기다리지 않고 진행할 수 있습니다.

| 항목 | 상태 | 다음 담당/작업 |
|---|---|---|
| 소셜·이메일 API, 고유 닉네임, 토큰 회전·로그아웃 | 백엔드 구현 완료 | 프론트 실제 연동 |
| v0.2 오류 응답·비활성 계정 차단 | 백엔드 반영 완료 | 프론트 오류 분기 확인 |
| 개발용 redirect 서버 허용 목록·CORS | 백엔드 설정 확인 완료 | 기동 후 실제 호출 확인 |
| 개발용 Google/Kakao 콘솔 URI 등록 | 09-29 전달 문서상 대기, 현재 콘솔 완료 여부 미확인 | 콘솔 관리 권한자(인프라/백엔드)가 등록·저장 결과 전달 |
| 인증 API 8000 / Expo Web 8081 | 10-01 점검 시 미기동 | 백엔드·프론트가 각 서버 실행 |
| 운영 API·인증 도메인, App Link | URI 형식 합의, 실제 호스트 미정 | 인프라·프론트 설정 후 Android 검증 |
| 실제 SMTP 수신 | 미연결, 로컬 console 사용 | 백엔드·인프라 메일 서비스 연결 |

이전 로컬 Google/Kakao 실계정 로그인은 성공했습니다. 그러나 새 Expo Web callback·Android App Link·실제 PKCE 흐름이 검증되었다는 의미는 아닙니다. 백엔드 자동 테스트 43개는 격리 DB와 가짜 provider/SMTP 기반입니다.

## 2. 프론트 질의에 대한 확정 답변

| 질의 | 백엔드 답변 |
|---|---|
| Android OAuth callback 방식 | **HTTPS App Link**입니다. 앱이 code/state를 수신하고 백엔드 POST API를 호출합니다. 현재 `social.ts`의 이 구조를 유지해 주세요. |
| OAuth state 책임 | **프론트 생성·검증**입니다. 매 로그인 시 예측 불가능한 값을 만들고 callback에서 일치 여부를 확인합니다. 백엔드 요청에는 state 필드가 없습니다. |
| 기존 사용자가 가입 화면에서 nickname을 동봉 | 기존 소셜 계정 또는 검증된 이메일로 연결되는 기존 계정이면 닉네임을 무시하고 **200, 기존 사용자·닉네임**을 반환합니다. 요청 타입·2~20자 길이 검증은 먼저 수행됩니다. |
| 신규 사용자 신호 | 닉네임 누락 시 **422 `nickname_required`**입니다. 성공 응답에는 `is_new_user` 필드가 없습니다. 이 단계는 code 교환 후이므로 닉네임 입력 뒤 **새 OAuth code**로 재시도합니다. |
| Kakao PKCE | 백엔드는 원본 verifier를 token 요청에 전달하며 자동 테스트가 통과했습니다. 이전 Kakao 실계정 성공에 PKCE가 포함됐다는 기록은 없습니다. 프론트의 S256 기본 사용 흐름으로 실제 성공·잘못된 verifier 거절을 함께 검증해야 합니다. |
| Google Android OAuth client 필요 여부 | 현재 **Web client ID + 시스템 브라우저 + App Link** 방식에서는 Android client를 사용하지 않습니다. Google Web client ID를 백엔드와 동일하게 사용해 주세요. |
| `user_unavailable` 범위 | 소셜 로그인, 유효 refresh 세션의 비활성 사용자, 유효 access token의 비활성 사용자 `/me`는 **403**입니다. 이메일 로그인·인증도 비활성 계정을 차단합니다. |
| 이전 성공 redirect URI | 기존 Swagger 테스트는 `http://localhost:8000/docs`를 사용했습니다. 아래 Expo Web URI는 별도 등록이 필요합니다. |
| 이메일 인증 링크 | 개발 Android 기본값은 `bottleuniverse://verify?token=...`입니다. 앱이 token을 POST해 인증합니다. 운영은 설정 가능한 HTTPS App Link이며, Expo Web은 웹 인증 경로를 별도로 연결해야 합니다. |
| 오류 envelope | v0.2는 **`{error:{code,message}}`**입니다. 기존 `detail.code` 형식은 반환하지 않습니다. 프론트가 두 형식을 이미 지원한다면 새 형식 수신을 확인해 주세요. |

Kakao 공식 메타데이터에는 S256 지원이 명시되어 있습니다. 실제 우리 앱의 PKCE 검증은 별도로 수행합니다. [공식 OIDC 메타데이터 문서](https://developers.kakao.com/docs/ko/kakaologin/rest-api#oidc-get-metadata)

## 3. 개발 환경 설정 — 먼저 대조해 주세요

### 3.1 개발용 redirect URI 콘솔 등록

| Provider | 설정 대상 | 추가할 URI |
|---|---|---|
| Google | 프론트·백엔드가 사용하는 같은 **Web application client**의 승인된 리디렉션 URI | `http://localhost:8081/oauth/google/callback` |
| Kakao | 해당 앱 → 앱 → 플랫폼 키 → **REST API 키** → 카카오 로그인 리다이렉트 URI | `http://localhost:8081/oauth/kakao/callback` |

백엔드 허용 목록에 위 두 주소를 반영했습니다. 콘솔 등록은 별도 작업이며, 완료 결과를 받은 후 테스트를 시작해 주세요. 기존 Swagger URI 등록만으로 위 주소가 허용되지는 않습니다. scheme·host·port·path·끝 슬래시를 일치시켜야 합니다. [Google 등록 규칙](https://developers.google.com/identity/protocols/oauth2/web-server#httprest), [Kakao 등록 규칙](https://developers.kakao.com/docs/ko/app-setting/app#redirect-uri)

오류 발생 위치를 구분해 주세요.

| 오류 | 발생 위치 | 확인할 설정 |
|---|---|---|
| Google `redirect_uri_mismatch` | Google authorization 단계 | 사용 중인 Web client에 URI 등록, 실제 요청 URI 대조 |
| Kakao `KOE006` | Kakao authorization 단계 | 사용 중인 REST API 키의 URI 등록, 실제 요청 URI 대조 |
| BU `400 invalid_redirect_uri` | 우리 백엔드 POST API | provider별 서버 허용 목록과 POST 값 대조 |
| BU `401 oauth_exchange_failed` | 우리 백엔드의 provider 교환·프로필 조회 단계 | code 만료/재사용, client 설정, PKCE, URI 확인 |

### 3.2 프론트 공개 환경변수

```dotenv
EXPO_PUBLIC_AUTH_API_URL=http://localhost:8000
EXPO_PUBLIC_API_URL=http://localhost:8001
EXPO_PUBLIC_GOOGLE_CLIENT_ID=<백엔드와-같은-Google-Web-client-ID>
EXPO_PUBLIC_KAKAO_CLIENT_ID=<백엔드와-같은-Kakao-REST-API-키>
```

`EXPO_PUBLIC_API_URL`은 별도 스캔 서버를 같이 실행할 때의 예시입니다. 인증과 스캔이 같은 8000 포트를 사용하지 않도록 분리해 주세요. Client Secret은 백엔드에서만 사용합니다.

- 브라우저는 **`http://localhost:8081`**로 접속해 주세요. `127.0.0.1`, LAN IP 또는 다른 포트는 현재 URI/CORS와 다른 주소입니다.
- Google/Kakao 프론트 ID와 백엔드 ID가 같은 client의 값인지 대조해 주세요. 실제 공개 ID 값은 별도로 맞춥니다.
- Google 테스트 상태·계정 접근 권한, Kakao 로그인 활성화·동의항목도 콘솔 관리자와 확인해 주세요.
- Google scope는 `openid email profile`입니다. Kakao는 설정된 동의항목 ID를 사용합니다. 예: `profile_nickname,account_email`. Kakao의 복수 scope는 쉼표로 구분하며 Google의 scope 문자열을 그대로 복사하지 않습니다. 이메일 요청 가능 여부와 동의 단계는 콘솔 설정에 맞춥니다. [Kakao 요청 파라미터](https://developers.kakao.com/docs/ko/kakaologin/rest-api#request-code)
- Kakao OIDC를 사용하는 경우 `openid`도 해당 설정과 대조해 주세요. BU 고유 닉네임은 앱에서 받으므로 provider 닉네임과 별개입니다.
- 백엔드는 CORS origin `http://localhost:8081`을 허용합니다. `/openapi.json`의 버전 `0.2.0`과 `/docs`를 확인해 주세요.

## 4. 소셜 API 계약

모든 요청은 `Content-Type: application/json`입니다. API Base URL은 개발 환경에서 `http://localhost:8000`입니다.

| 메서드 | 경로 |
|---|---|
| POST | `/v1/auth/oauth/google` |
| POST | `/v1/auth/oauth/kakao` |

Google 가입 요청 예시(PKCE 사용):

```json
{
  "code": "new-authorization-code-from-google",
  "redirect_uri": "http://localhost:8081/oauth/google/callback",
  "code_verifier": "original-pkce-verifier-from-this-login-attempt",
  "nickname": "BottleFriend"
}
```

Kakao는 경로를 `/v1/auth/oauth/kakao`, redirect URI를 `http://localhost:8081/oauth/kakao/callback`으로 바꾸고 해당 로그인 시도의 code/verifier를 전송합니다. 위 code/verifier 문자열은 예시이며 실제 발급·생성한 값을 사용합니다.

| 필드 | 필수 | 규칙 |
|---|---|---|
| `code` | O | provider callback의 새 일회용 code. 2~4096자 |
| `redirect_uri` | O | authorization 요청에서 사용한 문자열 그대로. 3~2048자 |
| `code_verifier` | PKCE 사용 시 | 해당 로그인 시도의 원본 verifier. 서버 요청 스키마 최대 256자. PKCE 미사용 시 생략 |
| `nickname` | 신규 가입 시 | JSON 최상위 필드. 2~20자, 한글 완성형·영문·숫자·밑줄. NFKC 정규화·대소문자 무시 기준 전체 사용자에서 고유 |

가입 화면은 provider 인증 **전에** 닉네임을 받습니다. 로그인 화면은 닉네임을 생략할 수 있습니다. 신규 사용자가 로그인 화면을 사용해 `nickname_required`를 받으면 닉네임을 받고 OAuth를 새로 시작합니다. 닉네임 중복 등 code 교환 후 오류에서도 같은 code를 다시 사용하지 않습니다.

앱은 callback의 state를 먼저 검증하고 code를 한 번만 백엔드로 보냅니다. query 파서가 이미 decode한 code를 다시 decode하지 않습니다. code/verifier는 해당 시도 동안만 유지하고 처리 후 정리합니다.

소셜 로그인·이메일 인증·이메일 로그인·refresh 성공은 같은 **200** 응답입니다.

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

- `expires_in`은 초 단위입니다. 기본값 900초 = 15분입니다.
- `user.nickname`은 항상 있습니다. `email`과 `display_name`은 null일 수 있습니다.
- Kakao 이메일 미제공 사용자도 닉네임으로 가입할 수 있습니다. `email=null`, `is_email_verified=false`를 처리해 주세요. 추가 정보 입력 UX는 기획과 확정해야 합니다.
- 같은 provider 계정은 기존 사용자로 로그인합니다. provider가 검증한 이메일이 기존 BU 계정과 같으면 그 계정에 연결합니다. 비활성 계정은 연결·로그인할 수 없습니다.

## 5. 이메일 API와 인증 링크

| API | 요청 | 성공 응답 |
|---|---|---|
| `POST /v1/auth/email/signup` | `{email,password,nickname,display_name?}` | 202 `{"message":"verification_email_sent"}`. 토큰 없음 |
| `POST /v1/auth/email/resend` | `{email}` | 202 `{"message":"verification_email_sent_if_eligible"}` |
| `POST /v1/auth/email/verify` | `{token}` | 200, 4절 토큰·사용자 응답. 즉시 로그인 |
| `POST /v1/auth/email/login` | `{email,password}` | 200, 4절 토큰·사용자 응답 |

가입 password는 10~128자, 로그인 password는 1~128자입니다. 가입 nickname 규칙은 소셜 신규 가입과 같습니다. 선택적 `display_name`은 생략/null 또는 1~100자 문자열입니다. 이메일은 저장 시 소문자로 정규화합니다.

가입 후 이메일 미인증 로그인은 `403 email_not_verified`입니다. 실제 중복 이메일 코드는 **409 `email_already_registered`**이며, 프론트에서 추정한 `email_conflict`는 사용하지 않습니다.

재발송은 활성·미인증·비밀번호가 있는 계정에만 발송하지만, 존재하지 않거나 발송 대상이 아닌 계정에도 같은 202를 반환합니다. 새 인증 토큰을 만들면 이전 미사용 링크는 무효화됩니다. SMTP 실패는 `503 email_delivery_failed`입니다. 가입 계정이 이미 만들어졌을 수 있으므로 가입 반복 대신 재발송으로 복구합니다.

### 5.1 링크를 받는 방식

| 환경 | 링크 | 프론트 작업 |
|---|---|---|
| Android 개발 기본값 | `bottleuniverse://verify?token=...` | token 추출 후 `/v1/auth/email/verify` POST |
| Expo Web | 프론트 인증 화면 URL + `?token=...` | 웹 라우트 구현·확인 후 경로를 백엔드에 전달 |
| Android 운영 | `https://auth.<도메인>/auth/verify-email?token=...` | HTTPS App Link intent filter·화면 경로 연결 후 token POST |

Expo Web 인증 화면 URL의 예는 `http://localhost:8081/auth/verify-email`입니다. **이 경로가 현재 프론트에 있다는 의미는 아닙니다.** 실제 구현 경로를 확인해 알려주시면 백엔드의 `EMAIL_VERIFICATION_URL`을 그 값으로 맞춥니다. `PUBLIC_APP_URL`만 바꿔서는 메일 링크가 바뀌지 않습니다.

인증 token은 20~256자 문자열, 24시간 유효, 한 번만 사용 가능합니다. GET으로 링크를 여는 것만으로 API가 인증하지 않으며 앱/웹의 POST가 완료합니다. 이미 decode한 token은 다시 decode하지 않습니다.

현재 `EMAIL_BACKEND=console`이므로 실제 메일은 발송하지 않고 백엔드 개발 로그에 링크를 출력합니다. Web 검증에서는 그 링크 또는 token으로 진행하고, 실제 수신은 SMTP 연결 후 확인합니다. 운영에서는 앱 미설치·링크 미검증 시 보여줄 인증 호스트의 웹 안내 페이지도 필요합니다.

## 6. 사용자 조회·토큰 갱신·로그아웃

| API | 요청 | 성공 |
|---|---|---|
| `GET /v1/auth/me` | `Authorization: Bearer <access_token>` | 200, 4절의 `user` 객체 형태 |
| `POST /v1/auth/refresh` | `{"refresh_token":"현재 refresh token"}` | 200, 새 access/refresh + user |
| `POST /v1/auth/logout` | `{"refresh_token":"현재 refresh token"}` | 200 `{"message":"logged_out"}` |

refresh/logout 요청의 refresh token은 20~256자입니다. refresh 성공 시 이전 refresh token이 폐기되므로 새 토큰 두 값을 함께 저장합니다. 기본 refresh 만료는 발급/갱신 시점부터 30일이며, 절대 만료 정책은 아직 도입하지 않았습니다. 문서 초안의 90일을 현재 동작으로 가정하지 않습니다.

- 보호 API의 `401 invalid_access_token`에서만 refresh 1회 → 원래 요청 재시도를 수행합니다. 동시 요청은 refresh 하나로 묶습니다.
- OAuth 실패, 이메일 로그인 실패, refresh 자체의 실패를 위 자동 갱신 경로에 넣지 않습니다.
- `401 invalid_refresh_token` 또는 `403 user_unavailable`이면 로컬 토큰을 삭제하고 로그인 화면으로 이동합니다. refresh를 반복하지 않습니다.
- Android refresh token은 SecureStore로 보관합니다. 성공 시 저장값을 교체하고, logout은 서버 응답 성공 여부와 관계없이 기기 토큰을 삭제합니다.
- 현재 서버 logout은 전달받은 refresh 세션을 폐기합니다. 발급된 access JWT의 즉시 폐기 기능은 없으므로 로컬 access token도 바로 삭제합니다.
- `/me`: 토큰 누락 401 `missing_access_token`, 잘못된/만료 토큰 또는 사용자 부재 401 `invalid_access_token`, 유효 토큰의 비활성 사용자 403 `user_unavailable`입니다.

## 7. 오류 계약 전체 — 인증 API 기준

프론트는 `error.code`로 분기하고 `error.message` 문자열에 의존하지 않습니다.

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "fields": [{"location": ["body", "nickname"], "type": "string_too_short"}]
  }
}
```

`fields`는 요청 검증 오류에만 있습니다. 일반 오류는 `code`, `message`만 제공합니다. password/token/code 원문과 provider 상세 오류는 반환하지 않습니다.

| HTTP | `error.code` | 프론트 처리 |
|---:|---|---|
| 400 | `invalid_redirect_uri` | 서버 목록·요청 URI 대조. provider 교환 전에 거절하므로 이 오류 자체는 code를 소모하지 않음 |
| 400 | `invalid_or_expired_verification_token` | 인증 링크 만료·사용됨 안내, 재발송 |
| 401 | `oauth_exchange_failed` | provider 인증부터 다시 시작해 새 code 사용. refresh 호출 금지 |
| 401 | `invalid_credentials` | 이메일/비밀번호 확인. refresh 호출 금지 |
| 401 | `missing_access_token` | 로그인 화면으로 이동 |
| 401 | `invalid_access_token` | 보호 API에서 refresh 1회, 실패 시 재로그인 |
| 401 | `invalid_refresh_token` | 토큰 삭제 후 재로그인 |
| 403 | `email_not_verified` | 이메일 인증·재발송 안내 |
| 403 | `user_unavailable` | 토큰 삭제·계정 사용 불가 안내, 자동 갱신 중단 |
| 409 | `email_already_registered` | 로그인 또는 인증 메일 재발송 안내 |
| 409 | `nickname_already_taken` | 다른 닉네임 입력. 소셜 신규 가입은 새 OAuth code로 재시도 |
| 409 | `social_account_conflict` | 일반 오류 안내 후 백엔드 확인 요청 |
| 422 | `nickname_required` | 닉네임 입력 후 새 OAuth code로 재시도 |
| 422 | `invalid_nickname` | 닉네임 허용 문자·규칙 확인 |
| 422 | `validation_error` | `error.fields`로 필수 필드·타입·길이·JSON 확인 |
| 404 | `not_found` | API 경로 확인 |
| 405 | `method_not_allowed` | HTTP 메서드 확인 |
| 500 | `internal_server_error` | 일반 오류 안내. 무한 refresh/OAuth 재시도 금지 |
| 503 | `email_delivery_failed` | 잠시 후 이메일 재발송 사용 |

## 8. 운영 Android 전환과 담당 분리

Android 패키지명은 `com.bottleuniverse.app`입니다. 운영 주소는 다음 형식이며 실제 도메인은 미정입니다.

```text
API:             https://api.<도메인>
Google callback: https://auth.<도메인>/oauth/google/callback
Kakao callback:  https://auth.<도메인>/oauth/kakao/callback
이메일 인증:      https://auth.<도메인>/auth/verify-email
```

| 담당 | 작업 |
|---|---|
| 프론트 — 도메인 전에도 가능 | EAS 프로젝트·서명 키 준비, 직접 배포할 APK의 서명 SHA-256 전달 |
| 인프라·콘솔 관리자 | API/auth 도메인·TLS, 운영 callback 등록, `/.well-known/assetlinks.json` 배포, query 로그 마스킹 |
| 백엔드·인프라 | 운영 redirect/CORS 목록, 이메일 링크, DB/secret/SMTP 설정 후 기동 |
| 프론트 | EAS 공개 환경변수(`EXPO_PUBLIC_AUTH_LINK_HOST`, `EXPO_PUBLIC_AUTH_API_URL`, provider ID) 등록. OAuth 두 경로와 이메일 인증 경로 intent filter/라우팅 포함해 앱 재빌드 |
| 프론트·인프라 | App Link 도메인 `verified` 및 실제 callback 앱 복귀 검증 |
| 프론트·인프라 — Play 배포 | Play App Signing SHA-256 추가 후 스토어 설치본 재검증 |

로컬 `.env`만 수정하고 EAS 빌드에 반영됐다고 가정하지 않습니다. `assetlinks.json`의 서명은 실제 설치된 앱과 맞아야 하며 EAS 직접 배포본과 Play 배포본은 다를 수 있습니다. debug 지문은 개발/스테이징 도메인용입니다. [Android 서명·웹 연결 문서](https://developer.android.com/training/app-links/configure-assetlinks)

```bash
adb shell pm get-app-links com.bottleuniverse.app
```

호스트가 `verified`인지 확인합니다. 이후 앱이 닫힌 상태와 켜진 상태에서 OAuth·이메일 인증 복귀를 각각 검증합니다. [Android App Link 검증 문서](https://developer.android.com/training/app-links/verify-applinks)

## 9. 프론트 회신 요청과 공동 테스트

다음 공개 설정·진행 상태를 회신해 주세요. Client Secret이나 실제 인증 code/token은 포함하지 않습니다.

1. 사용 중인 Google Web client ID와 Kakao REST API 키가 백엔드 설정과 같은지 확인 결과
2. 개발용 callback URI 두 값과 콘솔 등록 완료 여부(콘솔 관리자 확인 결과)
3. Kakao 실제 scope·동의항목 설정, PKCE 사용 상태
4. Expo Web 이메일 인증 화면의 정확한 URL과 구현 여부
5. EAS 직접 배포 APK 서명 SHA-256 준비 여부, Play 서명은 발급 후 전달
6. v0.2 연동 준비 여부와 Expo Web 공동 테스트 가능한 상태

공동 테스트 순서:

- [ ] API 8000 / Web 8081 기동, v0.2·callback 라우트·CORS 확인
- [ ] Google/Kakao 신규 가입 → `/me` → refresh → logout
- [ ] 기존 계정 재로그인, 가입 화면에서 기존 계정 선택 시 닉네임 유지
- [ ] 신규 사용자가 로그인 화면을 사용했을 때 `nickname_required` → 새 OAuth 로그인
- [ ] 닉네임 중복·잘못된 입력, Kakao 이메일 미제공, 비활성 계정 오류 UI
- [ ] 정상 state 진행, 변조/누락 state에서 백엔드 호출 중단
- [ ] 각각 정상 PKCE verifier 성공, **별도 새 code**로 잘못된 verifier 거절(재사용 오류와 구분)
- [ ] 이메일 가입 → 링크 인증 → 로그인, 재발송 후 이전 링크 거절, 전송 실패 후 재발송
- [ ] 동시 요청 refresh 1회, 새 토큰 교체, refresh 실패·logout 시 로컬 토큰 제거
- [ ] 운영 도메인 설정 후 Android App Link·실제 SMTP 수신·앱 재시작·취소 흐름 검증

Kakao 이메일 미제공 UX·동의 단계, 화면 문구, iOS 출시 범위는 기획과 별도로 확정합니다. 본 문서의 현재 실행 대상은 Android/Expo Web입니다.

저장소 내 상세 문서: `docs/social-login-api.md`, `docs/email-auth-api.md`, `docs/auth-integration-checklist.md`. 본 문서는 한 파일로 전달해도 기본 설정·API·오류·테스트 기준을 확인할 수 있게 작성했습니다.
