"""사용자 리뷰와 향미 평가(관측값) 테이블.

- product_reviews     : 사용자 한 명당 상품 하나에 대표 리뷰 한 개(짧은 리뷰 또는 긴 리뷰).
- flavor_observations : 집계에 들어가는 '평가 1건'. 출처마다 한 행이며 15개 향미 항목을
                        nullable 정수 컬럼으로 둔다. NULL은 '평가하지 않음', 0은 '특성 없음'.

항목별 평균은 이 테이블을 직접 AVG/COUNT 해서 구한다(평균의 평균을 저장하지 않는다).
"""
from __future__ import annotations

import uuid

from sqlalchemy import (JSON, CheckConstraint, Column, DateTime, ForeignKey, ForeignKeyConstraint,
                        Index, Integer, Numeric, SmallInteger, String, Table, Text, UniqueConstraint, Uuid, func, text)
from sqlalchemy.dialects.postgresql import JSONB

from ..database import Base
from ..flavor.axes import AXES, SCORE_MAX, SCORE_MIN

REVIEW_TYPES = ("short", "long")
# not_required: 짧은 리뷰. pending → processing → succeeded | no_flavor | failed: 긴 리뷰 분석 상태.
ANALYSIS_STATUSES = ("not_required", "pending", "processing", "succeeded", "no_flavor", "failed")
SOURCE_SHORT_REVIEW = "short_review"
SOURCE_LONG_REVIEW = "long_review_llm"
SOURCE_PRODUCT_AI = "product_ai"
# 외부 사이트에서 가져온 사용자 리뷰(Connosr·Vivino 등)를 LLM으로 분석한 점수. 사용자 리뷰 수에 포함한다.
SOURCE_EXTERNAL_REVIEW = "external_review"
SOURCE_TYPES = (SOURCE_SHORT_REVIEW, SOURCE_LONG_REVIEW, SOURCE_PRODUCT_AI, SOURCE_EXTERNAL_REVIEW)
USER_SOURCE_TYPES = (SOURCE_SHORT_REVIEW, SOURCE_LONG_REVIEW, SOURCE_EXTERNAL_REVIEW)
EXTERNAL_TEXT_TYPES = ("expert_review", "user_review")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


_json = JSON().with_variant(JSONB(), "postgresql")


review_table = Table(
    "product_reviews", Base.metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("user_id", String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("product_id", Text, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False),
    Column("review_type", String(8), nullable=False),
    Column("body", Text, nullable=True),
    # 본문·작성 방식이 바뀔 때마다 증가. 늦게 도착한 분석 결과가 최신 리뷰를 덮지 못하게 한다.
    Column("content_version", Integer, nullable=False, default=1),
    Column("analysis_status", String(16), nullable=False),
    Column("analysis_attempts", Integer, nullable=False, default=0),
    Column("analysis_error_code", Text, nullable=True),
    # 다음 분석 시도가 가능한 시각. pending=즉시, processing=작업 임대 만료, failed=재시도 예정 시각.
    # NULL이면 작업자가 자동으로 가져가지 않는다(성공·향미 없음·재시도 불가 실패·짧은 리뷰).
    Column("analysis_available_at", DateTime(timezone=True), nullable=True),
    Column("analyzed_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("user_id", "product_id", name="uq_product_reviews_user_product"),
    UniqueConstraint("id", "product_id", name="uq_product_reviews_id_product"),
    CheckConstraint(_in("review_type", REVIEW_TYPES), name="ck_product_reviews_type"),
    CheckConstraint(_in("analysis_status", ANALYSIS_STATUSES), name="ck_product_reviews_analysis_status"),
    CheckConstraint(
        "(review_type = 'short' AND body IS NULL AND analysis_status = 'not_required') OR "
        "(review_type = 'long' AND body IS NOT NULL AND length(trim(body)) > 0 AND analysis_status <> 'not_required')",
        name="ck_product_reviews_shape",
    ),
    CheckConstraint("content_version >= 1 AND analysis_attempts >= 0", name="ck_product_reviews_counters"),
    Index("ix_product_reviews_product_created", "product_id", text("created_at DESC"), text("id DESC")),
    Index("ix_product_reviews_user_created", "user_id", text("created_at DESC"), text("id DESC")),
    Index("ix_product_reviews_analysis_queue", "analysis_available_at",
          postgresql_where=text("analysis_status IN ('pending','processing','failed') AND analysis_available_at IS NOT NULL")),
)


external_review_table = Table(
    "external_reviews", Base.metadata,
    Column("id", Text, primary_key=True),
    Column("product_id", Text, ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
    Column("source", Text, nullable=False),
    # expert_review: 평론가 테이스팅 노트(상품 설명 성격) → product_ai 점수. user_review: 외부 사용자 리뷰 → external_review 점수.
    Column("text_type", String(16), nullable=False),
    Column("lang", String(8), nullable=False, default="en", server_default="en"),
    Column("body", Text, nullable=False),
    Column("source_url", Text, nullable=True),
    # 원 사이트의 100점 평점(Connosr). 별점을 받지 않는 정책이라 화면·집계에는 쓰지 않고 보관만 한다.
    Column("source_rating", Numeric(6, 2), nullable=True),
    Column("imported_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("length(trim(id)) > 0 AND length(trim(source)) > 0 AND length(trim(body)) > 0",
                    name="ck_external_reviews_required"),
    CheckConstraint(_in("text_type", EXTERNAL_TEXT_TYPES), name="ck_external_reviews_text_type"),
    Index("ix_external_reviews_product", "product_id", "text_type"),
)


observation_table = Table(
    "flavor_observations", Base.metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("product_id", Text, ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
    Column("source_type", String(20), nullable=False),
    Column("review_id", Uuid, nullable=True),
    # 상품 AI 평가의 식별자(예: 'description'). 같은 키 재분석은 행을 교체해 평가 수를 늘리지 않는다.
    Column("source_key", Text, nullable=True),
    Column("external_review_id", Text, ForeignKey("external_reviews.id", ondelete="CASCADE"), nullable=True),
    *[Column(axis, SmallInteger, nullable=True) for axis in AXES],
    Column("review_content_version", Integer, nullable=True),
    Column("model_name", Text, nullable=True),
    Column("prompt_version", Text, nullable=True),
    Column("input_hash", String(64), nullable=True),
    Column("evidence", _json, nullable=False, default=dict),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["review_id", "product_id"], ["product_reviews.id", "product_reviews.product_id"],
                         ondelete="CASCADE", name="fk_flavor_observations_review"),
    UniqueConstraint("review_id", name="uq_flavor_observations_review"),
    UniqueConstraint("external_review_id", name="uq_flavor_observations_external_review"),
    CheckConstraint(
        "(source_type <> 'external_review' OR external_review_id IS NOT NULL) AND "
        "(external_review_id IS NULL OR source_type IN ('external_review','product_ai'))",
        name="ck_flavor_observations_external",
    ),
    CheckConstraint(_in("source_type", SOURCE_TYPES), name="ck_flavor_observations_source"),
    CheckConstraint(
        "(source_type IN ('short_review','long_review_llm')) = (review_id IS NOT NULL) AND "
        "(source_type = 'product_ai') = (source_key IS NOT NULL)",
        name="ck_flavor_observations_owner",
    ),
    CheckConstraint(
        "source_type = 'short_review' OR (model_name IS NOT NULL AND prompt_version IS NOT NULL)",
        name="ck_flavor_observations_provenance",
    ),
    CheckConstraint(
        "(source_type = 'long_review_llm') = (review_content_version IS NOT NULL)",
        name="ck_flavor_observations_review_version",
    ),
    *[CheckConstraint(f"{axis} IS NULL OR {axis} BETWEEN {SCORE_MIN} AND {SCORE_MAX}", name=f"ck_flavor_observations_{axis}")
      for axis in AXES],
    CheckConstraint("jsonb_typeof(evidence) = 'object'", name="ck_flavor_observations_evidence").ddl_if(dialect="postgresql"),
    CheckConstraint(f"num_nonnulls({','.join(AXES)}) >= 1", name="ck_flavor_observations_any_score").ddl_if(dialect="postgresql"),
    Index("ix_flavor_observations_product", "product_id", "source_type"),
    Index("uq_flavor_observations_product_ai", "product_id", "source_key", unique=True,
          postgresql_where=text("source_type = 'product_ai'"), sqlite_where=text("source_type = 'product_ai'")),
)


class ProductReview(Base):
    __table__ = review_table


class ExternalReview(Base):
    __table__ = external_review_table


class FlavorObservation(Base):
    __table__ = observation_table

    def scores(self) -> dict:
        return {axis: getattr(self, axis) for axis in AXES}
