#!/usr/bin/env python3
"""
바틀 유니버스 — 라벨 매칭 코어 프로토타입 (③ 하이브리드 검색 + ④ 리랭크 + 폴백)

파이프라인:
    라벨 추출 JSON  →  ② 정규화  →  ③ 하이브리드 후보검색(lexical ∪ semantic)
                   →  ④ 속성 리랭크  →  판정(hit / 3후보 폴백 / miss)
                   →  miss 시 웹서치 스텁 → 캐시 write-back(Bronze append)

설계 메모
- 순수 stdlib. 외부 서비스/패키지 없음.
- lexical  : 토큰 Jaccard + 문자 SequenceMatcher (rapidfuzz/pg_trgm 대역)
- semantic : name+brand+description+attributes 위의 TF-IDF 코사인 (임베딩 대역)
- 실데이터 교체: --data gold_product.csv (아래 Gold 스키마 헤더면 그대로 동작)

Gold product 스키마 (시스템.md):
  id, source, source_id, name, brand, category, variety,
  abv, price_usd, country, region, rating, rating_count,
  description, attributes(JSON)   # 위스키: {age, cask, distillery, bottler, vintage, abv}
"""

from __future__ import annotations
import argparse, csv, json, math, re, sys, os
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

# ── 판정 임계값 (실 라벨 20~30장으로 튜닝 대상) ────────────────────────────
THETA_HIGH = 0.62   # ≥ : 바로 표시
THETA_LOW  = 0.38   # θ_low~θ_high : 후보 3개 폴백 / < : miss
TOP_K      = 20     # 하이브리드 후보 union 상한

# ── ② 정규화 ────────────────────────────────────────────────────────────
NOISE_TOKENS = {
    "single", "malt", "scotch", "whisky", "whiskey", "the", "of", "aged",
    "years", "year", "old", "yo", "distillery", "reserve", "limited",
    "edition", "cask", "strength", "bottled", "highland", "speyside",
}
# 토큰 레벨 별칭(한글↔영문, 표기 변형). 값에 공백 있으면 다시 토큰화됨.
TOKEN_ALIAS = {
    "맥캘란": "macallan", "글렌피딕": "glenfiddich", "라프로익": "laphroaig",
    "발베니": "balvenie", "글렌리벳": "glenlivet", "글렌리벴": "glenlivet",
    "라가불린": "lagavulin", "아드벡": "ardbeg", "하이랜드파크": "highland park",
    "셰리": "sherry", "버번": "bourbon", "피트": "peat",
    "glenfidich": "glenfiddich",  # 흔한 OCR 오탈자
}

def norm_text(s: str | None) -> str:
    if not s:
        return ""
    s = s.lower().strip()
    # 구두점만 제거, 전 스크립트(한글·한자·가나·라틴) 유지 → 사케/전 주종 대응
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    # 토큰별 별칭 치환(다국어 동의어 정규화의 핵심 지점)
    return " ".join(TOKEN_ALIAS.get(t, t) for t in s.split())

def norm_age(v: Any) -> int | None:
    """'12yr' / '12 years' / '12년' / 12 → 12"""
    if v is None or v == "":
        return None
    m = re.search(r"\d+", str(v))
    return int(m.group()) if m else None

def tokens(s: str) -> list[str]:
    return [t for t in norm_text(s).split() if t and t not in NOISE_TOKENS]

# ── 데이터 모델 ──────────────────────────────────────────────────────────
@dataclass
class Product:
    id: str
    name: str
    brand: str = ""
    category: str = ""
    variety: str = ""
    abv: float | None = None
    price_usd: float | None = None
    country: str = ""
    region: str = ""
    rating: float | None = None
    description: str = ""
    attributes: dict = field(default_factory=dict)
    source: str = ""

    def match_key(self) -> str:
        a = self.attributes or {}
        parts = [a.get("producer", ""), self.brand, self.name,
                 str(a.get("age", "") or ""), str(a.get("vintage", "") or "")]
        return " ".join(tokens(" ".join(str(p) for p in parts)))

    def doc_text(self) -> str:
        a = self.attributes or {}
        return " ".join(tokens(" ".join(str(x) for x in [
            self.name, self.brand, a.get("producer", ""), a.get("cask", ""),
            a.get("varietal", ""), a.get("style", ""), a.get("grade", ""),
            self.variety, self.region, self.description,
        ])))

@dataclass
class LabelExtraction:
    """① Vision-LLM 추출 결과 스텁 (필드별 null 허용)."""
    distillery: str | None = None
    brand: str | None = None
    expression: str | None = None
    age: Any = None
    abv: float | None = None
    cask: str | None = None
    vintage: Any = None

    def query_key(self) -> str:
        parts = [self.distillery or "", self.brand or "", self.expression or "",
                 str(norm_age(self.age) or "")]
        return " ".join(tokens(" ".join(parts)))

    def query_doc(self) -> str:
        parts = [self.distillery, self.brand, self.expression, self.cask]
        return " ".join(tokens(" ".join(p for p in parts if p)))

# ── 매칭 엔진 (역색인 후보생성 → 후보에만 정밀 스코어링) ─────────────────
# 18만 건 전수 스캔을 피하려고, 쿼리 토큰의 postings union으로 후보를 좁힌 뒤
# 그 소수 후보(수백 개)에만 lexical/semantic 스코어를 계산한다.
CAND_LIMIT = 600     # 정밀 스코어링할 최대 후보 수
MAX_DF     = 8000    # 이보다 흔한 토큰은 후보생성에서 제외(비변별적)

class Matcher:
    def __init__(self, products: list[Product]):
        self.products = products
        self.keys = [p.match_key() for p in products]
        self.doc_tokens = [p.doc_text().split() for p in products]
        # df / idf
        N = len(products)
        df = Counter()
        for toks in self.doc_tokens:
            df.update(set(toks))
        self.N = N
        self.idf = {t: math.log((N + 1) / (c + 1)) + 1 for t, c in df.items()}
        self.default_idf = math.log(N + 1) + 1
        # 역색인: token → [doc idx]  (key ∪ doc 토큰, 희귀 토큰만)
        self.postings: dict[str, list[int]] = {}
        for i, (k, dt) in enumerate(zip(self.keys, self.doc_tokens)):
            for t in set(k.split()) | set(dt):
                self.postings.setdefault(t, []).append(i)
        self.df = df

    def _vec(self, toks: list[str]) -> dict[str, float]:
        tf = Counter(toks)
        L = max(1, len(toks))
        v = {t: (c / L) * self.idf.get(t, self.default_idf) for t, c in tf.items()}
        nrm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / nrm for t, x in v.items()}

    @staticmethod
    def _cos(a: dict, b: dict) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(w * b.get(t, 0.0) for t, w in a.items())

    def _lex(self, qkey: str, qset: set, idx: int) -> float:
        kset, k = set(self.keys[idx].split()), self.keys[idx]
        jac = len(qset & kset) / len(qset | kset) if (qset | kset) else 0.0
        ratio = SequenceMatcher(None, qkey, k).ratio()
        return 0.6 * jac + 0.4 * ratio

    # ③ 역색인으로 후보 좁히고, 후보에만 하이브리드 스코어
    def retrieve(self, ex: LabelExtraction) -> list[tuple[int, float, float]]:
        qkey = ex.query_key()
        qset = set(qkey.split())
        qdoc = ex.query_doc().split()
        qtoks = qset | set(qdoc)
        # 후보 생성: 변별적 토큰의 postings 커버리지 카운트
        cov = Counter()
        for t in qtoks:
            post = self.postings.get(t)
            if post and self.df.get(t, 0) <= MAX_DF:
                for i in post:
                    cov[i] += 1
        if not cov:
            return []
        cands = [i for i, _ in cov.most_common(CAND_LIMIT)]
        qvec = self._vec(qdoc)
        out = []
        for i in cands:
            lex = self._lex(qkey, qset, i)
            sem = self._cos(qvec, self._vec(self.doc_tokens[i]))
            out.append((i, lex, sem))
        return out

    # ④ 리랭크: 속성 부스트(하드 필터 X — 라벨 인식 오류 허용). 전 주종 공통.
    def rerank(self, ex: LabelExtraction, cands) -> list[tuple[Product, float, dict]]:
        q_age = norm_age(ex.age)
        q_dist = norm_text(ex.distillery) if ex.distillery else None
        q_vint = norm_age(ex.vintage)
        scored = []
        for i, lex, sem in cands:
            p = self.products[i]
            a = p.attributes or {}
            base = 0.55 * lex + 0.45 * sem
            boost, why = 0.0, {}
            # 생산자(증류소·와이너리·브루어리) — 전 주종 공통: attributes.producer
            if q_dist:
                pd = norm_text(a.get("producer") or p.brand)
                if pd and (q_dist in pd or pd in q_dist):
                    boost += 0.12; why["producer"] = "+0.12 match"
                elif pd:
                    boost -= 0.15; why["producer"] = "-0.15 mismatch"
            # 숙성년수(위스키)
            if q_age is not None and norm_age(a.get("age")) is not None:
                if q_age == norm_age(a.get("age")):
                    boost += 0.10; why["age"] = "+0.10 match"
                else:
                    boost -= 0.06; why["age"] = "-0.06 diff"
            # 빈티지(와인 등)
            if q_vint is not None and norm_age(a.get("vintage")) is not None:
                if q_vint == norm_age(a.get("vintage")):
                    boost += 0.10; why["vintage"] = "+0.10 match"
                else:
                    boost -= 0.05; why["vintage"] = "-0.05 diff"
            # ABV
            if ex.abv and a.get("abv"):
                if abs(float(ex.abv) - float(a["abv"])) <= 0.5:
                    boost += 0.05; why["abv"] = "+0.05 match"
            # cask/oak
            if ex.cask and a.get("cask") and norm_text(ex.cask) in norm_text(a["cask"]):
                boost += 0.05; why["cask"] = "+0.05 match"
            final = max(0.0, min(1.0, base + boost))
            why["base"] = round(base, 3)
            scored.append((p, final, why))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:50]

# ── ⑤ 웹서치 폴백 스텁 + write-back ─────────────────────────────────────
def web_search_stub(ex: LabelExtraction) -> Product | None:
    """실제로는 LLM+웹서치. 여기선 구조화 결과 스텁을 반환."""
    name = " ".join(x for x in [ex.brand or ex.distillery, ex.expression,
                                (f"{norm_age(ex.age)}yo" if norm_age(ex.age) else "")] if x)
    if not name.strip():
        return None
    return Product(
        id=f"web_{abs(hash(name)) % 10**6}", source="web_ondemand",
        name=name.strip(), brand=ex.brand or ex.distillery or "",
        category="unknown",
        attributes={"producer": ex.distillery, "age": norm_age(ex.age),
                    "vintage": norm_age(ex.vintage), "cask": ex.cask, "abv": ex.abv},
        description="(web-derived, 구조화 스텁)",
    )

def write_back(p: Product, path: str) -> None:
    """Bronze append — 다음 조회부터 로컬 히트."""
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["id", "source", "name", "brand", "category", "attributes"])
        w.writerow([p.id, p.source, p.name, p.brand, p.category,
                    json.dumps(p.attributes, ensure_ascii=False)])

# ── 최상위 조회: 판정 로직 ───────────────────────────────────────────────
def lookup(matcher: Matcher, ex: LabelExtraction, cache_path: str) -> dict:
    ranked = matcher.rerank(ex, matcher.retrieve(ex))
    top = ranked[0] if ranked else None
    top_score = top[1] if top else 0.0

    if top and top_score >= THETA_HIGH:
        return {"status": "HIT", "product": top[0], "score": top_score,
                "why": top[2]}
    if top and top_score >= THETA_LOW:
        return {"status": "AMBIGUOUS", "candidates": ranked[:3]}
    # miss → 웹서치 → write-back
    web = web_search_stub(ex)
    if web:
        write_back(web, cache_path)
    return {"status": "MISS", "web_result": web, "top_local": top_score}

# ── 내장 위스키 샘플 (실데이터 없을 때) ──────────────────────────────────
def sample_products() -> list[Product]:
    raw = [
        ("w1", "The Macallan 12 Sherry Oak", "The Macallan", "The Macallan", 40.0,
         "리치 셰리, 건포도, 오렌지, 우디 스파이스", {"producer": "The Macallan", "age": 12, "cask": "sherry oak", "abv": 40.0}),
        ("w2", "The Macallan 18 Sherry Oak", "The Macallan", "The Macallan", 43.0,
         "진한 셰리, 말린 과일, 진저, 긴 피니시", {"producer": "The Macallan", "age": 18, "cask": "sherry oak", "abv": 43.0}),
        ("w3", "Glenfiddich 12 Year Old", "Glenfiddich", "Glenfiddich", 40.0,
         "배, 사과, 오크, 가벼운 바디", {"producer": "Glenfiddich", "age": 12, "cask": "bourbon/sherry", "abv": 40.0}),
        ("w4", "Glenfiddich 15 Solera", "Glenfiddich", "Glenfiddich", 40.0,
         "허니, 마지판, 스파이스, 솔레라 숙성", {"producer": "Glenfiddich", "age": 15, "cask": "solera", "abv": 40.0}),
        ("w5", "Laphroaig 10 Year Old", "Laphroaig", "Laphroaig", 40.0,
         "강한 피트, 요오드, 해조, 스모크", {"producer": "Laphroaig", "age": 10, "cask": "bourbon", "abv": 40.0}),
        ("w6", "Lagavulin 16 Year Old", "Lagavulin", "Lagavulin", 43.0,
         "피트, 셰리, 다크 프룻, 스모키 피니시", {"producer": "Lagavulin", "age": 16, "cask": "sherry", "abv": 43.0}),
        ("w7", "The Balvenie DoubleWood 12", "The Balvenie", "The Balvenie", 40.0,
         "허니, 바닐라, 셰리 마감, 부드러움", {"producer": "The Balvenie", "age": 12, "cask": "double wood", "abv": 40.0}),
        ("w8", "Ardbeg 10 Year Old", "Ardbeg", "Ardbeg", 46.0,
         "강렬한 피트, 레몬, 타르, 에스프레소", {"producer": "Ardbeg", "age": 10, "cask": "bourbon", "abv": 46.0}),
        ("w9", "Highland Park 12 Viking Honour", "Highland Park", "Highland Park", 40.0,
         "헤더 허니, 은은한 스모크, 시트러스", {"producer": "Highland Park", "age": 12, "cask": "sherry", "abv": 40.0}),
        ("w10", "Glenlivet 12 Double Oak", "The Glenlivet", "The Glenlivet", 40.0,
         "플로럴, 사과, 바닐라, 부드러움", {"producer": "The Glenlivet", "age": 12, "cask": "double oak", "abv": 40.0}),
    ]
    return [Product(id=i, name=n, brand=b, variety=v, abv=abv, category="whisky",
                    description=d, attributes=a, source="sample")
            for (i, n, b, v, abv, d, a) in raw]

# ── 카테고리별 파싱 어댑터 ───────────────────────────────────────────────
# 통합 데이터셋엔 age/cask/vintage/producer 컬럼이 없어 이름·설명에서 파싱한다.
# 주종마다 이름 구조와 의미 있는 속성이 달라 어댑터를 분리한다.
ALLOWED_CATEGORIES = {"위스키", "와인", "맥주", "사케"}   # 증류주 제외

_AGE_RE   = re.compile(r"(\d{1,2})\s*(?:year old|years old|year|yr|yo|y\.o\.|년)", re.I)
_YEAR_RE  = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")
CASK_WORDS = ["sherry", "bourbon", "port", "oloroso", "pedro ximenez", "px",
              "madeira", "rum", "virgin oak", "first fill", "double wood",
              "doublewood", "triple wood", "cognac", "marsala", "sauternes"]
# 사케 특정명칭
SAKE_GRADES = ["純米大吟醸", "純米吟醸", "特別純米", "純米", "大吟醸", "吟醸",
               "特別本醸造", "本醸造", "준마이다이긴조", "다이긴조", "긴조", "준마이"]

def _producer_head(name: str, cut_at_year: bool = False) -> str:
    """이름 선두에서 생산자 구절 추출. 콤마/괄호/첫 숫자(또는 연도) 앞까지."""
    nm = re.split(r"[,(]", name or "")[0]
    if cut_at_year:                       # 와인: 'Winery YEAR ...' → 연도 앞까지
        nm = _YEAR_RE.split(nm)[0]
    nm = re.split(r"\s+\d", nm)[0]        # 그 외: 첫 숫자 앞까지
    return nm.strip()

def _attrs_whisky(name, desc, variety, region):
    a: dict[str, Any] = {"producer": _producer_head(name)}
    m = _AGE_RE.search(name) or _AGE_RE.search(desc or "")
    if m:
        a["age"] = int(m.group(1))
    v = _YEAR_RE.search(name)
    if v:
        a["vintage"] = int(v.group(1))
    hay = f"{name} {desc or ''}".lower()
    for c in CASK_WORDS:                  # cask는 위스키에서만
        if c in hay:
            a["cask"] = c
            break
    return a

def _attrs_wine(name, desc, variety, region):
    a: dict[str, Any] = {"producer": _producer_head(name, cut_at_year=True)}
    v = _YEAR_RE.search(name or "")
    if v:
        a["vintage"] = int(v.group(1))
    if variety:                          # 품종은 주종 컬럼에서
        a["varietal"] = variety
    # 이름의 (지역) 괄호 추출, 없으면 원산지_지역
    par = re.search(r"\(([^)]+)\)", name or "")
    a["region"] = (par.group(1).strip() if par else region) or ""
    return a                              # cask 없음 → 'wine' 오탐 제거

def _attrs_beer(name, desc, variety, region):
    a: dict[str, Any] = {"producer": _producer_head(name)}
    if variety:
        a["style"] = variety             # 스타일 = 주종(알트비어 등)
    return a

def _attrs_sake(name, desc, variety, region):
    a: dict[str, Any] = {"producer": (name or "").strip()}  # 브랜드=이름(CJK)
    hay = f"{name} {desc or ''}"
    for g in SAKE_GRADES:                # 특정명칭(준마이/다이긴조 등)
        if g in hay:
            a["grade"] = g
            break
    return a

_ADAPTERS = {"위스키": _attrs_whisky, "와인": _attrs_wine,
             "맥주": _attrs_beer, "사케": _attrs_sake}

def derive_attrs(category: str, name: str, desc: str,
                 variety: str = "", region: str = "") -> dict:
    fn = _ADAPTERS.get(category, _attrs_whisky)
    return fn(name, desc, variety, region)

def load_products(path: str, category: str | None = "위스키",
                  limit: int | None = None) -> list[Product]:
    csv.field_size_limit(10**7)
    all_cats = category in (None, "", "all", "ALL", "전체")
    out: list[Product] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        integrated = "이름" in (r.fieldnames or [])
        for row in r:
            if integrated:
                cat = row.get("카테고리", "")
                if all_cats:
                    if cat not in ALLOWED_CATEGORIES:   # 증류주 등 제외
                        continue
                elif cat != category:
                    continue
                name = row.get("이름", "")
                variety, region = row.get("주종", ""), row.get("원산지_지역", "")
                attrs = derive_attrs(cat, name, row.get("설명", ""), variety, region)
                attrs["abv"] = float(row["도수"]) if row.get("도수") else None
                out.append(Product(
                    id=row.get("id", ""), name=name, brand=attrs.get("producer", ""),
                    category=cat, variety=variety,
                    abv=attrs["abv"], country=row.get("원산지_국가", ""),
                    region=region,
                    description=row.get("설명", "") or row.get("리뷰", ""),
                    attributes=attrs, source=row.get("출처", "")))
            else:  # Gold 스키마
                try:
                    attrs = json.loads(row.get("attributes") or "{}")
                except Exception:
                    attrs = {}
                out.append(Product(
                    id=row.get("id", ""), name=row.get("name", ""),
                    brand=row.get("brand", ""), category=row.get("category", ""),
                    variety=row.get("variety", ""),
                    abv=float(row["abv"]) if row.get("abv") else None,
                    country=row.get("country", ""), region=row.get("region", ""),
                    description=row.get("description", ""), attributes=attrs,
                    source=row.get("source", "gold")))
            if limit and len(out) >= limit:
                break
    return out

# ── 반환 포맷 (조회 결과 = 매칭된 레코드 전체) ───────────────────────────
def record(p: Product) -> dict:
    d = p.description or ""
    return {"id": p.id, "name": p.name, "category": p.category,
            "variety": p.variety, "country": p.country, "region": p.region,
            "abv": p.abv, "attributes": p.attributes,
            "description": (d[:200] + "…") if len(d) > 200 else d,
            "source": p.source}

def result_payload(res: dict) -> dict:
    """조회 결과를 앱이 소비할 JSON으로 직렬화."""
    st = res["status"]
    if st == "HIT":
        return {"status": st, "score": round(res["score"], 3),
                "why": res["why"], "product": record(res["product"])}
    if st == "AMBIGUOUS":
        return {"status": st, "candidates": [
            {"score": round(s, 3), "product": record(p)}
            for p, s, _ in res["candidates"]]}
    return {"status": st, "top_local_score": round(res["top_local"], 3),
            "web_result": record(res["web_result"]) if res["web_result"] else None}

# ── 데모 ─────────────────────────────────────────────────────────────────
def show(title: str, ex: LabelExtraction, res: dict):
    print(f"\n{'='*70}\n▶ {title}")
    shown = {k: v for k, v in ex.__dict__.items() if v is not None}
    print(f"  라벨추출: {json.dumps(shown, ensure_ascii=False)}")
    st = res["status"]
    if st == "HIT":
        p = res["product"]
        print(f"  → [HIT {res['score']:.3f}] {p.name}")
        print(f"     {p.variety} | {p.country} {p.region} | {p.abv}% | 파싱속성={p.attributes}")
        print(f"     근거: {res['why']}")
        print(f"     설명: {(p.description or '')[:110]}…")
    elif st == "AMBIGUOUS":
        print("  → [AMBIGUOUS] 후보 3개 제시(사용자 선택 폴백):")
        for rank, (p, s, _) in enumerate(res["candidates"], 1):
            print(f"     {rank}. {s:.3f}  {p.name}  ({p.attributes.get('age','?')}yo)")
    else:
        w = res["web_result"]
        print(f"  → [MISS] 로컬최고 {res['top_local']:.3f} < θ_low → 웹서치 폴백")
        if w:
            print(f"     웹결과 구조화: {w.name}  →  캐시 write-back(id={w.id})")

# 전 주종 스캔→탐색 테스트 (distillery = 생산자/증류소/와이너리/브루어리)
DEMOS = [
    ("위스키 — 정상 인식",
     LabelExtraction(distillery="Macallan", expression="Fine Oak", age="17yr")),
    ("위스키 — 한글 라벨 별칭 정규화",
     LabelExtraction(distillery="라프로익", age="10년", cask="버번")),
    ("와인 — 빈티지+품종 (Pinot Gris)",
     LabelExtraction(distillery="Rainstorm", expression="Pinot Gris", vintage="2013")),
    ("와인 — 소믈리에 서술 매칭 (Riesling)",
     LabelExtraction(distillery="St. Julian", expression="Reserve Late Harvest Riesling", vintage="2013")),
    ("맥주 — 스타일 인식 (Long Trail Ale)",
     LabelExtraction(distillery="Long Trail", expression="Ale", abv=5.0)),
    ("사케 — CJK 라벨 (男山)",
     LabelExtraction(distillery="男山")),
    ("MISS — 미등록 술 (웹서치 폴백 + write-back)",
     LabelExtraction(distillery="Ki One", expression="Tiger Edition", age="3")),
]

def main():
    ap = argparse.ArgumentParser(description="바틀 유니버스 라벨 매칭 코어")
    ap.add_argument("--data", help="통합/Gold CSV 경로 (없으면 내장 샘플)")
    ap.add_argument("--category", default="all", help="통합 필터: all(위스키·와인·맥주·사케·기본) | 위스키 | 와인 | 맥주 | 사케")
    ap.add_argument("--limit", type=int, help="로드 상한(디버깅)")
    ap.add_argument("--cache", default="/tmp/cache_bronze.csv", help="write-back 대상")
    # 단건 조회: Vision-LLM 추출 결과를 주입 → 매칭 레코드 반환
    ap.add_argument("--distillery"); ap.add_argument("--expression")
    ap.add_argument("--age"); ap.add_argument("--abv", type=float)
    ap.add_argument("--cask"); ap.add_argument("--vintage")
    ap.add_argument("--json", action="store_true", help="반환 JSON만 출력")
    args = ap.parse_args()

    import time
    t0 = time.time()
    products = load_products(args.data, args.category, args.limit) if args.data \
        else sample_products()
    m = Matcher(products)
    if not args.json:
        src = f"통합 CSV/{args.category}" if args.data else "내장 샘플"
        print(f"데이터셋 로드+인덱싱: {len(products)}종 ({src}) "
              f"in {time.time()-t0:.2f}s  |  θ_high={THETA_HIGH}, θ_low={THETA_LOW}")

    single = any([args.distillery, args.expression, args.age,
                  args.abv, args.cask, args.vintage])
    if single:
        ex = LabelExtraction(distillery=args.distillery, expression=args.expression,
                             age=args.age, abv=args.abv, cask=args.cask,
                             vintage=args.vintage)
        res = lookup(m, ex, args.cache)
        payload = result_payload(res)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            show("단건 조회", ex, res)
            print(f"\n반환 JSON:\n{json.dumps(payload, ensure_ascii=False, indent=2)}")
        return

    for title, ex in DEMOS:
        show(title, ex, lookup(m, ex, args.cache))
    print(f"\n{'='*70}\n완료. write-back 캐시: {os.path.abspath(args.cache)}")

if __name__ == "__main__":
    main()
