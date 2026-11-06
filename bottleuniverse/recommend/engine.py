"""상품 기반 향미 추천 순위 계산(DB 없음).

정책
- 계산은 원래 15개 항목 평균 점수로 한다. 3D 좌표는 화면 표시용이라 쓰지 않는다.
- 기준 상품과 후보가 공통으로 가진 유효 항목이 min_common_axes 미만이면 비교하지 않는다.
- 유사도 = 1 - (공통 항목 평균 절대 차이 / 10). 0~1, 1이면 공통 항목 점수가 모두 같다.
- 순위 점수 = 유사도 × (1 - w + w × 겹침 비율). 겹침 비율은 기준 상품 유효 항목 중 후보와 공통인 비율이며,
  기준 상품에서 강한 항목일수록 비중이 크다(항목 비중 = 1 + 기준 점수).
- 기준 상품의 가장 강한 항목이 signature_score 이상이면 후보도 그 항목이 평가돼 있어야 하고,
  두 점수 차이가 signature_max_diff 이하여야 한다.
  공통 항목만 비교하면 피트 10점 위스키에 피트 정보가 없는 셰리 위스키가 "비슷하다"고 나오는 문제를 막는다.
- 서로 다른 사용자 리뷰가 min_user_reviews 이상인 후보를 먼저, 부족하면 나머지(AI 분석·일부 리뷰)로 채운다.
- 같은 브랜드는 max_per_brand개까지. 기준과 다른 주종은 목록의 cross_category_ratio만큼(최소 1개)까지 넣고,
  같은 주종 후보가 모자라 자리가 남으면 나머지 다른 주종 후보로 채운다. 조건을 넘는 다른 주종 후보가 있으면 하나 이상 넣는다.
- 향미 강도가 높다는 것을 선호로 해석하지 않는다. 추천 이유는 "점수가 비슷한 항목"만 말한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..flavor.axes import LABELS, SCORE_MAX
from ..reviews.repository import FlavorProfile

REASON_AXES = 3


@dataclass(frozen=True)
class RecommendSettings:
    min_common_axes: int = 3
    min_user_reviews: int = 3
    min_similarity: float = 0.7
    overlap_weight: float = 0.2
    max_per_brand: int = 2
    signature_score: float = 7.0
    signature_max_diff: float = 3.0
    cross_category_ratio: float = 0.34


@dataclass
class AxisMatch:
    axis: str
    label: str
    base: float
    candidate: float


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
        return f"{names} 점수가 비슷해요"


def signature_axis(base: FlavorProfile, settings: RecommendSettings) -> Optional[str]:
    """기준 상품에서 가장 강한 항목(동점이면 항목 이름순). signature_score 미만이면 None."""
    if not base.averages:
        return None
    axis = min(base.averages, key=lambda name: (-base.averages[name], name))
    return axis if base.averages[axis] >= settings.signature_score else None


def compare(base: FlavorProfile, candidate: FlavorProfile, settings: RecommendSettings) -> Optional[Recommendation]:
    common = [axis for axis in base.averages if axis in candidate.averages]
    if len(common) < settings.min_common_axes:
        return None
    signature = signature_axis(base, settings)
    if signature is not None and (signature not in candidate.averages or
                                  abs(base.averages[signature] - candidate.averages[signature]) > settings.signature_max_diff):
        return None
    diffs = {axis: abs(base.averages[axis] - candidate.averages[axis]) for axis in common}
    similarity = 1 - (sum(diffs.values()) / len(common)) / SCORE_MAX
    weight = {axis: 1 + value for axis, value in base.averages.items()}
    overlap = sum(weight[axis] for axis in common) / sum(weight.values())
    rank_score = similarity * (1 - settings.overlap_weight + settings.overlap_weight * overlap)
    # 이유: 차이가 작은 항목 중, 같은 차이면 기준 상품에서 더 두드러진(점수가 높은) 항목을 먼저 보여 준다.
    ordered = sorted(common, key=lambda axis: (diffs[axis], -base.averages[axis], axis))
    reasons = [AxisMatch(axis, LABELS[axis], round(base.averages[axis], 1), round(candidate.averages[axis], 1))
               for axis in ordered[:REASON_AXES]]
    return Recommendation(
        profile=candidate,
        similarity=similarity,
        rank_score=rank_score,
        common_axes=len(common),
        trusted=candidate.user_review_count >= settings.min_user_reviews,
        cross_category=candidate.category != base.category,
        reasons=reasons,
    )


def _sort_key(rec: Recommendation):
    return (-rec.rank_score, -rec.profile.user_review_count, rec.profile.product_id)


def recommend(base: FlavorProfile, candidates: list[FlavorProfile], settings: RecommendSettings,
              limit: int = 10) -> list[Recommendation]:
    if len(base.averages) < settings.min_common_axes:
        return []
    scored = []
    for candidate in candidates:
        if candidate.product_id == base.product_id:
            continue
        rec = compare(base, candidate, settings)
        if rec is not None and rec.similarity >= settings.min_similarity:
            scored.append(rec)
    trusted = sorted((rec for rec in scored if rec.trusted), key=_sort_key)
    others = sorted((rec for rec in scored if not rec.trusted), key=_sort_key)
    ordered = trusted + others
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
    picked.sort(key=lambda rec: (not rec.trusted, *_sort_key(rec)))
    return picked
