"""데이터 모델 — 데이터셋 레코드(Product)와 라벨 추출 결과(LabelExtraction).

두 dataclass의 match_key/doc_text(문서 쪽)와 query_key/query_doc(쿼리 쪽)이
'같은 방식으로 토큰화한다'는 매칭 설계의 핵심을 구현한다.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

from .normalize import tokens, norm_age


@dataclass
class Product:
    """통합 데이터셋 한 레코드. 공통 필드 + 주종별 attributes JSON."""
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
        """lexical 매칭용 키 문자열."""
        a = self.attributes or {}
        parts = [a.get("producer", ""), self.brand, self.name,
                 str(a.get("age", "") or ""), str(a.get("vintage", "") or "")]
        return " ".join(tokens(" ".join(str(p) for p in parts)))

    def doc_text(self) -> str:
        """semantic 매칭용 토큰 문자열."""
        a = self.attributes or {}
        return " ".join(tokens(" ".join(str(x) for x in [
            self.name, self.brand, a.get("producer", ""), a.get("cask", ""),
            a.get("varietal", ""), a.get("style", ""), a.get("grade", ""),
            self.variety, self.region, self.description,
        ])))


@dataclass
class LabelExtraction:
    """① Vision-LLM 추출 결과. 필드별 null 허용.

    producer = 증류소/와이너리/브루어리/양조장 (전 주종 공통).
    """
    producer: str | None = None
    brand: str | None = None
    expression: str | None = None
    age: Any = None
    abv: float | None = None
    cask: str | None = None
    vintage: Any = None
    category: str | None = None  # 알면 후보 필터에 활용 가능(옵션)
    country: str | None = None   # 원산지 국가(영문). 매칭엔 안 쓰고 프론트 iso/표시용으로 통과.
    confidence: float | None = None  # 추출 신뢰도(0~1). 판정 게이팅에 활용

    def query_key(self) -> str:
        parts = [self.producer or "", self.brand or "", self.expression or "",
                 str(norm_age(self.age) or ""), str(norm_age(self.vintage) or "")]
        return " ".join(tokens(" ".join(parts)))

    def query_doc(self) -> str:
        parts = [self.producer, self.brand, self.expression, self.cask]
        return " ".join(tokens(" ".join(p for p in parts if p)))

    @classmethod
    def from_dict(cls, d: dict) -> "LabelExtraction":
        """API 입력(dict) → LabelExtraction. distillery 별칭도 수용."""
        d = dict(d or {})
        if "distillery" in d and not d.get("producer"):
            d["producer"] = d.pop("distillery")
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in allowed})
