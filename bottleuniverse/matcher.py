"""③④ 매칭 엔진 — 역색인 후보생성 → 후보에만 하이브리드 스코어 → 속성 리랭크.

18만 건 전수 스캔을 피하려고, 쿼리 토큰의 postings union으로 후보를 좁힌 뒤
그 소수 후보(수백 개)에만 lexical/semantic 스코어를 계산한다.

확장 포인트: semantic을 임베딩으로 교체하려면 _vec/_cos 만 갈아끼우면 된다.
"""
from __future__ import annotations
import math
from collections import Counter
from difflib import SequenceMatcher

from .config import CAND_LIMIT, MAX_DF
from .models import Product, LabelExtraction
from .normalize import norm_text, norm_age


class Matcher:
    def __init__(self, products: list[Product], *, corpus_size=None, document_frequencies=None):
        self.products = products
        self.keys = [p.match_key() for p in products]
        self.doc_tokens = [p.doc_text().split() for p in products]
        N = len(products) if corpus_size is None else corpus_size
        self.N = N
        df: Counter = Counter()
        for toks in self.doc_tokens:
            df.update(set(toks))
        if document_frequencies is not None:
            df = Counter(document_frequencies)
        self.df = df
        self.idf = {t: math.log((N + 1) / (c + 1)) + 1 for t, c in df.items()}
        self.default_idf = math.log(N + 1) + 1
        # 역색인: token → [doc idx]  (key ∪ doc 토큰)
        self.postings: dict[str, list[int]] = {}
        for i, (k, dt) in enumerate(zip(self.keys, self.doc_tokens)):
            for t in set(k.split()) | set(dt):
                self.postings.setdefault(t, []).append(i)

    def add(self, product: Product) -> int:
        """레코드 1건을 인덱스에 증분 추가(웹 폴백 결과 캐싱용). 재빌드 불필요."""
        i = len(self.products)
        self.products.append(product)
        k = product.match_key()
        dt = product.doc_text().split()
        self.keys.append(k)
        self.doc_tokens.append(dt)
        for t in set(k.split()) | set(dt):
            self.postings.setdefault(t, []).append(i)
            self.df[t] = self.df.get(t, 0) + 1
            self.idf.setdefault(t, self.default_idf)
        self.N += 1
        return i

    # ── 벡터/유사도 ──────────────────────────────────────────────────────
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
        k = self.keys[idx]
        kset = set(k.split())
        jac = len(qset & kset) / len(qset | kset) if (qset | kset) else 0.0
        ratio = SequenceMatcher(None, qkey, k).ratio()
        return 0.6 * jac + 0.4 * ratio

    # ── ③ 후보 생성 + 하이브리드 스코어 ─────────────────────────────────
    def retrieve(self, ex: LabelExtraction) -> list[tuple[int, float, float]]:
        qkey = ex.query_key()
        qset = set(qkey.split())
        qdoc = ex.query_doc().split()
        qtoks = qset | set(qdoc)
        cov: Counter = Counter()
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

    # ── ④ 리랭크: 속성 부스트(하드 필터 X) ──────────────────────────────
    def rerank(self, ex: LabelExtraction,
               cands: list[tuple[int, float, float]]) -> list[tuple[Product, float, dict]]:
        q_age = norm_age(ex.age)
        q_prod = norm_text(ex.producer) if ex.producer else None
        q_vint = norm_age(ex.vintage)
        scored = []
        for i, lex, sem in cands:
            p = self.products[i]
            a = p.attributes or {}
            base = 0.55 * lex + 0.45 * sem
            boost, why = 0.0, {}
            if q_prod:
                pd = norm_text(a.get("producer") or p.brand)
                if pd and (q_prod in pd or pd in q_prod):
                    boost += 0.12; why["producer"] = "+0.12 match"
                elif pd:
                    boost -= 0.15; why["producer"] = "-0.15 mismatch"
            if q_age is not None and norm_age(a.get("age")) is not None:
                if q_age == norm_age(a.get("age")):
                    boost += 0.10; why["age"] = "+0.10 match"
                else:
                    boost -= 0.06; why["age"] = "-0.06 diff"
            if q_vint is not None and norm_age(a.get("vintage")) is not None:
                if q_vint == norm_age(a.get("vintage")):
                    boost += 0.10; why["vintage"] = "+0.10 match"
                else:
                    boost -= 0.05; why["vintage"] = "-0.05 diff"
            if ex.abv and a.get("abv"):
                if abs(float(ex.abv) - float(a["abv"])) <= 0.5:
                    boost += 0.05; why["abv"] = "+0.05 match"
            if ex.cask and a.get("cask") and norm_text(ex.cask) in norm_text(a["cask"]):
                boost += 0.05; why["cask"] = "+0.05 match"
            final = max(0.0, min(1.0, base + boost))
            why["base"] = round(base, 3)
            scored.append((p, final, why))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:50]
