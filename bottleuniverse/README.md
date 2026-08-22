# 바틀 유니버스 — 라벨 스캔 → 데이터 탐색 (MVP)

라벨 이미지를 스캔해 통합 데이터셋에서 해당 술 정보를 찾아 반환하는 모듈.
MVP 범위는 **라벨 인식 → 데이터 탐색**까지. (리뷰 요약·향미/품종 지도는 다음 단계)
대상 주종: 위스키 · 와인 · 맥주 · 사케.

## 구조

```
bottleuniverse/
  config.py       임계값(θ)·검색 파라미터·경로 (환경변수로 오버라이드)
  normalize.py    ② 정규화: 다국어 토큰화, 별칭/오탈자 치환
  models.py       Product(데이터 레코드), LabelExtraction(추출 결과)
  adapters.py     카테고리별 파싱 어댑터(위스키/와인/맥주/사케)
  dataset.py      통합/Gold 스키마 자동 감지 로더 + 카테고리 필터
  matcher.py      ③④ 역색인 후보생성 + 하이브리드 스코어 + 속성 리랭크
  extractor.py    ① 라벨 인식 인터페이스 + StubExtractor(비전 모델 자리)
  pipeline.py     LookupService: 인덱스+판정+웹폴백+write-back
  api.py          HTTP API(FastAPI): /health /lookup /scan
  __main__.py     CLI(데모/단건 조회)
```

핵심 엔진(pipeline까지)은 **외부 의존성 없음**. `api.py`만 FastAPI를 쓴다.

## 파이프라인

```
LabelExtraction(①) → ②정규화 → retrieve(③후보생성+하이브리드) →
rerank(④속성부스트) → lookup 판정(HIT / AMBIGUOUS 후보3 / MISS) →
MISS면 web_search_stub → write-back(⑤캐시 축적)
```

판정 결과(status):

| status | 조건 | 반환 |
|---|---|---|
| `HIT` | `score ≥ θ_high(0.62)` | 로컬 레코드 |
| `AMBIGUOUS` | `θ_low(0.38) ≤ score < θ_high` | 후보 3개(사용자 선택) |
| `LOW_CONFIDENCE` | 미스 + 추출 confidence `< CONF_MIN(0.5)` | 재촬영 유도 + 후보 |
| `ENRICHED` | 미스 + 추출 양호 + 웹서치 성공 | 웹 유래 레코드(`trust: web_low`) |
| `MISS` | 미스 + 웹서치 없음/실패 | 없음 |

`ENRICHED` 결과는 Bronze 캐시에 write-back + 인메모리 인덱스에 증분 추가되어, **다음 조회부터 로컬 HIT**가 된다(자체 DB 축적).

## 설치 (가상환경)

프로젝트 루트에서 한 번만:
```bash
./setup.sh                      # .venv 생성 + editable 설치(pyproject)
source .venv/bin/activate
```
(핵심 엔진은 표준 라이브러리만 쓰므로, API·VLM 없이 엔진만 쓸 땐 설치 없이 import 가능.)

## 실행

### CLI
```bash
# 데모(전 주종)
python -m bottleuniverse            # 또는 콘솔 명령: bottleuniverse

# 단건 조회 → JSON
bottleuniverse --producer Macallan --expression "Fine Oak" --age 17 --json
```

### HTTP API (프론트 연동)
```bash
export ANTHROPIC_API_KEY=sk-ant-...          # (선택) 실제 라벨 인식. 없으면 Stub
uvicorn bottleuniverse.api:app --reload      # http://localhost:8000/docs
```

### 라벨 스캔 테스트
```bash
# 1) 테스트용 합성 라벨 생성 (samples/ 에 PNG)
python tools/make_labels.py

# 2) 실제 인식하려면 키를 세팅한 뒤 서버 재시작 (키는 startup에 읽힘)
export ANTHROPIC_API_KEY=sk-ant-...
uvicorn bottleuniverse.api:app
curl -s localhost:8000/health          # "extractor":"vision-llm" 확인

# 3) 이미지 업로드 → 추출 + 조회
curl -s -X POST localhost:8000/scan \
  -F "image=@samples/macallan_fineoak_17.png" | python -m json.tool
```
키 없이 Stub이면 이미지를 무시하므로, 그 땐 힌트 필드로 대체 테스트:
`curl -X POST localhost:8000/scan -F "producer=Macallan" -F "age=17"`.
본인 술 사진(jpg/png)을 `-F "image=@경로"`로 올려도 됩니다.

서버 기동 시 인덱스를 1회 빌드해 메모리에 상주(전 주종 ~15초, 약 1.1GB).
빠른 개발용으로 `BOTTLE_LIMIT=4000` 등으로 축소 가능.

## 엔드포인트

| 메서드 | 경로 | 입력 | 반환 |
|---|---|---|---|
| GET | `/health` | — | 상태·인덱스 크기 |
| POST | `/lookup` | 추출 JSON | 조회 결과 |
| POST | `/scan` | 이미지(multipart) + 힌트 | `{extraction, result}` |

### `/lookup` 예시
```bash
curl -X POST localhost:8000/lookup -H 'Content-Type: application/json' \
  -d '{"producer":"라프로익","age":"10","cask":"버번"}'
```

### 반환 형태
```jsonc
// HIT
{"status":"HIT","score":0.93,"why":{...},"product":{id,name,category,variety,
  country,region,abv,attributes,description,source}}
// AMBIGUOUS
{"status":"AMBIGUOUS","candidates":[{score,product}, ...3]}   // 사용자 선택
// MISS
{"status":"MISS","top_local_score":0.1,"web_result":{...}}     // 웹폴백+write-back
```

## 미등록 술 처리 (웹 폴백)

로컬에서 못 찾고(`< θ_low`) **추출이 양호**하면, `WebEnricher`가 Claude 웹서치로
실시간 정보를 조사해 공통 스키마로 구조화한다(→ `ENRICHED`). 결과는 캐시+인덱스에
쌓여 다음부터 로컬 HIT. `ANTHROPIC_API_KEY`가 있어야 활성화되며, 없으면 `MISS`.

추출이 **부실**(`confidence < CONF_MIN`)하면 데이터 문제가 아니라 인식 문제로 보고,
웹서치로 가지 않고 `LOW_CONFIDENCE`로 재촬영을 유도한다(불필요한 웹 호출·오답 방지).

> 웹서치는 유료(약 $10 / 1,000회)이며 미스일 때만 호출된다. 캐시 dedupe로 같은 술
> 반복 호출을 막는다.

## 실제 비전 모델 붙이기

지금 `/scan`은 `StubExtractor`라 multipart **힌트 필드**를 추출 결과로 사용한다
(비전 모델 없이 프론트 계약을 미리 검증하기 위함). 실제 배포 시
`extractor.py`의 `VisionLLMExtractor`에 이미지→JSON 호출을 구현하고
`api.py`의 `state["extractor"]`만 교체하면 나머지는 그대로 동작한다.

## 환경변수

`BOTTLE_DATASET`(CSV 경로) · `BOTTLE_CACHE`(write-back) · `BOTTLE_LIMIT`(로드 상한) ·
`BOTTLE_THETA_HIGH` · `BOTTLE_THETA_LOW` · `BOTTLE_CAND_LIMIT` · `BOTTLE_MAX_DF`.
