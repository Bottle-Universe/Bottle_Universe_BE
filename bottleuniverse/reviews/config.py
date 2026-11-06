from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ReviewSettings(BaseSettings):
    """리뷰·집계·추천 기준값. 초기값이며 실제 데이터 검증 후 환경변수로 조정한다."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 서로 다른 사용자 리뷰가 이 수 미만이면 '리뷰 부족'으로 표시한다(AI 평가는 세지 않음).
    flavor_min_user_reviews: int = Field(default=3, ge=1)
    # 추천 후보와 기준 상품이 공통으로 가진 유효 향미 항목의 최소 수(추천 단계에서 사용).
    recommend_min_common_axes: int = Field(default=3, ge=1, le=15)

    # 긴 리뷰 LLM 분석. 모델은 환경변수 REVIEW_ANALYSIS_MODEL로 바꿀 수 있다.
    review_analysis_model: str = "claude-opus-5-5"
    review_analysis_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    review_analysis_timeout_seconds: float = Field(default=60.0, gt=0)
    # 일시적 실패(429·5xx·네트워크)의 자동 재시도 횟수 상한. 넘으면 사용자 재시도를 기다린다.
    review_analysis_max_attempts: int = Field(default=3, ge=1)
    review_analysis_backoff_seconds: int = Field(default=60, ge=1)
    # processing 상태로 이 시간이 지나면 작업자가 죽은 것으로 보고 다시 가져간다.
    review_analysis_lease_seconds: int = Field(default=300, ge=30)


@lru_cache
def get_review_settings() -> ReviewSettings:
    return ReviewSettings()
