"""보관함(관심·마셔 봄)과 스캔 이력 규칙.

보관함
- 관심과 마셔 봄은 독립 상태다. 관심 표시만으로 마셔 봄을 기록하지 않는다. 둘 다 해제하면 행을 지운다.
- 추가는 정상 등록 상품(리뷰와 같은 기준, products.is_active)만 가능하다. 해제는 비활성 상품도 가능하다.
- 마셔 봄은 상품당 시각 하나다. 다시 기록하면 시각을 덮어쓴다(여러 번 마신 기록은 후속).

스캔 이력
- 로그인 회원의 /scan, /scan_base64 결과만 저장한다. 이미지·base64·AI 응답 원문은 저장하지 않는다.
- 후보는 당시 진단용 snapshot(상품 ID·점수, 최대 10개)이며 FK가 아니다.
- 서버가 확정한 HIT/ENRICHED만 matched_product_id로 연결한다.
"""
from __future__ import annotations

import base64
import binascii
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..auth.models import User
from ..products.models import CatalogProduct
from ..reviews.service import ReviewError, reviewable_product
from .models import MAX_SCAN_CANDIDATES, SCAN_STATUSES, ScanHistory, UserProduct

# 기기 시계 차이를 감안해 이만큼 미래의 마신 시각은 허용한다.
FUTURE_SKEW = timedelta(minutes=5)
LIST_FILTERS = ("all", "favorite", "tasted")


class PersonalError(RuntimeError):
    def __init__(self, code: str, status_code: int):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _active_product(db: Session, product_id: str) -> CatalogProduct:
    try:
        return reviewable_product(db, product_id)
    except ReviewError as exc:
        raise PersonalError(exc.code, exc.status_code) from exc


# ── 커서: (정렬 시각, 키) ────────────────────────────────────────────────
def encode_cursor(at: datetime, key: str) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{key}".encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        at, key = raw.split("|", 1)
        parsed = datetime.fromisoformat(at)
        if parsed.tzinfo is None or not key:
            raise ValueError("bad cursor")
        return parsed, key
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise PersonalError("invalid_cursor", 400) from exc


# ── 보관함 ───────────────────────────────────────────────────────────────
@dataclass
class CollectionState:
    product_id: str
    is_favorite: bool
    tasted_at: Optional[datetime]
    updated_at: Optional[datetime]


def _state(product_id: str, row: Optional[UserProduct]) -> CollectionState:
    if row is None:
        return CollectionState(product_id, False, None, None)
    return CollectionState(product_id, row.is_favorite, row.tasted_at, row.updated_at)


def _upsert(db: Session, user: User, product_id: str, values: dict[str, Any]) -> CollectionState:
    now = _now()
    stmt = insert(UserProduct).values(user_id=user.id, product_id=product_id, created_at=now, updated_at=now,
                                      is_favorite=values.get("is_favorite", False), tasted_at=values.get("tasted_at"))
    stmt = stmt.on_conflict_do_update(index_elements=["user_id", "product_id"], set_={**values, "updated_at": now})
    db.execute(stmt)
    db.commit()
    return get_state(db, user, product_id)


def _clear(db: Session, user: User, product_id: str, field: str) -> CollectionState:
    row = db.scalar(select(UserProduct).where(UserProduct.user_id == user.id, UserProduct.product_id == product_id)
                    .with_for_update())
    if row is not None:
        if field == "is_favorite":
            row.is_favorite = False
        else:
            row.tasted_at = None
        if not row.is_favorite and row.tasted_at is None:
            db.delete(row)
            row = None
        else:
            row.updated_at = _now()
        db.commit()
    return _state(product_id, row)


def get_state(db: Session, user: User, product_id: str) -> CollectionState:
    row = db.get(UserProduct, (user.id, product_id))
    if row is None and db.get(CatalogProduct, product_id) is None:
        raise PersonalError("product_not_found", 404)
    if row is not None:
        db.refresh(row)
    return _state(product_id, row)


def set_favorite(db: Session, user: User, product_id: str) -> CollectionState:
    _active_product(db, product_id)
    return _upsert(db, user, product_id, {"is_favorite": True})


def clear_favorite(db: Session, user: User, product_id: str) -> CollectionState:
    return _clear(db, user, product_id, "is_favorite")


def set_tasted(db: Session, user: User, product_id: str, tasted_at: Optional[datetime]) -> CollectionState:
    _active_product(db, product_id)
    at = tasted_at or _now()
    if at.tzinfo is None:
        raise PersonalError("tasted_at_timezone_required", 422)
    if at > _now() + FUTURE_SKEW:
        raise PersonalError("tasted_at_in_future", 422)
    return _upsert(db, user, product_id, {"tasted_at": at})


def clear_tasted(db: Session, user: User, product_id: str) -> CollectionState:
    return _clear(db, user, product_id, "tasted_at")


def list_collection(db: Session, user: User, kind: str, limit: int, cursor: Optional[str]):
    """보관함 목록. tasted는 마신 시각 최신순, 나머지는 수정 시각 최신순."""
    sort_col = UserProduct.tasted_at if kind == "tasted" else UserProduct.updated_at
    query = (select(UserProduct, CatalogProduct).join(CatalogProduct, CatalogProduct.id == UserProduct.product_id)
             .where(UserProduct.user_id == user.id))
    if kind == "favorite":
        query = query.where(UserProduct.is_favorite.is_(True))
    elif kind == "tasted":
        query = query.where(UserProduct.tasted_at.is_not(None))
    if cursor:
        at, key = decode_cursor(cursor)
        query = query.where(or_(sort_col < at, and_(sort_col == at, UserProduct.product_id > key)))
    rows = db.execute(query.order_by(sort_col.desc(), UserProduct.product_id).limit(limit + 1)).all()
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1][0]
        next_cursor = encode_cursor(last.tasted_at if kind == "tasted" else last.updated_at, last.product_id)
    return rows, next_cursor


@dataclass
class CollectionSummary:
    tasted_count: int
    favorite_count: int
    categories: list[tuple[str, int]]
    countries: list[tuple[str, int]]
    average_abv: Optional[float]


def collection_summary(db: Session, user: User) -> CollectionSummary:
    """마셔 본 상품의 주종·국가 분포와 평균 도수(계정 통계·도감·도전과제용)."""
    mine = UserProduct.user_id == user.id
    tasted = and_(mine, UserProduct.tasted_at.is_not(None))
    tasted_count = db.scalar(select(func.count()).select_from(UserProduct).where(tasted)) or 0
    favorite_count = db.scalar(select(func.count()).select_from(UserProduct)
                               .where(mine, UserProduct.is_favorite.is_(True))) or 0
    joined = select(CatalogProduct).join(UserProduct, UserProduct.product_id == CatalogProduct.id).where(tasted).subquery()

    def grouped(column):
        rows = db.execute(select(column, func.count()).where(column != "").group_by(column)
                          .order_by(func.count().desc(), column)).all()
        return [(value, count) for value, count in rows]

    categories = grouped(joined.c.category)
    countries = grouped(joined.c.country)
    average = db.scalar(select(func.avg(joined.c.abv)))
    return CollectionSummary(tasted_count, favorite_count, categories, countries,
                             None if average is None else round(float(average), 1))


# ── 스캔 이력 ─────────────────────────────────────────────────────────────
def _decimal(value: Any, low: float, high: float) -> Optional[Decimal]:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite() or number < low or number > high:
        return None
    return number


def _candidate(item: dict) -> Optional[dict]:
    product = item.get("product") or {}
    if not product.get("id"):
        return None
    score = item.get("score")
    return {"product_id": str(product["id"]), "score": score if isinstance(score, (int, float)) else None}


def summarize_result(result: dict) -> tuple[str, Optional[str], list[dict], Any]:
    """lookup 응답 → (상태, 확정 상품 ID, 후보 snapshot, 매칭 점수)."""
    status = result.get("status")
    if status not in SCAN_STATUSES:
        raise ValueError(f"unknown scan status: {status}")
    if status in ("HIT", "ENRICHED"):
        item = _candidate({"product": result.get("product"), "score": result.get("score")})
        candidates = [item] if item else []
        return status, item["product_id"] if item else None, candidates, result.get("score")
    if status == "MISS":
        return status, None, [], result.get("top_local_score")
    candidates = [c for c in (_candidate(item) for item in result.get("candidates") or []) if c]
    candidates = candidates[:MAX_SCAN_CANDIDATES]
    return status, None, candidates, candidates[0]["score"] if candidates else None


def record_scan(db: Session, user: User, extraction: dict, result: dict) -> uuid.UUID:
    status, matched, candidates, score = summarize_result(result)
    if matched is not None and db.get(CatalogProduct, matched) is None:
        matched = None  # 응답 상품이 DB에 없으면(저장 실패 등) 연결하지 않는다
    cleaned = {key: value for key, value in extraction.items()
               if key != "confidence" and value not in (None, "")}
    scan = ScanHistory(id=uuid.uuid4(), user_id=user.id, matched_product_id=matched, result_status=status,
                       extraction=cleaned, candidates=candidates,
                       match_score=_decimal(score, 0, 999999),
                       extraction_confidence=_decimal(extraction.get("confidence"), 0, 1))
    db.add(scan)
    db.commit()
    return scan.id


def list_scans(db: Session, user: User, limit: int, cursor: Optional[str]):
    query = (select(ScanHistory, CatalogProduct)
             .outerjoin(CatalogProduct, CatalogProduct.id == ScanHistory.matched_product_id)
             .where(ScanHistory.user_id == user.id))
    if cursor:
        at, key = decode_cursor(cursor)
        try:
            scan_id = uuid.UUID(key)
        except ValueError as exc:
            raise PersonalError("invalid_cursor", 400) from exc
        query = query.where(or_(ScanHistory.created_at < at,
                                and_(ScanHistory.created_at == at, ScanHistory.id < scan_id)))
    rows = db.execute(query.order_by(ScanHistory.created_at.desc(), ScanHistory.id.desc()).limit(limit + 1)).all()
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1][0]
        next_cursor = encode_cursor(last.created_at, str(last.id))
    return rows, next_cursor


def delete_scan(db: Session, user: User, scan_id: uuid.UUID) -> None:
    deleted = db.execute(delete(ScanHistory).where(ScanHistory.id == scan_id, ScanHistory.user_id == user.id))
    if deleted.rowcount == 0:
        db.rollback()
        raise PersonalError("scan_not_found", 404)
    db.commit()
