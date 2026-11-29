from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..auth.models import User
from ..auth.router import current_user
from ..database import get_db
from ..flavor.axes import AXES, LABELS
from . import service
from .config import ReviewSettings, get_review_settings
from .repository import FlavorAggregate, ReviewRow
from .schemas import (FlavorAxisStatOut, ProductFlavorOut, ReviewAnalysisOut, ReviewAuthorOut, ReviewIn,
                      ReviewOut, ReviewPageOut, ReviewProductOut)

router = APIRouter(prefix="/v1", tags=["reviews"])

Limit = Query(default=20, ge=1, le=50)


def _raise(exc: service.ReviewError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})


def _scores(row: ReviewRow) -> dict:
    observation = row.observation
    if observation is None:
        return {axis: None for axis in AXES}
    return observation.scores()


def review_out(row: ReviewRow) -> ReviewOut:
    review = row.review
    product = None
    if row.product is not None:
        product = ReviewProductOut(id=row.product.id, name=row.product.name,
                                   category=row.product.category, is_active=row.product.is_active)
    return ReviewOut(
        id=review.id,
        product_id=review.product_id,
        type=review.review_type,
        body=review.body,
        scores=_scores(row),
        analysis=ReviewAnalysisOut(status=review.analysis_status, attempts=review.analysis_attempts,
                                   error_code=review.analysis_error_code, analyzed_at=review.analyzed_at),
        author=ReviewAuthorOut(nickname=row.nickname),
        product=product,
        created_at=review.created_at,
        updated_at=review.updated_at,
    )


def flavor_out(product_id: str, aggregate: FlavorAggregate, settings: ReviewSettings) -> ProductFlavorOut:
    axes = []
    for axis in AXES:
        average = aggregate.average(axis)
        axes.append(FlavorAxisStatOut(axis=axis, label=LABELS[axis], count=aggregate.counts[axis],
                                      average=None if average is None else round(average, 2)))
    return ProductFlavorOut(
        product_id=product_id,
        axes=axes,
        review_count=aggregate.review_count,
        user_review_count=aggregate.user_review_count,
        app_scored_review_count=aggregate.app_scored_review_count,
        external_scored_review_count=aggregate.external_scored_review_count,
        ai_evaluation_count=aggregate.ai_evaluation_count,
        min_user_reviews=settings.flavor_min_user_reviews,
        insufficient_reviews=aggregate.user_review_count < settings.flavor_min_user_reviews,
        includes_ai=aggregate.ai_evaluation_count > 0,
    )


@router.get("/products/{product_id}/reviews", response_model=ReviewPageOut)
def list_product_reviews(product_id: str, limit: int = Limit, cursor: Optional[str] = Query(default=None, max_length=200),
                         db: Session = Depends(get_db)):
    try:
        rows, next_cursor = service.list_product_reviews(db, product_id, limit, cursor)
    except service.ReviewError as exc:
        _raise(exc)
    return ReviewPageOut(items=[review_out(row) for row in rows], next_cursor=next_cursor)


@router.post("/products/{product_id}/reviews", response_model=ReviewOut, status_code=201)
def create_review(product_id: str, body: ReviewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return review_out(service.create_review(db, user, product_id, body))
    except service.ReviewError as exc:
        _raise(exc)


@router.get("/products/{product_id}/reviews/me", response_model=ReviewOut)
def get_my_review(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return review_out(service.get_my_review(db, user, product_id))
    except service.ReviewError as exc:
        _raise(exc)


@router.put("/products/{product_id}/reviews/me", response_model=ReviewOut)
def replace_my_review(product_id: str, body: ReviewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return review_out(service.replace_review(db, user, product_id, body))
    except service.ReviewError as exc:
        _raise(exc)


@router.delete("/products/{product_id}/reviews/me", status_code=204, response_class=Response)
def delete_my_review(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        service.delete_review(db, user, product_id)
    except service.ReviewError as exc:
        _raise(exc)
    return Response(status_code=204)


@router.post("/products/{product_id}/reviews/me/analysis/retry", response_model=ReviewOut, status_code=202)
def retry_my_review_analysis(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """분석이 실패한(analysis.status=failed) 긴 리뷰를 다시 분석 대기열에 넣는다."""
    try:
        return review_out(service.retry_review_analysis(db, user, product_id))
    except service.ReviewError as exc:
        _raise(exc)


@router.get("/users/me/reviews", response_model=ReviewPageOut)
def list_my_reviews(limit: int = Limit, cursor: Optional[str] = Query(default=None, max_length=200),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        rows, next_cursor = service.list_my_reviews(db, user, limit, cursor)
    except service.ReviewError as exc:
        _raise(exc)
    return ReviewPageOut(items=[review_out(row) for row in rows], next_cursor=next_cursor)


@router.get("/products/{product_id}/flavor", response_model=ProductFlavorOut)
def get_product_flavor(product_id: str, db: Session = Depends(get_db),
                       settings: ReviewSettings = Depends(get_review_settings)):
    try:
        aggregate = service.product_flavor(db, product_id)
    except service.ReviewError as exc:
        _raise(exc)
    return flavor_out(product_id, aggregate, settings)
