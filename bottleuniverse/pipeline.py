"""조회 서비스 — 라벨 추출 결과를 받아 데이터셋에서 탐색해 레코드를 반환.

LookupService = 인덱스(Matcher) + 판정 로직 + 웹서치 폴백 + write-back.
API와 CLI가 공유하는 단일 진입점. 인덱스는 1회 빌드해 메모리에 상주한다.
"""
from __future__ import annotations
import csv
import json
import os

from .config import (THETA_HIGH, THETA_LOW, CONF_MIN,
                     DATASET_PATH, CACHE_PATH, LOAD_LIMIT, FLAVOR_ON_LOOKUP)
from .dataset import load_products
from .matcher import Matcher
from .models import Product, LabelExtraction
from .normalize import norm_text, norm_age


def _cache_key(p: Product) -> str:
    a = p.attributes or {}
    return norm_text(f"{a.get('producer') or p.brand} {p.name} "
                     f"{a.get('age') or ''} {a.get('vintage') or ''}")


def write_back(p: Product, path: str) -> None:
    """Bronze append — 다음 조회부터 로컬 히트."""
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["id", "source", "name", "brand", "category", "attributes"])
        w.writerow([p.id, p.source, p.name, p.brand, p.category,
                    json.dumps(p.attributes, ensure_ascii=False)])


# ── 반환 직렬화 ──────────────────────────────────────────────────────────
def record(p: Product) -> dict:
    d = p.description or ""
    return {"id": p.id, "name": p.name, "category": p.category,
            "variety": p.variety, "country": p.country, "region": p.region,
            "abv": p.abv, "attributes": p.attributes,
            "description": (d[:200] + "…") if len(d) > 200 else d,
            "source": p.source}


def product_text(p: Product) -> str:
    """향미 벡터 추출용 '리뷰' 텍스트 — 설명(소개) 우선 + 품종/속성/이름 보강."""
    a = p.attributes or {}
    parts = [p.description, p.variety, " ".join(str(v) for v in a.values()), p.name]
    return " ".join(x for x in parts if x).strip()


class LookupService:
    """스캔→탐색 서비스. 생성 시 인덱스를 빌드한다(시간·메모리 소요).

    enricher: 미등록 술 웹 폴백(WebEnricher). None이면 폴백 비활성(→ MISS).
    """

    def __init__(self, dataset_path: str | None = None,
                 category: str = "all", limit: int | None = "__cfg__",
                 cache_path: str | None = None, enricher=None, flavor=None):
        self.dataset_path = dataset_path or DATASET_PATH
        self.cache_path = cache_path or CACHE_PATH
        self.limit = LOAD_LIMIT if limit == "__cfg__" else limit
        self.enricher = enricher
        self.flavor = flavor            # FlavorService | None — 좌표계가 fit돼 있으면 record에 좌표 부착
        self.products = load_products(self.dataset_path, category, self.limit)
        self.matcher = Matcher(self.products)
        self._cache_keys = {_cache_key(p) for p in self.products}

    @property
    def size(self) -> int:
        return len(self.products)

    # ── record + 향미 좌표(있으면) ─────────────────────────────────────
    def _record(self, p: Product) -> dict:
        """기본 record에 향미 우주 좌표를 얹는다(임베더가 fit돼 있고 켜져 있을 때).
        실패해도 조회는 절대 깨지지 않도록 조용히 무시."""
        d = record(p)
        if FLAVOR_ON_LOOKUP and self.flavor is not None:
            try:
                if self.flavor.embedder.is_fitted:
                    pos = self.flavor.position(text=product_text(p), category=p.category)
                    d["coordinates"] = pos["coordinates"]   # {x,y,z}
                    d["flavor"] = pos["flavor"]              # 15축(결측 null) + 커버리지
            except Exception as e:
                print(f"[flavor] 좌표 부착 실패({p.id}): {e}")
        return d

    def _cache_and_index(self, p: Product) -> Product | None:
        """웹 폴백 결과를 dedupe 후 Bronze 캐시 + 인메모리 인덱스에 추가."""
        key = _cache_key(p)
        if key in self._cache_keys:
            return p
        self._cache_keys.add(key)
        write_back(p, self.cache_path)
        self.matcher.add(p)          # 다음 조회부터 로컬 HIT
        return p

    def _rank(self, ex):
        return self.matcher.rerank(ex, self.matcher.retrieve(ex))

    def lookup(self, ex: LabelExtraction) -> dict:
        """판정: HIT / AMBIGUOUS / LOW_CONFIDENCE / ENRICHED / MISS."""
        ranked = self._rank(ex)
        top = ranked[0] if ranked else None
        top_score = top[1] if top else 0.0

        if top and top_score >= THETA_HIGH:
            return {"status": "HIT", "score": round(top_score, 3),
                    "why": top[2], "product": self._record(top[0])}
        if top and top_score >= THETA_LOW:
            return {"status": "AMBIGUOUS", "candidates": [
                {"score": round(s, 3), "product": self._record(p)}
                for p, s, _ in ranked[:3]]}

        # 여기부터 '로컬 미스'. 원인을 confidence로 구분한다.
        # (1) 추출이 부실 → 데이터 문제 아님. 웹 안 가고 재촬영/후보 유도.
        if ex.confidence is not None and ex.confidence < CONF_MIN:
            return {"status": "LOW_CONFIDENCE",
                    "reason": "extraction_confidence_low",
                    "confidence": ex.confidence,
                    "hint": "라벨이 잘 안 읽혔어요. 더 선명하게 다시 촬영해 주세요.",
                    "candidates": [{"score": round(s, 3), "product": self._record(p)}
                                   for p, s, _ in ranked[:3]]}

        # (2) 추출은 양호한데 DB에 없음 → 웹 폴백(있으면).
        if self.enricher is not None:
            prod = self.enricher.enrich(ex)
            if prod is not None:
                stored = self._cache_and_index(prod)
                if stored is not None:
                    return {"status": "ENRICHED", "trust": "web_low",
                            "product": self._record(stored)}

        return {"status": "MISS", "top_local_score": round(top_score, 3),
                "web_result": None}
