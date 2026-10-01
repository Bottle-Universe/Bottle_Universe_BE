# 인증 연동 남은 작업 체크리스트

- 점검일: 2026-10-01
- 기준: 프론트 전달 문서(2026-09-29), 백엔드 소셜·이메일 명세 v0.2, 로컬 설정 및 실행 상태
- 범위: 이메일·Google·Kakao 인증의 개발 연동부터 Android 운영 연동까지

백엔드 코드 구현 완료와 외부 콘솔 설정 완료를 구분한다. 체크되지 않은 항목은 작업 대기 또는 완료 증거가 없는 항목이다. 프론트 최신 저장소와 Google/Kakao 관리 콘솔은 이번 점검에서 직접 확인하지 않았다. 프론트 구현 상태는 전달 문서 기준이며, 콘솔 등록은 2026-09-29 문서상 대기 상태다.

## 1. 지금 먼저: 개발용 redirect URI 등록

| 담당 | 콘솔 설정 위치 | 등록할 문자열 | 현재 근거 |
|---|---|---|---|
| 콘솔 관리 권한자(인프라/백엔드) | Google 인증 플랫폼 → 클라이언트 → 사용 중인 Web application client → 승인된 리디렉션 URI | `http://localhost:8081/oauth/google/callback` | 프론트 문서상 `redirect_uri_mismatch`, 등록 대기. 현재 콘솔 완료 여부 미확인 |
| 콘솔 관리 권한자(인프라/백엔드) | Kakao Developers → 해당 앱 → 앱 → 플랫폼 키 → REST API 키 → 카카오 로그인 리다이렉트 URI | `http://localhost:8081/oauth/kakao/callback` | 프론트 문서상 `KOE006`, 등록 대기. 현재 콘솔 완료 여부 미확인 |

- [ ] 프론트와 백엔드가 사용하는 **같은 Google client / Kakao REST API 키**의 설정을 연다.
- [ ] 위 두 URI를 추가하고 저장한다. 기존 Swagger 테스트용 `http://localhost:8000/docs`와는 별도 URI다.
- [ ] 저장된 URI 목록을 확인해 완료를 공유한다. client secret과 실제 code/token은 공유 자료에 넣지 않는다.
- [ ] Google 테스트 상태·계정 접근 권한, Kakao 로그인 활성화를 확인한다.
- [ ] frontend authorization 요청의 `redirect_uri`와 저장된 값을 대조한다. 프로토콜·호스트·포트·경로·끝 슬래시가 같아야 한다.

백엔드에 URI를 허용한 것만으로 provider 콘솔에 등록되지 않는다. `redirect_uri_mismatch`와 `KOE006`은 provider 단계의 오류이며, 우리 서버의 `400 invalid_redirect_uri`와 구분한다. 이전 URI에서 로그인에 성공했다는 기록은 새 8081 callback의 등록 완료 증거가 아니다.

공식 근거: [Google redirect URI 규칙](https://developers.google.com/identity/protocols/oauth2/web-server#httprest), [Kakao REST API 인가 코드 요청](https://developers.kakao.com/docs/ko/kakaologin/rest-api#request-code).

## 2. 개발 환경과 설정 대조

| 항목 | 기대값 | 점검 결과/남은 작업 |
|---|---|---|
| 백엔드 Google 허용 목록 | Swagger URI + `http://localhost:8081/oauth/google/callback` | 코드와 현재 설정에서 확인 완료 |
| 백엔드 Kakao 허용 목록 | Swagger URI + `http://localhost:8081/oauth/kakao/callback` | 코드와 현재 설정에서 확인 완료 |
| 백엔드 CORS | `http://localhost:8081` | 코드와 현재 설정에서 확인 완료. 새 프로세스 기동 후 실제 호출 확인 |
| Google/Kakao backend 자격증명 | 사용 중인 client의 ID/secret | 값 설정 여부 확인 완료. 프론트 ID와 동일한지·콘솔 값이 유효한지는 별도 확인 |
| 인증 API | `http://localhost:8000` | 점검 시 연결되지 않음. DB 확인 후 수정된 백엔드 기동 필요 |
| Expo Web | `http://localhost:8081` | 점검 시 연결되지 않음. 프론트 웹 서버 기동 필요 |
| 웹 callback 라우트 | `/oauth/google/callback`, `/oauth/kakao/callback` | 프론트 문서에 200 확인 기록 있음. 현재 실행 환경에서 다시 확인 |
| 별도 스캔 API | 포트 `8001` 등 | 인증 8000과 분리. 프론트의 scan/auth URL을 각각 설정 |
| 이메일 backend / 링크 | `console` / `bottleuniverse://verify` | 현재 설정 확인. Expo Web 인증 화면용 링크는 별도 설정 필요 |

- [ ] 프론트 `EXPO_PUBLIC_GOOGLE_CLIENT_ID` = 백엔드 `GOOGLE_CLIENT_ID`인지 확인한다.
- [ ] 프론트 `EXPO_PUBLIC_KAKAO_CLIENT_ID` = 백엔드 `KAKAO_CLIENT_ID`(REST API 키)인지 확인한다.
- [ ] Google secret 및 Kakao의 활성화된 client secret은 같은 client의 백엔드 값인지 확인한다.
- [ ] Google scope는 `openid`, `email`, `profile`로 구성한다. Kakao는 콘솔 동의항목과 맞는 ID를 쓴다. 필요한 항목의 예는 `profile_nickname`, `account_email`이며, 여러 항목을 명시할 때 쉼표로 구분한다. Google의 `email profile` 문자열을 그대로 복사하지 않는다. 근거: [Kakao 인가 코드 요청 파라미터](https://developers.kakao.com/docs/ko/kakaologin/rest-api#request-code).
- [ ] Kakao 이메일/프로필 동의 단계와 미제공 사용자 UX를 기획·프론트가 확정한다. BU 고유 닉네임은 가입 화면에서 받으며 provider 닉네임과 별개다. OIDC를 사용하는 경우 `openid` 설정도 함께 대조한다.
- [ ] 백엔드·웹 서버를 띄운 후 `/openapi.json`의 API 버전 `0.2.0`, 두 callback 라우트와 실제 CORS 요청을 확인한다.
- [ ] 브라우저 주소는 `localhost:8081`로 연다. `127.0.0.1`, LAN IP, 다른 포트로 바꾸면 현재 URI/CORS 설정도 함께 변경해야 한다.
- [ ] Kakao Web 플랫폼/사이트 도메인 설정은 사용하는 SDK·플랫폼 설정상 필요한 경우 `http://localhost:8081`을 등록한다. REST redirect URI 등록을 대신하지 않는다.

## 3. 백엔드 답변·명세 전달

| 프론트 요청 | 백엔드 결과 | 후속 작업 |
|---|---|---|
| 기존 사용자에게 nickname 동봉 | 스키마 검증 후 무시, 기존 사용자·닉네임 유지 | v0.2 공유, 실제 앱 확인 |
| Kakao PKCE | S256 메타데이터 및 verifier 전달 확인. 이전 실계정 성공이 PKCE를 썼다는 기록 없음 | 실제 provider의 성공/실패 검증 |
| Google Android client 필요 여부 | 현재 Web client + 시스템 브라우저 방식에서 사용하지 않음 | 프론트 설정 확인. 네이티브 SDK 도입 시 별도 검토 |
| `user_unavailable` 범위 | 소셜·refresh·me에서 비활성 사용자 403. 이메일 로그인/인증도 차단 | 프론트 토큰 삭제·재시도 중단 확인 |
| 이전 로컬 성공 URI | 기존 Swagger 테스트 URI `http://localhost:8000/docs` | 새 Expo Web URI를 별도 등록 |
| 이메일 API 명세 | [이메일 API v0.2](email-auth-api.md) 작성 완료 | 추정한 `email_conflict`를 실제 `email_already_registered`와 대조 |
| 인증 링크 형태 | 개발 custom scheme, 운영 설정 가능한 HTTPS App Link | 프론트 경로 확인, Web/운영 링크 설정 |
| 오류 envelope | `{error:{code,message}}`, 검증 오류는 `error.fields` | v0.2 적용 시점 전달, 필수 필드/JSON 오류 UI 확인 |

- [ ] 로컬 변경을 커밋·푸시해 문서와 코드를 팀이 접근할 수 있게 한다.
- [ ] [소셜 API v0.2](social-login-api.md), [이메일 API v0.2](email-auth-api.md), 이 체크리스트를 담당자에게 공유한다.

## 4. 도메인 없이 가능한 Expo Web 통합 검증

- [ ] Google/Kakao 신규 가입(닉네임 포함), 기존 계정 로그인(닉네임 생략), 가입 화면에서 기존 계정 선택을 검증한다.
- [ ] 미등록 URI 거절, 닉네임 누락·중복·문자 오류, Kakao 이메일 미제공을 확인한다.
- [ ] 정상 `state`는 진행하고 변조·누락 `state`는 프론트에서 백엔드 호출 전에 중단하는지 확인한다.
- [ ] Google/Kakao 각각 S256 challenge를 사용해 정상 verifier의 성공을 확인한다. **별도의 새 code**로 잘못된 verifier가 거절되는지 확인해 code 재사용 오류와 구분한다.
- [ ] `/me` 조회, refresh 후 이전 토큰 거절, logout 후 refresh 거절, 비활성 계정 오류의 화면 처리를 확인한다.
- [ ] 프론트 웹 인증 화면 경로를 확인한 뒤 `EMAIL_VERIFICATION_URL`을 그 URL로 설정한다. 예시 `/auth/verify-email`은 프론트 구현 여부를 먼저 확인한다.
- [ ] console 메일의 링크/토큰으로 이메일 가입 → 인증 → 로그인, 재발송 → 이전 링크 거절을 확인한다. 실제 메일 수신은 SMTP 연결 후 검증한다.

백엔드 자동 테스트 43개는 격리 DB와 가짜 provider/SMTP를 사용한다. 프론트 문서의 자동 테스트도 가짜 백엔드 기준이므로 두 결과만으로 위 실제 통합 검증이 완료되지는 않는다.

## 5. 도메인 확정 후 Android·운영 작업

| 순서 | 담당 | 작업 및 완료 기준 |
|---:|---|---|
| 1 | 프론트 | 도메인 전에도 EAS 프로젝트·서명 키 준비 가능. 직접 배포할 APK의 서명 SHA-256 전달 |
| 2 | 인프라 | `api.<도메인>`·`auth.<도메인>` 주소 및 TLS, staging/production 값 확정 |
| 3 | 인프라 + 프론트 | OAuth 두 callback의 전체 URI 확정 후 Google/Kakao 콘솔에 각각 등록 |
| 4 | 인프라 | 인증 호스트의 `/.well-known/assetlinks.json`을 리다이렉트 없이 HTTPS 200, JSON으로 제공. 패키지 `com.bottleuniverse.app` 및 실제 앱 서명 SHA-256 대조 |
| 5 | 백엔드 + 인프라 | 운영 redirect/CORS 목록, `EMAIL_VERIFICATION_URL`, DB, JWT/provider secret, SMTP 설정. migration 및 프로세스 재시작 |
| 6 | 프론트 | EAS에 `EXPO_PUBLIC_AUTH_LINK_HOST`, `EXPO_PUBLIC_AUTH_API_URL`, provider client ID 등 공개 설정 등록. 로컬 `.env` 설정만으로 EAS 빌드 적용을 가정하지 않음 |
| 7 | 프론트 | package/intent filter와 OAuth·이메일 링크 경로를 포함해 development/release 앱 재빌드 |
| 8 | 프론트 + 인프라 | `adb shell pm get-app-links com.bottleuniverse.app`에서 호스트 `verified`, 실제 로그인·메일 인증 앱 복귀 확인 |
| 9 | 공동 | 실제 SMTP 수신, 정상/취소/오류/앱 재시작·콜드 시작을 포함한 staging 인증 E2E |
| 10 | 프론트 + 인프라 | Play 배포 시 Play App Signing 인증서 SHA-256을 등록하고 스토어 설치본으로 다시 검증 |

서명은 설치된 앱을 기준으로 맞춘다. EAS APK와 Play 배포본의 서명은 다를 수 있으므로 upload 키만 등록하고 Play 앱 검증을 완료로 처리하지 않는다. debug 서명은 개발/스테이징 도메인에만 사용한다. 근거: [Android 웹사이트 연결 설정](https://developer.android.com/training/app-links/configure-assetlinks), [App Link 검증](https://developer.android.com/training/app-links/verify-applinks).

인증 호스트에는 OAuth 실패·앱 미설치·링크 미검증 시의 웹 안내 경로도 필요하다. 이메일 `/auth/verify-email`의 GET은 토큰을 소모하지 않아야 한다. reverse proxy/APM의 query·Authorization·request body 마스킹, 운영 개인정보처리방침·동의 화면 정보도 배포 항목으로 확인한다.

## 6. 남은 백엔드 운영 보강과 범위 결정

- [ ] Refresh Token family 재사용 감지 및 동시 갱신의 중복 발급 방지
- [ ] 세션 절대 만료 기간 합의 후 구현. 현재는 갱신 시 30일 재설정이며 문서의 90일은 초안
- [ ] 인증 요청 횟수 제한, 로그 마스킹, Secret 관리 및 staging 배포 검증
- [ ] 기획: Kakao 이메일 미제공·동의 정책, 가입/로그인 문구, iOS 출시 범위 확정

전체 기기 로그아웃·세션 관리, 프론트 화면 테스트 확대와 향후 보호 API용 인증 fetch 래퍼는 후속 범위다. 현재 요청을 해결하기 위해 백엔드 OAuth callback이나 닉네임 전용 API를 추가할 필요는 없다.
