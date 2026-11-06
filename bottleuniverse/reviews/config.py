from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ReviewSettings(BaseSettings):
    """리뷰·집계·추천 기준값. 초기값이며 실제 데이터 검증 후 환경변수로 조정한다."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 서로 다른 사용자 리뷰가 이 수 미만이면 '리뷰 부족'으로 표시한다(AI 평가는 세지 않음).
    flavor_min_user_reviews: int = Field(default=3, ge=1)
    # 추천 후보와 기준 상품이 공통으로 가진 유효 향미 항목의 최소 수(추천 단계에서 사용).
    recommend_min_common_axes: int = Field(default=3, ge=1, le=15)


@lru_cache
def get_review_settings() -> ReviewSettings:
    return ReviewSettings()
