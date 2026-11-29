from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..database import get_db
from ..reviews import service as review_service
from ..reviews.config import ReviewSettings, get_review_settings
from ..reviews.repository import active_flavor_profiles
from .engine import RecommendSettings, TasteSpace, recommend

router = APIRouter(prefix="/v1", tags=["recommendations"])


class RecommendedProductOut(BaseModel):
    id: str
    name: str
    brand: str
    category: str


class AxisMatchOut(BaseModel):
    axis: str
    label: str
    base: float = Field(description="기준 상품의 원래 점수(0~10)")
    candidate: float = Field(description="후보 상품의 원래 점수(0~10)")
    base_level: str = Field(description="기준 상품의 같은 주종 안 수준: 높음 / 보통 / 낮음")
    candidate_level: str = Field(description="후보 상품의 같은 주종 안 수준: 높음 / 보통 / 낮음")


class RecommendationOut(BaseModel):
    product: RecommendedProductOut
    similarity: float = Field(description="0~1. 1 - 공통 항목의 평균 백분위 차이(같은 주종 안의 상대 위치 기준)")
    rank_score: float = Field(description="실제 추천 정렬 점수(유사도, 평가 항목 겹침, 리뷰 신뢰도 가산 반영). 유사도 내림차순과 다를 수 있음")
    common_axes: int = Field(description="기준 상품과 함께 평가된 향미 항목 수")
    user_review_count: int
    ai_evaluation_count: int
    insufficient_reviews: bool = Field(description="사용자 리뷰가 기준 미만(리뷰 부족)")
    includes_ai: bool = Field(description="상품 AI 분석 점수가 포함됨")
    cross_category: bool = Field(description="기준 상품과 다른 주종")
    reasons: list[AxisMatchOut] = Field(description="점수가 가장 비슷한 항목. 강도가 높다는 것을 선호로 해석하지 않는다")
    reason_text: str


class RecommendationBaseOut(BaseModel):
    product_id: str
    known_axes: int
    user_review_count: int
    insufficient_reviews: bool
    includes_ai: bool


class RecommendationSettingsOut(BaseModel):
    min_common_axes: int
    min_user_reviews: int
    min_similarity: float


class RecommendationsOut(BaseModel):
    status: Literal["ok", "insufficient_flavor_data"]
    base: RecommendationBaseOut
    items: list[RecommendationOut]
    settings: RecommendationSettingsOut


def engine_settings(settings: ReviewSettings) -> RecommendSettings:
    return RecommendSettings(
        min_common_axes=settings.recommend_min_common_axes,
        min_user_reviews=settings.flavor_min_user_reviews,
        min_similarity=settings.recommend_min_similarity,
        overlap_weight=settings.recommend_overlap_weight,
        max_per_brand=settings.recommend_max_per_brand,
        signature_percentile=settings.recommend_signature_percentile,
        signature_max_gap=settings.recommend_signature_max_gap,
        cross_category_ratio=settings.recommend_cross_category_ratio,
        trust_bonus=settings.recommend_trust_bonus,
        min_category_samples=settings.recommend_min_category_samples,
    )


@router.get("/products/{product_id}/recommendations", response_model=RecommendationsOut)
def get_recommendations(product_id: str, limit: int = Query(default=10, ge=1, le=30),
                        db: Session = Depends(get_db), settings: ReviewSettings = Depends(get_review_settings)):
    """선택한 상품과 향미가 비슷한 상품. 개인화하지 않는다."""
    try:
        review_service.reviewable_product(db, product_id)
    except review_service.ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    config = engine_settings(settings)
    profiles = active_flavor_profiles(db)
    base = next((profile for profile in profiles if profile.product_id == product_id), None)
    known = len(base.averages) if base else 0
    space = TasteSpace(profiles, config.min_category_samples)
    items = recommend(base, profiles, config, limit, space) if base else []
    return RecommendationsOut(
        status="ok" if known >= config.min_common_axes else "insufficient_flavor_data",
        base=RecommendationBaseOut(
            product_id=product_id,
            known_axes=known,
            user_review_count=base.user_review_count if base else 0,
            insufficient_reviews=(base.user_review_count if base else 0) < config.min_user_reviews,
            includes_ai=bool(base and base.ai_evaluation_count),
        ),
        items=[RecommendationOut(
            product=RecommendedProductOut(id=rec.profile.product_id, name=rec.profile.name,
                                          brand=rec.profile.brand, category=rec.profile.category),
            similarity=round(rec.similarity, 3),
            rank_score=round(rec.rank_score, 6),
            common_axes=rec.common_axes,
            user_review_count=rec.profile.user_review_count,
            ai_evaluation_count=rec.profile.ai_evaluation_count,
            insufficient_reviews=not rec.trusted,
            includes_ai=rec.profile.ai_evaluation_count > 0,
            cross_category=rec.cross_category,
            reasons=[AxisMatchOut(**vars(match)) for match in rec.reasons],
            reason_text=rec.reason_text,
        ) for rec in items],
        settings=RecommendationSettingsOut(min_common_axes=config.min_common_axes,
                                           min_user_reviews=config.min_user_reviews,
                                           min_similarity=config.min_similarity),
    )
