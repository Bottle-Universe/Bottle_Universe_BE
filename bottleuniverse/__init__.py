"""바틀 유니버스 — 라벨 스캔 → 데이터 탐색 코어 패키지.

MVP 범위: 라벨 인식(스텁) → 통합 데이터셋에서 술 정보 조회.
주종: 위스키 / 와인 / 맥주 / 사케.

핵심 엔진(models, normalize, adapters, dataset, matcher, pipeline)은
외부 의존성이 없어 어디서든 import 가능하다. HTTP API(api.py)만 FastAPI를 쓴다.
"""
from .models import Product, LabelExtraction
from .pipeline import LookupService
from .extractor import LabelExtractor, StubExtractor

__all__ = ["Product", "LabelExtraction", "LookupService",
           "LabelExtractor", "StubExtractor"]
__version__ = "0.1.0"
