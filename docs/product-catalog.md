# 상품 DB 적재와 조회

- 구현일: 2026-11-01
- 이슈: [#4](https://github.com/Bottle-Universe/Bottle_Universe_BE/issues/4)
- 마이그레이션: `0001_auth` → `0002_products`. 기존 인증 revision과 인증 API는 유지한다.
- 적용 범위: 상품·출처 저장, CSV 검증/적재, DB 후보 검색과 기존 rerank, 웹 보강 DB 저장.
- 후속 범위: 실제 AI 품질, 이미지 입력 제한, 향미 모델/pgvector, 개인 기록·커뮤니티 및 배포.

## 실행

`DATABASE_URL`이 설정된 환경에서 실행한다. 기본 개발 Compose는 5432를 사용하고 기존 로컬 컨테이너는 5433을 사용하므로 자신의 `.env`와 맞춘다.

```bash
alembic upgrade head
python -m bottleuniverse.products.import_csv --input /path/to/catalog.csv --report reports/validation.json --dry-run
python -m bottleuniverse.products.import_csv --input /path/to/catalog.csv --report reports/import.json
uvicorn bottleuniverse.api:app --reload
```

CSV 경로는 적재 CLI에서만 필요하다. API는 원본 CSV가 없거나 다른 컴퓨터에 있어도 DB만으로 실행된다. 기존 `python -m bottleuniverse --data FILE`와 `LookupService`는 오프라인 CSV 비교 도구로 남겨 두었다. API가 사용하는 서비스는 `DatabaseLookupService`다.

CSV와 로컬 보고서는 Git/Docker 컨텍스트에서 제외한다. 원본은 Downloads 파일을 수정하지 않고 읽었다. 작은 합성 fixture만 저장소에 포함한다.

## 검증과 재적재

- 한글 통합 CSV와 영문 Gold CSV를 지원한다. UTF-8 BOM 및 긴 설명/리뷰를 처리한다.
- ID 중복, 필수값, malformed 행·JSON, NUL, 숫자의 유한성·범위·소수 정밀도를 검사한다.
- 4개 지원 주종 밖의 행은 제외 사유와 건수를 보고한다. 도수 누락은 NULL로 유지한다.
- 검증한 정규화 snapshot을 임시 파일에 저장한 뒤, 오류가 없을 때 하나의 DB 트랜잭션으로 적재한다. 검증 실패 시 쓰지 않으며 적재 중 실패하면 전체를 롤백한다.
- 동일 ID가 다른 출처 소유이면 적재를 거절한다. 상품명만으로 합치지 않는다.
- 기존 출처의 content hash가 같고 상품이 활성 상태이면 `unchanged`로 처리한다. 변경 행만 upsert하며 기존 출처 검수 상태는 유지한다.
- 보고서에 SHA-256, 입력/유효/제외/오류, 신규/갱신/변경 없음, 누락 도수와 오류 행 예시를 기록한다. 오류 예시는 최대 100개다. 실패 시 종료 코드는 1이다.
- `--batch-size` 기본값은 250, 허용 범위는 1~1000이다. 배치는 SQL 크기를 제한하며 부분 커밋을 하지 않는다.

## 스키마와 검색

`products`는 기본 상품 필드, 주종별 JSONB 속성, 검색 파생 컬럼을 저장한다. `product_sources`는 안정적인 `(source_name, source_key)`와 원본 행의 해시·내용, 수집 시각, 검수 상태를 저장한다. 원본 리뷰와 `주종_원문`도 출처 JSONB에서 보존한다. CSV를 옮겼다는 이유로 검수 완료로 표시하지 않으며 기본 검수 상태는 `unreviewed`다.

실제 CSV의 출처 문자열은 초기 설계의 VARCHAR(32)를 넘으므로 `products.source`와 `product_sources.source_name`은 TEXT로 변경했다. 기존 API 출처 문자열을 자르지 않는다.

검색은 다음 순서다.

1. 기존 한·영 별칭, OCR 표기, CJK 정규화로 질의 토큰 생성.
2. `simple` FTS/GIN 및 정확한 `search_tokens TEXT[]`/GIN으로 OR 후보 검색. Python 토큰과 PostgreSQL 파서가 다를 수 있어 배열 검색도 사용한다.
3. 전체 상품의 문서 빈도로 너무 흔한 단어를 제외하고, 겹치는 토큰 수와 상품 ID 순으로 최대 `CAND_LIMIT`개를 선택한다. `category`를 주면 해당 주종으로 후보를 제한한다.
4. 후보의 lexical/semantic·속성 rerank와 판정 임계값은 기존 Matcher를 사용한다. 후보 집합의 DF로 다시 계산하지 않고 전체 corpus DF/IDF를 주입한다.

`product_term_stats`는 전역 문서 빈도 materialized view다. `token=''` 행에 활성 상품 수를 보관한다. 적재와 웹 write-back은 같은 advisory writer lock 아래 통계를 갱신한 뒤 커밋한다. 조회는 REPEATABLE READ로 후보와 통계를 같은 snapshot에서 읽는다. SQL로 상품을 직접 수정하면 검색 파생 컬럼과 통계가 어긋날 수 있으므로 importer/repository를 사용한다. `search_doc`는 search_text 변경 시 DB trigger가 갱신한다.

동률 후보는 상품 ID로 정렬한다. 기존 CSV의 행 순서에 따른 동률 선택과 다를 수 있으므로 모든 질의의 동일 결과를 보장하는 것은 아니다. 기존 점수식·임계값은 유지한다.

## 웹 보강 저장

기존 응답의 `ENRICHED`, `trust=web_low`를 유지하면서 CSV append를 제거했다. 이름·생산자·주종·연산·빈티지·캐스크·도수·지역으로 안정적인 SHA-256 웹 ID를 생성한다. 기존 상품/검수 값을 자동으로 덮어쓰지 않는다. 웹 출처는 `unreviewed`이고 provider confidence는 사실 검증 여부와 구분한다.

기존과 같은 응답 계약을 유지한다.

- `POST /lookup`
- `POST /scan`
- `POST /scan_base64`
- `HIT / AMBIGUOUS / LOW_CONFIDENCE / ENRICHED / MISS`

빈 상품 DB·DB 장애는 `/health`의 `degraded`와 조회 전 `503 catalog_unavailable`로 구분한다. `/health`의 `auth:ready`는 기존 표기를 유지하며 실제 인증 DB 통합 상태를 증명하는 필드는 아니다. 상품 준비 상태와 AI 준비 상태도 별개다.

## 테스트와 현장 검증

```bash
pytest -q
# 최초 한 번: 별도 PostgreSQL 테스트 컨테이너 기동 후 ready 상태 확인
docker run --rm -d --name bottle-catalog-test -e POSTGRES_USER=bottle -e POSTGRES_PASSWORD=bottle -e POSTGRES_DB=catalog_test -p 127.0.0.1:55435:5432 pgvector/pgvector:pg16
docker exec bottle-catalog-test pg_isready -U bottle -d catalog_test
# 별도 일회용 PostgreSQL 주소를 지정하면 통합 테스트도 실행
TEST_DATABASE_URL=postgresql+psycopg://bottle:bottle@localhost:55435/catalog_test pytest -q
# 테스트 종료 후 일회용 컨테이너 제거
docker stop bottle-catalog-test
python tools/verify_catalog.py --report reports/catalog-api-check.json
# 오프라인 기존 Matcher와 같은 원본 데이터의 결과 비교도 가능
python tools/verify_catalog.py --report reports/catalog-comparison.json --legacy-csv /path/to/catalog.csv
```

검증 도구는 외부 AI와 향미 서비스를 끈 채 DB/API만 측정한다. PostgreSQL 테스트는 임시 스키마를 생성·제거하며, 프로젝트 데이터가 없는 별도 테스트 DB를 사용한다. CI에서 이 테스트와 `alembic upgrade head`를 실행한다.

2026-11-01 로컬 검증:

| 항목 | 결과 |
|---|---|
| 원본 해시 | `ffa28b83c1247feb174a74d70a4a40d1c0a5af26a88dfa5926e5380df856a44f` |
| 입력 / 적재 / 제외 / 오류 | 168,319 / 168,261 / 58(증류주) / 0 |
| 상품 / 출처 / 통계 corpus | 각 168,261 |
| 누락 도수 | 4,462건 NULL 유지 |
| 재적재 | 신규 0, 갱신 0, 변경 없음 168,261 |
| 전체 데이터 대표 질의 비교 | 6/6 상태·상위 ID·응답 점수 일치 |
| DB API 조회 30회 | p50 약 109ms, p95 약 144ms |

위 시간은 로컬 단일 호출 표본이며 운영 부하 성능이나 전체 검색 정확도를 보장하지 않는다. 합성 fixture에서는 응답 전체를 기존 방식과 비교한다. 실제 CSV·API 검증 결과는 `reports/catalog-validation.json`, `reports/catalog-import.json`, `reports/catalog-reimport.json`, `reports/catalog-api-check.json`에 남겼다.

## 현재 운영상 제약

- 전역 통계 materialized view를 웹 상품 추가 시에도 동기 갱신한다. 큰 corpus에서는 웹 fallback 응답이 느려질 수 있다. 호출량을 관측한 뒤 증분 통계/배치 반영을 검토해야 한다.
- CSV 적재는 한 트랜잭션이므로 대량 변경 중에는 다른 catalog writer가 대기한다. 반복된 동일 입력은 통계 갱신 없이 건너뛴다.
- 실제 AI 인식과 웹 검색 API, 향미 모델은 이번 범위에서 검증하지 않았다. pgvector 확장도 이 migration에서 활성화하지 않는다.
