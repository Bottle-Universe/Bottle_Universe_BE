"""카테고리별 파싱 어댑터.

통합 데이터셋엔 age/cask/vintage/producer 컬럼이 없어 이름·설명에서 파싱한다.
주종마다 이름 구조와 의미 있는 속성이 달라 어댑터를 분리한다.
"""
from __future__ import annotations
import re
from typing import Any

_AGE_RE = re.compile(r"(\d{1,2})\s*(?:year old|years old|year|yr|yo|y\.o\.|년)", re.I)
_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")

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


def _attrs_whisky(name, desc, variety, region) -> dict:
    a: dict[str, Any] = {"producer": _producer_head(name)}
    m = _AGE_RE.search(name or "") or _AGE_RE.search(desc or "")
    if m:
        a["age"] = int(m.group(1))
    v = _YEAR_RE.search(name or "")
    if v:
        a["vintage"] = int(v.group(1))
    hay = f"{name} {desc or ''}".lower()
    for c in CASK_WORDS:                   # cask는 위스키에서만
        if c in hay:
            a["cask"] = c
            break
    return a


def _attrs_wine(name, desc, variety, region) -> dict:
    a: dict[str, Any] = {"producer": _producer_head(name, cut_at_year=True)}
    v = _YEAR_RE.search(name or "")
    if v:
        a["vintage"] = int(v.group(1))
    if variety:                            # 품종은 주종 컬럼에서
        a["varietal"] = variety
    par = re.search(r"\(([^)]+)\)", name or "")   # 이름의 (지역) 우선
    a["region"] = (par.group(1).strip() if par else region) or ""
    return a                               # cask 없음 → 'wine' 오탐 제거


def _attrs_beer(name, desc, variety, region) -> dict:
    a: dict[str, Any] = {"producer": _producer_head(name)}
    if variety:
        a["style"] = variety               # 스타일 = 주종
    return a


def _attrs_sake(name, desc, variety, region) -> dict:
    a: dict[str, Any] = {"producer": (name or "").strip()}  # 브랜드=이름(CJK)
    hay = f"{name} {desc or ''}"
    for g in SAKE_GRADES:                  # 특정명칭
        if g in hay:
            a["grade"] = g
            break
    return a


_ADAPTERS = {"위스키": _attrs_whisky, "와인": _attrs_wine,
             "맥주": _attrs_beer, "사케": _attrs_sake}


def derive_attrs(category: str, name: str, desc: str,
                 variety: str = "", region: str = "") -> dict:
    """카테고리로 디스패치해 attributes 생성."""
    fn = _ADAPTERS.get(category, _attrs_whisky)
    return fn(name, desc, variety, region)
