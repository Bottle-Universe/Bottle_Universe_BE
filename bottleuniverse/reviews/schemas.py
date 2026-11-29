from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, StrictInt, create_model, field_validator, model_validator

from ..flavor.axes import AXES, LABELS, SCORE_MAX, SCORE_MIN

REVIEW_BODY_MIN_LENGTH = 10
REVIEW_BODY_MAX_LENGTH = 5000

Score = Optional[Annotated[StrictInt, Field(ge=SCORE_MIN, le=SCORE_MAX)]]

_ScoresBase = create_model(
    "_ScoresBase",
    __config__=ConfigDict(extra="forbid"),
    **{axis: (Score, Field(default=None, description=f"{LABELS[axis]} 0~10. 미입력은 null")) for axis in AXES},
)


class FlavorScoresIn(_ScoresBase):
    """슬라이더 입력. 0은 '특성 없음', null/생략은 '평가하지 않음'. 최소 한 항목 필요."""

    @model_validator(mode="after")
    def _at_least_one(self):
        if all(getattr(self, axis) is None for axis in AXES):
            raise ValueError("at least one flavor score is required")
        return self

    def as_dict(self) -> dict[str, Optional[int]]:
        return {axis: getattr(self, axis) for axis in AXES}


class ShortReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["short"]
    scores: FlavorScoresIn


class LongReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["long"]
    body: str

    @field_validator("body")
    @classmethod
    def _body(cls, value: str) -> str:
        value = value.strip()
        if not REVIEW_BODY_MIN_LENGTH <= len(value) <= REVIEW_BODY_MAX_LENGTH:
            raise ValueError("body length is out of range")
        return value


ReviewIn = Annotated[Union[ShortReviewIn, LongReviewIn], Field(discriminator="type")]


class ReviewAuthorOut(BaseModel):
    nickname: str


class ReviewProductOut(BaseModel):
    id: str
    name: str
    category: str
    is_active: bool


class ReviewAnalysisOut(BaseModel):
    status: Literal["not_required", "pending", "processing", "succeeded", "no_flavor", "failed"]
    attempts: int
    error_code: Optional[str] = None
    analyzed_at: Optional[datetime] = None


class ReviewOut(BaseModel):
    id: uuid.UUID
    product_id: str
    type: Literal["short", "long"]
    body: Optional[str]
    scores: dict[str, Optional[int]] = Field(description="15개 항목. 짧은 리뷰는 입력값, 긴 리뷰는 분석 성공 시 추출값, 그 외 null")
    analysis: ReviewAnalysisOut
    author: ReviewAuthorOut
    product: Optional[ReviewProductOut] = None
    created_at: datetime
    updated_at: datetime


class ReviewPageOut(BaseModel):
    items: list[ReviewOut]
    next_cursor: Optional[str] = None


class FlavorAxisStatOut(BaseModel):
    axis: str
    label: str
    average: Optional[float] = Field(description="유효 점수 합계 / 평가 수. 평가가 없으면 null")
    count: int


class ProductFlavorOut(BaseModel):
    product_id: str
    axes: list[FlavorAxisStatOut]
    review_count: int = Field(description="이 상품의 전체 리뷰 수(분석 대기 긴 리뷰 포함)")
    user_review_count: int = Field(description="향미 점수로 집계된 앱·외부 사용자 리뷰 합계")
    app_scored_review_count: int = Field(description="향미 점수로 집계된 앱 사용자 리뷰 수")
    external_scored_review_count: int = Field(description="향미 점수로 집계된 외부 사이트 사용자 리뷰 수(앱 리뷰 목록에는 표시되지 않음)")
    ai_evaluation_count: int = Field(description="반영된 상품 AI 평가 수. 사용자 리뷰 수에 포함하지 않음")
    min_user_reviews: int
    insufficient_reviews: bool
    includes_ai: bool
