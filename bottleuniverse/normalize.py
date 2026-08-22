"""② 정규화 — 문서와 쿼리를 같은 토큰 공간에 놓는다.

전 스크립트(한글·한자·가나·라틴) 유지 → 사케 CJK 대응.
TOKEN_ALIAS로 한글↔영문·표기변형·OCR 오탈자를 정규화한다.
"""
from __future__ import annotations
import re
from typing import Any

# 토큰 레벨 별칭. 값에 공백 있으면 다시 토큰화된다.
TOKEN_ALIAS = {
    "맥캘란": "macallan", "글렌피딕": "glenfiddich", "라프로익": "laphroaig",
    "발베니": "balvenie", "글렌리벳": "glenlivet", "글렌리벴": "glenlivet",
    "라가불린": "lagavulin", "아드벡": "ardbeg", "하이랜드파크": "highland park",
    "셰리": "sherry", "버번": "bourbon", "피트": "peat",
    "glenfidich": "glenfiddich",  # 흔한 OCR 오탈자
}

# 매칭에 도움 안 되는 장식 토큰
NOISE_TOKENS = {
    "single", "malt", "scotch", "whisky", "whiskey", "the", "of", "aged",
    "years", "year", "old", "yo", "distillery", "reserve", "limited",
    "edition", "cask", "strength", "bottled", "highland", "speyside",
}


def norm_text(s: str | None) -> str:
    if not s:
        return ""
    s = s.lower().strip()
    # 구두점만 제거, 전 스크립트 유지
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return " ".join(TOKEN_ALIAS.get(t, t) for t in s.split())


def norm_age(v: Any) -> int | None:
    """'12yr' / '12 years' / '12년' / 12 → 12"""
    if v is None or v == "":
        return None
    m = re.search(r"\d+", str(v))
    return int(m.group()) if m else None


def tokens(s: str) -> list[str]:
    return [t for t in norm_text(s).split() if t and t not in NOISE_TOKENS]
