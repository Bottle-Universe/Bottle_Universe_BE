"""FlavorVector — 15차원 향미 벡터(결측 마스크 포함)와 임베딩용 배열화.

핵심: '언급 안 됨(None)'과 '0점(특성 없음)'을 구분한다.
- scores[ax] = 0~10 정수  → 리뷰에서 실제로 읽힌 값
- scores[ax] = None        → 리뷰에 언급/유추 불가 (결측)
배열로 만들 때(to_list) 결측은 0이 아니라 '주종 baseline'으로 채워
서로 다른 술이 결측 때문에 원점으로 몰려 비슷해 보이는 왜곡을 막는다.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional

from . import axes as AX


@dataclass
class FlavorVector:
    """한 술의 향미 벡터. category는 결측 채움(baseline)에 사용."""
    scores: dict[str, Optional[int]] = field(default_factory=dict)
    category: Optional[str] = None      # 한/영 주종 표기 (baseline 선택용)
    source: str = "unknown"             # llm | stub | dataset ...

    # ── 생성 헬퍼 ──────────────────────────────────────────────────────
    @classmethod
    def from_dict(cls, d: dict, category: str | None = None, source: str = "llm") -> "FlavorVector":
        """{axis: int|null} → FlavorVector. 정의된 축만 취하고 0~10로 클램프."""
        scores: dict[str, Optional[int]] = {}
        for ax in AX.AXES:
            v = (d or {}).get(ax, None)
            if v is None:
                scores[ax] = None
            else:
                try:
                    iv = int(round(float(v)))
                    scores[ax] = max(AX.SCORE_MIN, min(AX.SCORE_MAX, iv))
                except (TypeError, ValueError):
                    scores[ax] = None
        return cls(scores=scores, category=category, source=source)

    # ── 조회 ───────────────────────────────────────────────────────────
    @property
    def known_axes(self) -> list[str]:
        """리뷰에서 실제로 읽힌(결측 아닌) 축 목록."""
        return [ax for ax in AX.AXES if self.scores.get(ax) is not None]

    @property
    def coverage(self) -> float:
        """언급 커버리지 0~1 — 결측 채움이 얼마나 개입했는지 가늠용."""
        return len(self.known_axes) / len(AX.AXES) if AX.AXES else 0.0

    # ── 배열화(임베딩 입력) ────────────────────────────────────────────
    def to_list(self, fill: str = "baseline") -> list[float]:
        """AXES 순서의 15차원 리스트. 결측 처리 방식(fill):
            'baseline' : 주종 baseline으로 채움 (권장 · 왜곡 최소)
            'neutral'  : 중앙값 5로 채움
            'zero'     : 0으로 채움 (원 프롬프트 방식 · 왜곡 있음)
        """
        if fill == "baseline":
            filler = AX.baseline_for(self.category)
        elif fill == "neutral":
            filler = {ax: (AX.SCORE_MAX - AX.SCORE_MIN) // 2 for ax in AX.AXES}
        elif fill == "zero":
            filler = {ax: 0 for ax in AX.AXES}
        else:
            raise ValueError(f"unknown fill: {fill}")
        out: list[float] = []
        for ax in AX.AXES:
            v = self.scores.get(ax)
            out.append(float(v if v is not None else filler[ax]))
        return out

    def to_public(self) -> dict:
        """API 응답용 — 결측은 null 유지(프론트가 '미언급'을 알 수 있게)."""
        return {
            "scores": {ax: self.scores.get(ax) for ax in AX.AXES},
            "labels": AX.LABELS,
            "known": self.known_axes,
            "coverage": round(self.coverage, 3),
            "category": AX.canon_category(self.category),
            "source": self.source,
        }
