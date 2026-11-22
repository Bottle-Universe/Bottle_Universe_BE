from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (JSON, Boolean, CheckConstraint, DateTime, ForeignKey,
                        Index, Numeric, SmallInteger, String, Text, UniqueConstraint, Uuid, func, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class CatalogProduct(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("length(trim(id)) > 0 AND length(trim(name)) > 0 AND length(trim(source)) > 0", name="ck_products_required"),
        CheckConstraint("category IN ('위스키','와인','맥주','사케')", name="ck_products_category"),
        CheckConstraint("abv IS NULL OR abv BETWEEN 0 AND 100", name="ck_products_abv"),
        CheckConstraint("price_usd IS NULL OR (price_usd >= 0 AND price_usd < 'Infinity'::numeric)", name="ck_products_price").ddl_if(dialect="postgresql"),
        CheckConstraint("(rating IS NULL) = (rating_scale_max IS NULL) AND (rating IS NULL OR (rating >= 0 AND rating_scale_max > 0 AND rating_scale_max < 'Infinity'::numeric AND rating <= rating_scale_max))", name="ck_products_rating").ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(attributes) = 'object'", name="ck_products_attributes").ddl_if(dialect="postgresql"),
        CheckConstraint("array_position(doc_tokens, NULL) IS NULL AND array_position(search_tokens, NULL) IS NULL", name="ck_products_tokens").ddl_if(dialect="postgresql"),
        Index("ix_products_search_doc", "search_doc", postgresql_using="gin"),
        Index("ix_products_search_tokens", "search_tokens", postgresql_using="gin"),
        Index("ix_products_category_id", "category", "id", postgresql_where=text("is_active")),
        Index("ix_products_country_id", "country", "id", postgresql_where=text("is_active")),
        Index("ix_products_country_name", "country", "name", "id", postgresql_where=text("is_active")),
        CheckConstraint("vintage IS NULL OR vintage BETWEEN 1800 AND 2100", name="ck_products_vintage"),
    )
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    brand: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(20))
    variety: Mapped[str] = mapped_column(Text, default="")
    abv: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2))
    price_usd: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2))
    rating: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 3))
    rating_scale_max: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 3))
    country: Mapped[str] = mapped_column(Text, default="")
    region: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    attributes: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=dict)
    source: Mapped[str] = mapped_column(Text)
    search_text: Mapped[str] = mapped_column(Text, default="")
    doc_tokens: Mapped[list] = mapped_column(JSON().with_variant(ARRAY(Text), "postgresql"), default=list)
    search_tokens: Mapped[list] = mapped_column(JSON().with_variant(ARRAY(Text), "postgresql"), default=list)
    search_doc: Mapped[str] = mapped_column(Text().with_variant(TSVECTOR(), "postgresql"), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # 내보낸 데이터셋(0005)에서 추가: 원본 상품명, 스타일 원문, 빈티지, 와인 식별 키, 도수 추정 여부, 이미지
    name_orig: Mapped[Optional[str]] = mapped_column(Text)
    style_orig: Mapped[str] = mapped_column(Text, default="", server_default="")
    vintage: Mapped[Optional[int]] = mapped_column(SmallInteger)
    wine_key: Mapped[Optional[str]] = mapped_column(Text)
    abv_estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    image_url: Mapped[Optional[str]] = mapped_column(Text)
    image_source: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductSource(Base):
    __tablename__ = "product_sources"
    __table_args__ = (
        UniqueConstraint("source_name", "source_key", name="uq_product_sources_identity"),
        CheckConstraint("length(trim(source_name)) > 0 AND length(trim(source_key)) > 0", name="ck_product_sources_required"),
        CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1", name="ck_product_sources_confidence"),
        CheckConstraint("review_status IN ('unreviewed','approved','rejected')", name="ck_product_sources_status"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="ck_product_sources_hash").ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(attributes) = 'object'", name="ck_product_sources_attributes").ddl_if(dialect="postgresql"),
        Index("ix_product_sources_product", "product_id"),
        Index("ix_product_sources_review", "review_status", "fetched_at", "id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    source_name: Mapped[str] = mapped_column(Text)
    source_key: Mapped[str] = mapped_column(Text)
    source_url: Mapped[Optional[str]] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    content_hash: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 4))
    review_status: Mapped[str] = mapped_column(String(16), default="unreviewed")
    attributes: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
