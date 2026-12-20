# Bottle Universe 백엔드 현황 및 구현 로드맵

- 갱신일: 2026-12-19
- 저장소: `Bottle-Universe/Bottle_Universe_BE`
- 인증 계약: v0.2 (2026-10-01) + Apple 로그인·계정 삭제 `0008_apple_auth_delete` (2026-12-19). 상품 DB 전환: 이슈 #4 (2026-11-01). 리뷰·향미 집계: `0003_reviews` (2026-11-06), 긴 리뷰 분석 대기열 `0004_review_analysis_queue` (2026-11-07), 내보낸 데이터셋 `0005_export_dataset` (2026-11-21), 개인 기록 `0006_personal_records` (2026-11-22), 도감 목록 인덱스 `0007_products_country_name` (2026-11-23).

## 1. 현재 상태

인증, 상품 DB 구축·조회 전환, 리뷰 CRUD·슬라이더 점수·항목별 향미 집계를 구현했다. 전체 서비스의 운영 배포, 실제 AI 품질과 Android 실기기 연동은 후속 작업이다. [상품 실행 가이드](product-catalog.md), [DB 상세 스펙](database-spec.md), [인증 연동 체크리스트](auth-integration-checklist.md), [리뷰·향미 집계 명세](reviews-flavor-api.md)를 함께 본다.

| 영역 | 상태 |
|---|---|
| 인증 | 이메일 가입·인증·재발송·로그인, Google/Kakao/Apple 로그인, 고유 닉네임, refresh/logout/me, 계정 삭제(`DELETE /v1/auth/me`) 구현 |
| 인증 연동 | 공통 error envelope, redirect/CORS 목록, 비활성 계정 차단, 설정 가능한 메일 링크 구현 |
| 상품 스키마 | `products`, `product_sources`, 전역 문서 빈도 materialized view 구현 |
| 실제 데이터 | 입력 168,319행 중 168,261개 상품·출처 적재. 증류주 58건 제외, 도수 누락 4,462건 NULL |
| 조회·스캔 | API는 DB에서 최대 후보만 조회. 기존 응답·점수식·임계값 유지, CSV 전체 적재 제거 |
| 웹 보강 저장 | CSV append 대신 안정적인 웹 ID와 DB 저장. 기존 대표 상품은 자동 덮어쓰지 않음 |
| 리뷰·향미 집계 | 짧은 리뷰(슬라이더)·긴 리뷰 CRUD, 출처별 평가 행, 항목별 SUM/COUNT 집계 구현. 긴 리뷰 LLM 분석 작업자·재시도 API 구현(실제 모델 품질 미검증). 상품 AI 점수 저장은 미구현 |
| AI·향미 | 기존 코드 존재. 로컬 키 미설정 시 Stub이며 UMAP 의존성 부족으로 모델 미로드. Stub 결과는 집계에 저장하지 않음 |
| 추천 | 상품 기반 추천 API v2 구현(같은 주종 안 백분위로 비교, 다른 주종 간 탄닌·탄산·알코올 제외, 유사도 중심 정렬, 브랜드·주종 다양성). 캐시는 후속 |
| 개인 기록 | 보관함(관심·마셔 봄)·요약 통계·스캔 이력 API 구현. 로그인 스캔은 이력 자동 저장. [개인 기록 API](personal-records-api.md) |
| 도감·취향 리포트 | 국가별 상품 수·목록(지구본 ISO 코드), 마셔 본 기록 기반 15개 항목 취향 리포트. [도감 API](dogam-api.md), [개인 기록 API 5절](personal-records-api.md) |
| 커뮤니티·친구 | 목표 ERD만 설계. 테이블·API 미구현 |
| 배포 | Dockerfile, Caddy, 운영 Compose, 시작 시 migration 준비. 실제 운영 배포 미검증 |

현재 DB는 인증 4개 + 상품·출처 2개 + 리뷰·향미 평가·외부 리뷰 3개 + 개인 기록 2개 = 업무 테이블 11개와 검색 통계 view 1개다. 전체 목표는 업무 테이블 17개다. 향미용 pgvector 확장은 아직 활성화하지 않았다.

## 2. 아키텍처

```mermaid
flowchart LR
    App[Android / Expo Web] --> API[FastAPI]
    API --> Auth[인증 서비스]
    Auth --> PG[(PostgreSQL 16)]
    API --> Scan[라벨 추출]
    Scan --> Lookup[DB 후보 조회 + 기존 rerank]
    Lookup --> PG
    Lookup --> Web[웹 검색 보강]
    Web --> PG
    Lookup --> Flavor[향미 벡터 / 3D 좌표 · 후속 검증]
```

기술 구성은 Python 3.9+, FastAPI, SQLAlchemy 2, psycopg 3, Alembic이다. 상품 공통 필드는 관계형 컬럼, 가변 속성과 출처 원문은 JSONB로 저장한다. 검색은 `simple` FTS/GIN과 정확한 토큰 배열/GIN을 사용한다. 전체 corpus DF/IDF를 후보 rerank에 주입해 후보만으로 점수를 재계산하지 않는다.

## 3. 인증 현황

- 이메일 가입·소셜 신규 가입은 2~20자의 고유 닉네임을 받는다. 기존 소셜 로그인은 닉네임 생략 가능.
- 비밀번호는 Argon2, 이메일·refresh 토큰은 SHA-256 해시로 저장한다.
- Access는 15분 HS256 JWT, Refresh는 매번 회전하는 불투명 토큰이며 현재 30일 미사용 만료다.
- 로그아웃은 전달한 refresh 세션을 폐기한다. family 전체 재사용 감지·동시 갱신 보강·90일 절대 만료는 아직 구현하지 않았다.
- 공통 오류 형식은 `{error:{code,message}}`이며 검증 오류는 필요한 필드 정보만 포함한다.
- Google·Kakao는 이전 로컬 실계정 성공 기록이 있다. 새 Expo Web/Android의 state·실제 PKCE·App Link는 통합 검증이 필요하다.
- Android는 앱이 HTTPS App Link에서 code/state를 받아 state를 검증하고 기존 POST API에 code를 전달한다. 백엔드 callback API는 추가하지 않는다.
- SMTP와 운영 도메인·콘솔 등록·assetlinks 설정 완료 여부는 이번 상품 작업에서 검증하지 않았다.

인증 API·오류 코드는 [소셜 명세](social-login-api.md), [이메일 명세](email-auth-api.md), [프론트 전달 문서](frontend-auth-handoff.md)를 따른다.

## 4. 상품 API와 검증

| 메서드 | 경로 | 역할 |
|---|---|---|
| GET | `/health` | 실제 상품 수와 DB 준비 상태, 추출기·향미 상태 |
| POST | `/lookup` | 라벨 정보로 DB 검색 |
| POST | `/scan` | multipart 이미지 → 추출 → DB 조회 |
| POST | `/scan_base64` | base64 이미지 → 추출 → DB 조회 |
| GET | `/v1/products/{id}` | 상품 상세(원산지·소개·주종별 정보, 로그인 시 내 상태). [상품 상세 API](product-detail-api.md) |
| POST | `/flavor/vectorize` | 리뷰 → 15축 향미 점수. 실제 LLM 검증은 후속 |
| POST | `/flavor/position` | 향미 → 3차원 좌표. 모델 미학습 시 409 |

리뷰·향미 집계 API(`/v1/products/{id}/reviews`, `/reviews/me`, `/v1/users/me/reviews`, `/v1/products/{id}/flavor`)는 [리뷰·향미 집계 명세](reviews-flavor-api.md)에 정리했다.

상품의 `HIT`, `AMBIGUOUS`, `LOW_CONFIDENCE`, `ENRICHED`, `MISS` 응답을 유지한다. 빈 catalog나 연결 장애면 `/health`는 degraded이고 조회 전 503을 반환한다. 상품 DB가 준비된 경우 health의 ok는 AI·향미 준비 완료까지 의미하지 않는다. `auth:ready`도 실제 인증 DB 연결 점검을 의미하는 필드가 아니다.

2026-11-01 검증 결과:

- 자동 테스트 72개 통과: 기존 인증 43개 + CSV 검증·DB 장애·PostgreSQL 상품 통합 테스트 29개.
- PostgreSQL 테스트는 별도 테스트 DB의 임시 스키마를 사용한다. 원본·검증 데이터에 대한 삭제 테스트를 개발 DB에서 실행하지 않는다.
- 기존 인증 revision에서의 upgrade, 빈 테이블 생성, downgrade 후 재적용과 인증 데이터 보존 검증.
- 재적재 결과 신규 0, 갱신 0, 변경 없음 168,261. 실제 DB의 상품·출처·통계 corpus 건수 일치.
- API 시작 시 원본 CSV를 요구하지 않음. 작은 합성 fixture로 lookup 및 두 scan 경로 검증.
- 전체 데이터 대표 질의 6개에서 상태·상위 ID·응답 점수 일치. 로컬 30회 표본 p50 약 109ms / p95 약 144ms.
- 실제 외부 AI·메일·OAuth 연동과 운영 부하는 이 결과에 포함하지 않는다.

## 5. 앞으로의 구현 순서

| 순서 | 내용 | 완료 기준 |
|---|---|---|
| 완료 | 상품 DB 구축·CSV 적재·DB 조회 전환 | 0002_products, 실제 원본 적재·재적재, API 계약 및 PostgreSQL 통합 테스트 |
| 완료 | 리뷰 CRUD·슬라이더 점수·항목별 집계 | 0003_reviews, 리뷰 API 7개, 동일 가중치 SUM/COUNT 집계, PostgreSQL 통합 테스트 |
| 완료 | 긴 리뷰 LLM 분석 | 0004, 작업자 CLI·상태 전이·백오프·재시도 API, 근거 인용 검증, 늦은 결과 차단 |
| 다음 | 리뷰 분석 품질 검증 | 실제 리뷰 표본으로 점수·근거 비교, 프롬프트·effort·비용 조정, 작업자 배포 방식 합의 |
| 완료 | 추천 v2 | 같은 주종 안 상대 위치(백분위)로 비교해 주종과 상관없이 추천, 유사도 중심 정렬(리뷰 충분 가산 5%), 추천 이유에 수준 표시. 명세 9절 |
| 완료 | 내보낸 데이터셋으로 교체 | 0005, 위스키·와인 2,809개에 리뷰·점수(외부 리뷰 4,701·점수 4,665), 나머지 상품은 활성이지만 점수 없음, 향미 항목 이름 변경. 명세 10절 |
| 진행 | 상품 AI 향미 점수 | 유명 대표 상품 180개 직접 채점·적재 CLI 완료. 다음: API 결과와 비교 후 나머지 상품 일괄 분석, 맥주 쓴맛 항목 검토 |
| 완료 | 상품 기반 추천 API v1 | 공통 항목 3개·리뷰 3개 기준(설정값), AI 보충 표시, 다른 주종 포함, 추천 이유. 다음: 실제 리뷰로 품질 조정 |
| 다음 | 인증 운영 보강 | 세션 family 재사용·동시 갱신 대응, 설정 가능한 절대 만료, SMTP·rate limit·로그 마스킹 |
| 다음 | 실제 스캔·AI 품질 | 이미지 크기·형식·base64 검증, 라벨 골드셋, provider timeout/재시도·비용 관측 |
| 이후 | 향미 DB 통합 | flavor_models/product_flavors, JSONB 점수·15축 벡터·3D 좌표, 고정 모델과 버전별 backfill |
| 완료 | 개인 기록 | 0006, 보관함(관심·마셔 봄 독립, 둘 다 해제 시 삭제)·요약 통계·스캔 이력 저장/조회/삭제, 본인 기록만 접근 |
| 완료 | 상품 상세 API | 원산지(도감 국가 코드)·소개·주종별 정보, 로그인 시 관심·마셔 봄·리뷰 여부. 비활성 상품은 보관함·리뷰가 있는 본인에게만 |
| 완료 | 도감·취향 리포트 | 0007, 국가별 상품 수·목록(로그인 시 마셔 본 표시), 취향 리포트(같은 주종 안 상대 위치 기준, 두드러진 향미·변화) |
| 출시 전 | 배포와 Android E2E | staging, TLS, Secret, DB 백업·복구, App Link·실제 SMTP, 로그인→스캔→조회→향미 검증 |
| 후속 | 커뮤니티·친구 | 게시글·댓글·좋아요·친구·차단을 기능별 migration/API로 추가 |

17개 테이블/API를 한 번에 추가하지 않는다. 불필요한 닉네임 전용 API나 백엔드 OAuth callback을 추가하지 않는다. 운영 URL·비용·메일 서비스 등 인프라 선택은 담당자와 확정한다.

## 6. 남은 제약과 품질 개선

- 리뷰 대상 ‘정상 등록 상품’은 현재 `products.is_active`로 판단한다. 상품 등록·승인 상태, 미승인·삭제 상품의 리뷰·추천 처리, 공통 상품 ID는 상품 추가 담당자와 합의가 필요하다([명세 5절](reviews-flavor-api.md#5-상품-상태-처리다른-백엔드-담당자와-합의-필요)).

- 검색 통계 view를 웹 저장 때 동기 갱신한다. 큰 corpus에서는 write-back 지연이 증가할 수 있어 증분/배치 통계를 후속 검토한다.
- 후보 동률은 상품 ID로 정렬하므로 CSV 입력 순서에 따른 기존 동률 결과와 다를 수 있다. 전체 정확도는 더 큰 라벨 골드셋으로 평가한다.
- 현재 이미지 입력 제한과 손상 base64의 명시적 오류 처리는 후속 범위다.
- API 키·향미 모델 의존성·모델 artifact를 staging에서 검증해야 한다. 3D 표시 거리만으로 추천 품질을 보장하지 않는다.
- SQL 수동 수정 대신 catalog importer/repository로 검색 파생 컬럼·전역 통계를 함께 관리한다.
- 운영 자격 증명은 Secret Manager로 분리하고 HTTPS, 접근 제한, 백업 복구, 관측 지표를 검증한다.
