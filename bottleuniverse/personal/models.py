"""개인 기록 테이블.

- user_products  : 회원·상품 관계. 관심(is_favorite)과 마셔 봄(tasted_at)은 독립 상태이며 둘 다 해제하면 행을 지운다.
- scan_histories : 로그인 회원의 스캔 결과. 이미지·AI 원문은 저장하지 않는다. 익명 스캔은 저장하지 않는다.

JSONB 형태 검사(CHECK)는 PostgreSQL migration(0006)에만 있다. 모델은 SQLite 테스트에서도 만들 수 있게 둔다.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Numeric, String, Text, Uuid, func)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base

SCAN_STATUSES = ("HIT", "AMBIGUOUS", "LOW_CONFIDENCE", "ENRICHED", "MISS")
MAX_SCAN_CANDIDATES = 10

_json = JSON().with_variant(JSONB(), "postgresql")


class UserProduct(Base):
    __tablename__ = "user_products"
    __table_args__ = (CheckConstraint("is_favorite OR tasted_at IS NOT NULL", name="ck_user_products_state"),)

    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[str] = mapped_column(Text, ForeignKey("products.id", ondelete="RESTRICT"), primary_key=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tasted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ScanHistory(Base):
    __tablename__ = "scan_histories"
    __table_args__ = (
        CheckConstraint("result_status IN (" + ",".join(f"'{s}'" for s in SCAN_STATUSES) + ")",
                        name="ck_scan_histories_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    matched_product_id: Mapped[Optional[str]] = mapped_column(
        Text, ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    result_status: Mapped[str] = mapped_column(String(20), nullable=False)
    extraction: Mapped[dict] = mapped_column(_json, nullable=False, default=dict)
    candidates: Mapped[list] = mapped_column(_json, nullable=False, default=list)
    match_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6), nullable=True)
    extraction_confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
