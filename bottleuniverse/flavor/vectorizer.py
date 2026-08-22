"""① 리뷰 텍스트 → 15차원 향미 벡터 (pluggable 인터페이스).

- LLMVectorizer  : Claude tool(structured output)로 각 축 integer|null 추출. temperature=0.
- StubVectorizer : 키워드 기반 오프라인 채점(테스트/무키). 언급 없으면 null.

개선 반영:
- 미언급 축은 0이 아니라 **null** 로 (결측/특성없음 구분 → 임베딩 왜곡 방지)
- tool 스키마로 JSON 강제(설명문 섞임 방지) + temperature=0(채점 일관성)
- 프롬프트에 축별 0↔10 앵커 삽입(편차 감소)
"""
from __future__ import annotations
import os
from typing import Protocol

from . import axes as AX
from .types import FlavorVector


class FlavorVectorizer(Protocol):
    def vectorize(self, text: str, category: str | None = None) -> FlavorVector:
        ...


# ── 프롬프트 / 툴 스키마 (AXES에서 자동 생성) ────────────────────────────
def _build_system_prompt() -> str:
    lines = [
        "당신은 세계 최고의 주류 테이스팅 마스터입니다.",
        "사용자가 입력한 주류 리뷰 텍스트를 읽고, 아래 15개 향미 축을 0~10 정수로 평가해 emit_flavor 도구로 반환하세요.",
        "",
        "규칙:",
        f"- 각 축은 {AX.SCORE_MIN}(전혀 없음)~{AX.SCORE_MAX}(매우 강함) 정수.",
        "- 텍스트에 언급되지 않았거나 유추할 수 없는 축은 반드시 null (0이 아님).",
        "- 추측으로 0을 채우지 말 것. 애매하면 null.",
        "",
        "[축 · 0점 ↔ 10점 기준]",
    ]
    for ax in AX.AXES:
        lo, hi = AX.ANCHORS[ax]
        lines.append(f"- {ax} ({AX.LABELS[ax]}): 0={lo} … 10={hi}")
    return "\n".join(lines)


SYSTEM_PROMPT = _build_system_prompt()


def _build_tool() -> dict:
    props = {
        ax: {"type": ["integer", "null"], "minimum": AX.SCORE_MIN, "maximum": AX.SCORE_MAX,
             "description": f"{AX.LABELS[ax]} — 언급 없으면 null"}
        for ax in AX.AXES
    }
    return {
        "name": "emit_flavor",
        "description": "리뷰에서 읽은 15개 향미 축 점수(0~10). 언급 안 된 축은 반드시 null.",
        "input_schema": {"type": "object", "properties": props, "required": list(AX.AXES)},
    }


EMIT_TOOL = _build_tool()


# ── 오프라인 Stub (키워드 채점) ──────────────────────────────────────────
# 축 → (키워드, 그 키워드가 있으면 부여할 점수). 없으면 해당 축 null 유지.
_KEYWORDS: dict[str, list[tuple[str, int]]] = {
    "sweetness": [("sweet", 7), ("honey", 7), ("달", 7), ("꿀", 7), ("dry", 1), ("드라이", 1)],
    "acidity": [("acid", 7), ("crisp", 6), ("tart", 7), ("citrus", 6), ("산미", 7), ("상큼", 6), ("새콤", 7)],
    "umami": [("umami", 8), ("savory", 6), ("감칠맛", 8), ("구수", 6)],
    "tannin": [("tannin", 8), ("astringent", 7), ("탄닌", 8), ("떫", 7)],
    "body": [("full body", 8), ("full-bodied", 8), ("heavy", 7), ("rich", 6), ("풀바디", 8), ("묵직", 7), ("가벼", 2), ("light body", 2)],
    "carbonation": [("carbonation", 8), ("fizzy", 8), ("sparkling", 8), ("bubbl", 7), ("탄산", 8), ("기포", 7), ("스파클링", 8)],
    "alcohol_burn": [("boozy", 8), ("cask strength", 8), ("hot", 6), ("alcohol burn", 8), ("알코올", 6), ("화끈", 7), ("도수", 6)],
    "finish": [("long finish", 8), ("lingering", 7), ("finish", 6), ("피니시", 6), ("여운", 7)],
    "fruity": [("fruit", 7), ("berry", 7), ("apple", 6), ("citrus", 6), ("과일", 7), ("베리", 7), ("사과", 6)],
    "floral_herbal": [("floral", 7), ("herbal", 7), ("flower", 6), ("꽃", 7), ("허브", 7)],
    "nutty_roast": [("nutty", 7), ("roast", 7), ("coffee", 7), ("almond", 6), ("견과", 7), ("로스팅", 7), ("커피", 7)],
    "woody_vanilla": [("oak", 8), ("vanilla", 8), ("woody", 7), ("caramel", 6), ("오크", 8), ("바닐라", 8), ("캐러멜", 6)],
    "spicy": [("spicy", 7), ("pepper", 7), ("cinnamon", 6), ("ginger", 6), ("스파이", 7), ("후추", 7), ("계피", 6)],
    "yeasty_earthy": [("yeast", 7), ("earthy", 7), ("bready", 6), ("효모", 7), ("흙", 7), ("이스트", 7)],
    "peaty_smoky": [("peat", 9), ("smoky", 8), ("smoke", 8), ("iodine", 7), ("피트", 9), ("스모키", 8), ("훈연", 8), ("요오드", 7)],
}


class StubVectorizer:
    """키워드 기반 오프라인 채점. 매칭된 축만 점수, 나머지는 null."""
    name = "stub"

    def vectorize(self, text: str, category: str | None = None) -> FlavorVector:
        t = (text or "").lower()
        scores: dict[str, int | None] = {}
        for ax in AX.AXES:
            hit = None
            for kw, val in _KEYWORDS.get(ax, []):
                if kw in t:
                    hit = val if hit is None else max(hit, val)
            scores[ax] = hit  # None이면 결측 유지
        return FlavorVector(scores=scores, category=category, source="stub")


# ── Claude tool 벡터라이저 ───────────────────────────────────────────────
class LLMVectorizer:
    """Claude API로 리뷰 → 15축 structured output. ANTHROPIC_API_KEY 사용."""
    name = "llm"

    def __init__(self, client=None, model: str | None = None, api_key: str | None = None, max_tokens: int = 512):
        self.model = model or os.getenv("BOTTLE_FLAVOR_MODEL", "claude-haiku-4-5-20251001")
        self.max_tokens = max_tokens
        if client is not None:
            self.client = client
        else:
            from anthropic import Anthropic  # 지연 import: 코어 무의존 유지
            self.client = Anthropic(api_key=api_key)  # 없으면 ANTHROPIC_API_KEY

    def vectorize(self, text: str, category: str | None = None) -> FlavorVector:
        if not (text or "").strip():
            return FlavorVector(scores={ax: None for ax in AX.AXES}, category=category, source="llm")
        try:
            msg = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0,  # 채점 일관성
                system=SYSTEM_PROMPT,
                tools=[EMIT_TOOL],
                tool_choice={"type": "tool", "name": "emit_flavor"},
                messages=[{"role": "user", "content": text}],
            )
            data = next((b.input for b in msg.content if getattr(b, "type", None) == "tool_use"), None)
            if not data:
                raise ValueError("tool_use 블록 없음")
            return FlavorVector.from_dict(data, category=category, source="llm")
        except Exception as e:  # 실패 → 전부 결측(파이프라인은 baseline로 진행)
            print(f"[LLMVectorizer] 향미 추출 실패: {e}")
            return FlavorVector(scores={ax: None for ax in AX.AXES}, category=category, source="llm_fail")


def default_vectorizer() -> FlavorVectorizer:
    """ANTHROPIC_API_KEY 있으면 Claude, 없으면 Stub."""
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            return LLMVectorizer()
        except Exception as e:
            print(f"[flavor] Claude 초기화 실패, Stub 사용: {e}")
    return StubVectorizer()
