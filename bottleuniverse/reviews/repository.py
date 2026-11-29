"""리뷰·향미 집계 DB 접근."""
from __future__ import annotations

import base64
import binascii
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from ..auth.models import User
from ..flavor.axes import AXES
from ..products.models import CatalogProduct
from .models import SOURCE_PRODUCT_AI, USER_SOURCE_TYPES, FlavorObservation, ProductReview


class InvalidCursor(ValueError):
    pass


def encode_cursor(created_at: datetime, review_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{review_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        created_at, review_id = raw.split("|", 1)
        parsed = datetime.fromisoformat(created_at)
        if parsed.tzinfo is None:
            raise ValueError("naive cursor")
        return parsed, uuid.UUID(review_id)
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise InvalidCursor(str(exc)) from exc


@dataclass
class ReviewRow:
    review: ProductReview
    nickname: str
    observation: Optional[FlavorObservation]
    product: Optional[CatalogProduct] = None


def _page(db: Session, where, limit: int, cursor: Optional[str], with_product: bool) -> tuple[list[ReviewRow], Optional[str]]:
    columns = [ProductReview, User.nickname, FlavorObservation]
    if with_product:
        columns.append(CatalogProduct)
    stmt = (
        select(*columns)
        .join(User, User.id == ProductReview.user_id)
        .outerjoin(FlavorObservation, FlavorObservation.review_id == ProductReview.id)
        .where(where)
    )
    if with_product:
        stmt = stmt.join(CatalogProduct, CatalogProduct.id == ProductReview.product_id)
    if cursor:
        created_at, review_id = decode_cursor(cursor)
        stmt = stmt.where(or_(
            ProductReview.created_at < created_at,
            and_(ProductReview.created_at == created_at, ProductReview.id < review_id),
        ))
    rows = db.execute(stmt.order_by(ProductReview.created_at.desc(), ProductReview.id.desc()).limit(limit + 1)).all()
    items = [ReviewRow(row[0], row[1], row[2], row[3] if with_product else None) for row in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1].review
        next_cursor = encode_cursor(last.created_at, last.id)
    return items, next_cursor


def list_product_reviews(db: Session, product_id: str, limit: int, cursor: Optional[str]):
    return _page(db, ProductReview.product_id == product_id, limit, cursor, with_product=False)


def list_user_reviews(db: Session, user_id: str, limit: int, cursor: Optional[str]):
    return _page(db, ProductReview.user_id == user_id, limit, cursor, with_product=True)


def review_row(db: Session, review: ProductReview) -> ReviewRow:
    nickname = db.scalar(select(User.nickname).where(User.id == review.user_id))
    observation = db.scalar(select(FlavorObservation).where(FlavorObservation.review_id == review.id))
    return ReviewRow(review, nickname, observation)


@dataclass
class FlavorAggregate:
    sums: dict[str, int]
    counts: dict[str, int]
    user_review_count: int
    ai_evaluation_count: int
    app_scored_review_count: int
    external_scored_review_count: int
    review_count: int

    def average(self, axis: str) -> Optional[float]:
        count = self.counts[axis]
        return self.sums[axis] / count if count else None


def aggregate_product_flavor(db: Session, product_id: str) -> FlavorAggregate:
    """현재 저장된 평가 행 전체로 항목별 합계·평가 수를 다시 계산한다.

    출처별 가중치는 모두 1이다. NULL은 SUM/COUNT에서 빠지므로 '평가하지 않음'이 평균을 낮추지 않는다.
    """
    obs = FlavorObservation.__table__.c
    columns = []
    for axis in AXES:
        columns += [func.coalesce(func.sum(obs[axis]), 0), func.count(obs[axis])]
    columns += [
        func.count(case((obs.source_type.in_(USER_SOURCE_TYPES), 1))),
        func.count(case((obs.source_type == SOURCE_PRODUCT_AI, 1))),
        func.count(case((obs.source_type.in_(USER_SOURCE_TYPES[:-1]), 1))),
        func.count(case((obs.source_type == USER_SOURCE_TYPES[-1], 1))),
    ]
    row = db.execute(select(*columns).where(obs.product_id == product_id)).one()
    sums = {axis: int(row[i * 2]) for i, axis in enumerate(AXES)}
    counts = {axis: int(row[i * 2 + 1]) for i, axis in enumerate(AXES)}
    review_count = db.scalar(select(func.count()).select_from(ProductReview).where(ProductReview.product_id == product_id))
    return FlavorAggregate(sums, counts, int(row[-4]), int(row[-3]), int(row[-2]), int(row[-1]), int(review_count))


@dataclass
class FlavorProfile:
    product_id: str
    name: str
    brand: str
    category: str
    averages: dict[str, float]          # 평가가 있는 항목만
    counts: dict[str, int]
    user_review_count: int
    ai_evaluation_count: int


def active_flavor_profiles(db: Session) -> list[FlavorProfile]:
    """정상 등록 상품 중 향미 평가가 있는 상품의 항목별 평균·평가 수. aggregate_product_flavor와 같은 SUM/COUNT 규칙."""
    obs = FlavorObservation.__table__.c
    columns = [obs.product_id, CatalogProduct.name, CatalogProduct.brand, CatalogProduct.category]
    for axis in AXES:
        columns += [func.sum(obs[axis]), func.count(obs[axis])]
    columns += [func.count(case((obs.source_type.in_(USER_SOURCE_TYPES), 1))),
                func.count(case((obs.source_type == SOURCE_PRODUCT_AI, 1)))]
    rows = db.execute(
        select(*columns)
        .join(CatalogProduct, CatalogProduct.id == obs.product_id)
        .where(CatalogProduct.is_active.is_(True))
        .group_by(obs.product_id, CatalogProduct.name, CatalogProduct.brand, CatalogProduct.category)
    ).all()
    profiles = []
    for row in rows:
        averages, counts = {}, {}
        for index, axis in enumerate(AXES):
            total, count = row[4 + index * 2], int(row[5 + index * 2])
            if count:
                averages[axis] = int(total) / count
                counts[axis] = count
        profiles.append(FlavorProfile(row[0], row[1], row[2] or "", row[3], averages, counts, int(row[-2]), int(row[-1])))
    return profiles
