"""상품 기반 향미 추천 순위 계산(DB 없음).

목표는 주종과 상관없이 향미가 비슷한 술을 찾는 것이다. 15개 항목 점수를 그대로 비교하면 주종 차이가 섞인다
(위스키는 알코올감이 늘 높고, 탄닌은 와인에, 탄산은 맥주에만 있으며, 같은 바디 6점도 주종마다 의미가 다르다).
그래서 점수를 "같은 주종 안에서의 상대 위치(백분위)"로 바꿔 비교한다.

정책
- 계산은 원래 15개 항목 평균 점수에서 출발한다. 3D 좌표는 화면 표시용이라 쓰지 않는다.
- 상대 위치: 같은 주종에서 그 항목이 평가된 상품들 사이의 백분위(0~1, 동점은 중간 순위).
  그 주종·항목의 평가 상품이 min_category_samples 미만이면 원래 점수 / 10을 쓴다.
- 주종이 다른 두 상품을 비교할 때는 주종 구조를 나타내는 항목(탄닌·탄산·알코올)을 뺀다.
- 공통으로 비교할 항목이 min_common_axes 미만이면 비교하지 않는다.
- 유사도 = 1 - 공통 항목의 평균 백분위 차이. 0~1.
- 대표 특징: 기준 상품에서 백분위가 가장 높은 맛 항목(탄닌·탄산·알코올 제외)이 signature_percentile 이상이면(그 주종에서 두드러지면)
  후보도 그 항목이 있어야 하고 백분위 차이가 signature_max_gap 이하여야 한다.
  공통 항목만 비교하면 피트가 두드러진 위스키에 피트 정보가 없는 셰리 위스키가 "비슷하다"고 나오는 문제를 막는다.
- 순위 점수 = 유사도 × (1 - w + w × 겹침 비율) × (1 + 리뷰 충분 가산점). 겹침 비율은 기준 상품 항목 중 공통 항목의 비중
  (기준에서 두드러진 항목일수록 비중이 큼). 서로 다른 사용자 리뷰가 min_user_reviews 이상이면 trust_bonus만큼 가산한다.
  리뷰 수는 신뢰도 가산과 동점 정렬에만 쓰고, 정렬은 유사도 중심이다.
- 같은 브랜드는 max_per_brand개까지. 기준과 다른 주종은 목록의 cross_category_ratio만큼(최소 1개)까지 넣고,
  같은 주종 후보가 모자라 자리가 남으면 나머지 다른 주종 후보로 채운다.
- 추천 이유: 수준이 비슷한(백분위 차이 reason_max_gap 이하) 항목 중 기준 상품에서 수준이 높은 항목을 먼저
  ("둘 다 스모키해요"), 모자라면 차이가 작은 순으로 채운다. 탄닌·탄산·알코올은 다른 항목이 모자랄 때만 쓴다.
- 향미 강도가 높다는 것을 선호로 해석하지 않는다. 추천 이유는 "수준이 비슷한 항목"만 말한다.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional

from ..flavor.axes import LABELS, SCORE_MAX
from ..reviews.repository import FlavorProfile

REASON_AXES = 3
# 주종이 다르면 비교하지 않는 항목: 취향보다 주종 구조를 나타낸다.
STRUCTURAL_AXES = frozenset({"tannin", "carbonation", "alcohol"})


@dataclass(frozen=True)
class RecommendSettings:
    min_common_axes: int = 3
    min_user_reviews: int = 3
    min_similarity: float = 0.8
    overlap_weight: float = 0.2
    max_per_brand: int = 2
    signature_percentile: float = 0.9
    signature_max_gap: float = 0.25
    cross_category_ratio: float = 0.34
    trust_bonus: float = 0.05
    min_category_samples: int = 30
    reason_max_gap: float = 0.2


class TasteSpace:
    """주종·항목별 점수 분포. 점수를 같은 주종 안의 백분위로 바꾼다."""

    def __init__(self, profiles: Iterable[FlavorProfile], min_samples: int = 30):
        values: dict[tuple[str, str], list[float]] = defaultdict(list)
        for profile in profiles:
            for axis, value in profile.averages.items():
                values[(profile.category, axis)].append(value)
        self._sorted = {key: sorted(vals) for key, vals in values.items()}
        self.min_samples = min_samples

    def percentile(self, category: str, axis: str, value: float) -> float:
        ordered = self._sorted.get((category, axis), [])
        if len(ordered) < self.min_samples:
            return value / SCORE_MAX
        below = bisect_left(ordered, value)
        equal = bisect_right(ordered, value) - below
        return (below + equal / 2) / len(ordered)

    def positions(self, profile: FlavorProfile) -> dict[str, float]:
        return {axis: self.percentile(profile.category, axis, value) for axis, value in profile.averages.items()}


def level(position: float) -> str:
    """같은 주종 안에서의 수준. 강도이지 선호가 아니다."""
    return "높음" if position >= 2 / 3 else "낮음" if position < 1 / 3 else "보통"


@dataclass
class AxisMatch:
    axis: str
    label: str
    base: float
    candidate: float
    base_level: str
    candidate_level: str


@dataclass
class Recommendation:
    profile: FlavorProfile
    similarity: float
    rank_score: float
    common_axes: int
    trusted: bool                    # 사용자 리뷰가 기준 이상
    cross_category: bool
    reasons: list[AxisMatch] = field(default_factory=list)

    @property
    def reason_text(self) -> str:
        if not self.reasons:
            return ""
        names = ", ".join(match.label for match in self.reasons)
        return f"{names} 수준이 비슷해요"


def signature_axis(base: FlavorProfile, positions: dict[str, float], settings: RecommendSettings) -> Optional[str]:
    """기준 상품에서 같은 주종 대비 가장 두드러진 맛 항목(동점이면 항목 이름순). 기준 미만이면 None.
    탄닌·탄산·알코올은 주종 구조를 나타내고, 다른 주종에서는 리뷰에 우연히 언급된 값이라 제외한다."""
    usable = [axis for axis in positions if axis not in STRUCTURAL_AXES]
    if not usable:
        return None
    axis = min(usable, key=lambda name: (-positions[name], name))
    return axis if positions[axis] >= settings.signature_percentile else None


def compare(base: FlavorProfile, candidate: FlavorProfile, settings: RecommendSettings, space: TasteSpace,
            base_positions: Optional[dict[str, float]] = None) -> Optional[Recommendation]:
    cross = candidate.category != base.category
    exclude = STRUCTURAL_AXES if cross else frozenset()
    common = [axis for axis in base.averages if axis in candidate.averages and axis not in exclude]
    if len(common) < settings.min_common_axes:
        return None
    pb = base_positions if base_positions is not None else space.positions(base)
    pc = {axis: space.percentile(candidate.category, axis, candidate.averages[axis]) for axis in common}
    signature = signature_axis(base, pb, settings)
    if signature is not None and (signature not in pc or abs(pb[signature] - pc[signature]) > settings.signature_max_gap):
        return None
    gaps = {axis: abs(pb[axis] - pc[axis]) for axis in common}
    similarity = 1 - sum(gaps.values()) / len(common)
    weight = {axis: 1 + pb[axis] for axis in pb if axis not in exclude}
    overlap = sum(weight[axis] for axis in common) / sum(weight.values())
    trusted = candidate.user_review_count >= settings.min_user_reviews
    rank_score = similarity * (1 - settings.overlap_weight + settings.overlap_weight * overlap)
    rank_score *= 1 + (settings.trust_bonus if trusted else 0)
    # 이유: 수준이 비슷한 항목 중 기준 상품에서 수준이 높은 항목을 먼저, 모자라면 차이가 작은 순.
    # 탄닌·탄산·알코올은 주종 구조에 가까워 다른 항목이 모자랄 때만 이유로 쓴다.
    close = sorted((axis for axis in common if gaps[axis] <= settings.reason_max_gap),
                   key=lambda axis: (axis in STRUCTURAL_AXES, -pb[axis], round(gaps[axis], 6), axis))
    rest = sorted((axis for axis in common if axis not in close),
                  key=lambda axis: (axis in STRUCTURAL_AXES, round(gaps[axis], 6), axis))
    ordered = close + rest
    reasons = [AxisMatch(axis, LABELS[axis], round(base.averages[axis], 1), round(candidate.averages[axis], 1),
                         level(pb[axis]), level(pc[axis])) for axis in ordered[:REASON_AXES]]
    return Recommendation(profile=candidate, similarity=similarity, rank_score=rank_score, common_axes=len(common),
                          trusted=trusted, cross_category=cross, reasons=reasons)


def _sort_key(rec: Recommendation):
    return (-rec.rank_score, -rec.profile.user_review_count, rec.profile.product_id)


def recommend(base: FlavorProfile, candidates: list[FlavorProfile], settings: RecommendSettings,
              limit: int = 10, space: Optional[TasteSpace] = None) -> list[Recommendation]:
    if len(base.averages) < settings.min_common_axes:
        return []
    space = space or TasteSpace(candidates, settings.min_category_samples)
    base_positions = space.positions(base)
    scored = []
    for candidate in candidates:
        if candidate.product_id == base.product_id:
            continue
        rec = compare(base, candidate, settings, space, base_positions)
        if rec is not None and rec.similarity >= settings.min_similarity:
            scored.append(rec)
    ordered = sorted(scored, key=_sort_key)
    max_cross = max(1, int(limit * settings.cross_category_ratio))

    picked: list[Recommendation] = []
    brands: dict[str, int] = {}

    def take(rec: Recommendation) -> bool:
        brand = rec.profile.brand.strip().casefold()
        if brand and brands.get(brand, 0) >= settings.max_per_brand:
            return False
        brands[brand] = brands.get(brand, 0) + 1
        picked.append(rec)
        return True

    cross_taken = 0
    for rec in ordered:  # 1차: 다른 주종 비율 제한
        if len(picked) >= limit:
            break
        if rec.cross_category and cross_taken >= max_cross:
            continue
        if take(rec) and rec.cross_category:
            cross_taken += 1
    for rec in ordered:  # 2차: 같은 주종이 모자라 남은 자리를 다른 주종으로 채움
        if len(picked) >= limit:
            break
        if rec.cross_category and rec not in picked:
            take(rec)
    picked.sort(key=_sort_key)
    return picked
