"""리뷰 작성 규칙과 향미 평가 반영.

- 사용자·상품당 리뷰 1개(DB UNIQUE). 짧은/긴 리뷰는 같은 행의 작성 방식이며 동시에 두 방식으로 반영되지 않는다.
- 짧은 리뷰의 슬라이더 점수는 review_id에 묶인 short_review 평가 1행으로 저장한다.
- 긴 리뷰는 본문만 저장하고 분석 대기(pending)로 둔다. 분석 결과는 같은 review_id의 long_review_llm
  평가 1행으로 저장하므로 '리뷰 점수'와 'AI 점수'로 두 번 반영되지 않는다.
- 수정은 평가 행을 교체하고, 삭제는 리뷰와 평가 행을 함께 제거한다(FK CASCADE).
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.models import User
from ..flavor.axes import AXES, SCORE_MAX, SCORE_MIN
from ..products.models import CatalogProduct
from . import repository
from .config import ReviewSettings
from .models import SOURCE_LONG_REVIEW, SOURCE_PRODUCT_AI, SOURCE_SHORT_REVIEW, FlavorObservation, ProductReview
from .schemas import LongReviewIn, ShortReviewIn

ReviewPayload = Union[ShortReviewIn, LongReviewIn]


class ReviewError(RuntimeError):
    def __init__(self, code: str, status_code: int):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def reviewable_product(db: Session, product_id: str) -> CatalogProduct:
    """리뷰를 쓰거나 공개 조회할 수 있는 '정상 등록 상품'.

    현재 기준은 products.is_active다. 상품 등록·승인 상태가 추가되면 이 함수만 바꾼다.
    """
    product = db.get(CatalogProduct, product_id)
    if product is None or not product.is_active:
        raise ReviewError("product_not_found", 404)
    return product


def _locked_review(db: Session, user: User, product_id: str) -> Optional[ProductReview]:
    return db.scalar(
        select(ProductReview)
        .where(ProductReview.user_id == user.id, ProductReview.product_id == product_id)
        .with_for_update()
    )


def _observation(db: Session, review_id: uuid.UUID) -> Optional[FlavorObservation]:
    return db.scalar(select(FlavorObservation).where(FlavorObservation.review_id == review_id).with_for_update())


def _put_observation(db: Session, review: ProductReview, source_type: str, scores: dict[str, Optional[int]], **provenance) -> None:
    observation = _observation(db, review.id)
    if observation is None:
        observation = FlavorObservation(id=uuid.uuid4(), product_id=review.product_id, review_id=review.id)
        db.add(observation)
    observation.source_type = source_type
    for axis in AXES:
        setattr(observation, axis, scores.get(axis))
    observation.review_content_version = provenance.get("review_content_version")
    observation.model_name = provenance.get("model_name")
    observation.prompt_version = provenance.get("prompt_version")
    observation.input_hash = provenance.get("input_hash")
    observation.evidence = provenance.get("evidence") or {}
    observation.updated_at = _now()


def _drop_observation(db: Session, review_id: uuid.UUID) -> None:
    observation = _observation(db, review_id)
    if observation is not None:
        db.delete(observation)


def _apply_payload(db: Session, review: ProductReview, payload: ReviewPayload, is_new: bool) -> None:
    now = _now()
    if isinstance(payload, ShortReviewIn):
        changed = is_new or review.review_type != "short"
        review.review_type = "short"
        review.body = None
        review.analysis_status = "not_required"
        review.analysis_error_code = None
        review.analysis_available_at = None
        review.analyzed_at = None
        if changed and not is_new:
            review.content_version += 1
        db.flush()
        _put_observation(db, review, SOURCE_SHORT_REVIEW, payload.scores.as_dict())
    else:
        changed = is_new or review.review_type != "long" or review.body != payload.body
        review.review_type = "long"
        review.body = payload.body
        if changed:
            # 본문이 바뀌면 이전 분석 결과는 더 이상 이 리뷰의 근거가 아니므로 즉시 집계에서 뺀다.
            if not is_new:
                review.content_version += 1
            review.analysis_status = "pending"
            review.analysis_attempts = 0
            review.analysis_error_code = None
            review.analysis_available_at = now
            review.analyzed_at = None
            db.flush()
            _drop_observation(db, review.id)
    review.updated_at = now


def create_review(db: Session, user: User, product_id: str, payload: ReviewPayload) -> repository.ReviewRow:
    reviewable_product(db, product_id)
    if _locked_review(db, user, product_id) is not None:
        raise ReviewError("review_already_exists", 409)
    review = ProductReview(id=uuid.uuid4(), user_id=user.id, product_id=product_id,
                           content_version=1, analysis_attempts=0)
    db.add(review)
    try:
        _apply_payload(db, review, payload, is_new=True)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ReviewError("review_already_exists", 409)
    return repository.review_row(db, review)


def replace_review(db: Session, user: User, product_id: str, payload: ReviewPayload) -> repository.ReviewRow:
    reviewable_product(db, product_id)
    review = _locked_review(db, user, product_id)
    if review is None:
        raise ReviewError("review_not_found", 404)
    _apply_payload(db, review, payload, is_new=False)
    db.commit()
    return repository.review_row(db, review)


def delete_review(db: Session, user: User, product_id: str) -> None:
    """본인 리뷰 삭제. 상품이 비활성화돼도 본인 리뷰는 지울 수 있다."""
    review = _locked_review(db, user, product_id)
    if review is None:
        raise ReviewError("review_not_found", 404)
    _drop_observation(db, review.id)
    db.delete(review)
    db.commit()


def get_my_review(db: Session, user: User, product_id: str) -> repository.ReviewRow:
    review = db.scalar(select(ProductReview).where(ProductReview.user_id == user.id, ProductReview.product_id == product_id))
    if review is None:
        raise ReviewError("review_not_found", 404)
    return repository.review_row(db, review)


def list_product_reviews(db: Session, product_id: str, limit: int, cursor: Optional[str]):
    reviewable_product(db, product_id)
    try:
        return repository.list_product_reviews(db, product_id, limit, cursor)
    except repository.InvalidCursor:
        raise ReviewError("invalid_cursor", 400)


def list_my_reviews(db: Session, user: User, limit: int, cursor: Optional[str]):
    try:
        return repository.list_user_reviews(db, user.id, limit, cursor)
    except repository.InvalidCursor:
        raise ReviewError("invalid_cursor", 400)


def product_flavor(db: Session, product_id: str) -> repository.FlavorAggregate:
    reviewable_product(db, product_id)
    return repository.aggregate_product_flavor(db, product_id)


def _clean_scores(scores: dict[str, Optional[int]]) -> dict[str, Optional[int]]:
    unknown = set(scores) - set(AXES)
    if unknown:
        raise ValueError(f"unknown flavor axes: {sorted(unknown)}")
    clean: dict[str, Optional[int]] = {}
    for axis in AXES:
        value = scores.get(axis)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not SCORE_MIN <= value <= SCORE_MAX):
            raise ValueError(f"invalid score for {axis}")
        clean[axis] = value
    return clean


def body_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def record_long_review_analysis(
    db: Session,
    review_id: uuid.UUID,
    content_version: int,
    scores: dict[str, Optional[int]],
    *,
    model_name: str,
    prompt_version: str,
    evidence: Optional[dict] = None,
) -> bool:
    """긴 리뷰 분석 결과 반영. 분석 시작 시점의 content_version과 다르면 버리고 False를 반환한다.

    - 리뷰가 삭제됐거나 짧은 리뷰로 바뀌었거나 본문이 다시 수정된 경우 늦은 결과는 반영하지 않는다.
    - 근거가 있는 항목만 점수를 가진다. 모든 항목이 null이면 본문은 유지하고 상태만 no_flavor로 둔다.
    - Stub 결과처럼 실제 모델이 아닌 출처는 호출 측에서 걸러야 한다(model_name 필수).
    """
    if not model_name or not prompt_version:
        raise ValueError("model_name and prompt_version are required for LLM observations")
    clean = _clean_scores(scores)
    review = db.scalar(select(ProductReview).where(ProductReview.id == review_id).with_for_update())
    if review is None or review.review_type != "long" or review.content_version != content_version:
        db.rollback()
        return False
    now = _now()
    if any(value is not None for value in clean.values()):
        _put_observation(db, review, SOURCE_LONG_REVIEW, clean, review_content_version=content_version,
                         model_name=model_name, prompt_version=prompt_version,
                         input_hash=body_hash(review.body or ""), evidence=evidence)
        review.analysis_status = "succeeded"
    else:
        _drop_observation(db, review.id)
        review.analysis_status = "no_flavor"
    review.analysis_error_code = None
    review.analysis_available_at = None
    review.analyzed_at = now
    db.commit()
    return True


def put_product_ai_observation(
    db: Session,
    product_id: str,
    source_key: str,
    scores: dict[str, Optional[int]],
    *,
    model_name: str,
    prompt_version: str,
    input_hash: str,
    evidence: Optional[dict] = None,
) -> str:
    """상품 설명 등에서 만든 AI 향미 평가를 저장한다. 커밋은 호출 측이 한다.

    같은 (product_id, source_key)는 한 행만 두고 교체하므로 재분석해도 평가 수가 늘지 않는다.
    근거 있는 점수가 하나도 없으면 기존 평가를 지운다. 반환값: inserted | updated | unchanged | removed | skipped.
    """
    if not model_name or not prompt_version or not source_key:
        raise ValueError("model_name, prompt_version and source_key are required for AI observations")
    clean = _clean_scores(scores)
    observation = db.scalar(
        select(FlavorObservation)
        .where(FlavorObservation.product_id == product_id, FlavorObservation.source_type == SOURCE_PRODUCT_AI,
               FlavorObservation.source_key == source_key)
        .with_for_update()
    )
    if not any(value is not None for value in clean.values()):
        if observation is None:
            return "skipped"
        db.delete(observation)
        return "removed"
    evidence = evidence or {}
    if observation is not None and observation.scores() == clean and observation.model_name == model_name \
            and observation.prompt_version == prompt_version and observation.input_hash == input_hash \
            and observation.evidence == evidence:
        return "unchanged"
    status = "updated"
    if observation is None:
        observation = FlavorObservation(id=uuid.uuid4(), product_id=product_id, source_type=SOURCE_PRODUCT_AI,
                                        source_key=source_key)
        db.add(observation)
        status = "inserted"
    for axis in AXES:
        setattr(observation, axis, clean[axis])
    observation.model_name = model_name
    observation.prompt_version = prompt_version
    observation.input_hash = input_hash
    observation.evidence = evidence
    observation.updated_at = _now()
    return status


@dataclass(frozen=True)
class AnalysisJob:
    review_id: uuid.UUID
    content_version: int
    body: str
    category: str


def claim_analysis_jobs(db: Session, limit: int, settings: ReviewSettings) -> list[AnalysisJob]:
    """분석할 긴 리뷰를 가져와 processing으로 바꾼다.

    - 대상: pending, 재시도 시각이 지난 failed, 임대 시간이 지난 processing(작업자 중단).
    - FOR UPDATE SKIP LOCKED로 여러 작업자가 같은 리뷰를 동시에 가져가지 않는다.
    - LLM 호출 전에 커밋하므로 긴 호출 동안 리뷰 행을 잠그지 않는다.
    """
    now = _now()
    rows = db.execute(
        select(ProductReview, CatalogProduct.category)
        .join(CatalogProduct, CatalogProduct.id == ProductReview.product_id)
        .where(
            ProductReview.review_type == "long",
            ProductReview.analysis_status.in_(("pending", "processing", "failed")),
            ProductReview.analysis_available_at.is_not(None),
            ProductReview.analysis_available_at <= now,
        )
        .order_by(ProductReview.analysis_available_at, ProductReview.id)
        .limit(limit)
        .with_for_update(skip_locked=True, of=ProductReview)
    ).all()
    jobs = []
    for review, category in rows:
        if review.analysis_attempts >= settings.review_analysis_max_attempts:
            # 임대가 만료된 마지막 시도: 더 자동 재시도하지 않고 사용자 재시도를 기다린다.
            review.analysis_status = "failed"
            review.analysis_error_code = review.analysis_error_code or "analysis_timeout"
            review.analysis_available_at = None
            continue
        review.analysis_status = "processing"
        review.analysis_attempts += 1
        review.analysis_error_code = None
        review.analysis_available_at = now + timedelta(seconds=settings.review_analysis_lease_seconds)
        jobs.append(AnalysisJob(review.id, review.content_version, review.body or "", category))
    db.commit()
    return jobs


def _locked_job(db: Session, review_id: uuid.UUID, content_version: int) -> Optional[ProductReview]:
    review = db.scalar(select(ProductReview).where(ProductReview.id == review_id).with_for_update())
    if review is None or review.review_type != "long" or review.content_version != content_version:
        db.rollback()
        return None
    return review


def record_analysis_failure(db: Session, review_id: uuid.UUID, content_version: int, code: str,
                            retryable: bool, settings: ReviewSettings) -> bool:
    """분석 실패 기록. 본문은 그대로 둔다. 일시적 실패는 지수 백오프로 자동 재시도 시각을 잡는다."""
    review = _locked_job(db, review_id, content_version)
    if review is None or review.analysis_status != "processing":
        db.rollback()
        return False
    review.analysis_status = "failed"
    review.analysis_error_code = code
    if retryable and review.analysis_attempts < settings.review_analysis_max_attempts:
        delay = settings.review_analysis_backoff_seconds * 2 ** max(review.analysis_attempts - 1, 0)
        review.analysis_available_at = _now() + timedelta(seconds=delay)
    else:
        review.analysis_available_at = None
    db.commit()
    return True


def release_analysis_job(db: Session, review_id: uuid.UUID, content_version: int) -> None:
    """리뷰와 무관한 설정 오류로 분석하지 못했을 때 시도 횟수를 되돌리고 대기열로 돌려보낸다."""
    review = _locked_job(db, review_id, content_version)
    if review is None or review.analysis_status != "processing":
        db.rollback()
        return
    review.analysis_status = "pending"
    review.analysis_attempts = max(review.analysis_attempts - 1, 0)
    review.analysis_available_at = _now()
    db.commit()


def retry_review_analysis(db: Session, user: User, product_id: str) -> repository.ReviewRow:
    """분석이 실패한 본인 긴 리뷰를 다시 대기열에 넣는다."""
    reviewable_product(db, product_id)
    review = _locked_review(db, user, product_id)
    if review is None:
        raise ReviewError("review_not_found", 404)
    if review.review_type != "long" or review.analysis_status != "failed":
        db.rollback()
        raise ReviewError("analysis_not_retryable", 409)
    review.analysis_status = "pending"
    review.analysis_attempts = 0
    review.analysis_error_code = None
    review.analysis_available_at = _now()
    db.commit()
    return repository.review_row(db, review)
