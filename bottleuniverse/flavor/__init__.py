"""flavor — 리뷰 텍스트 → 15차원 향미 벡터 → 3D 향미 우주 좌표 파이프라인.

모듈 구성 (단방향 의존):
    axes.py        15개 향미 축의 단일 원천 — 키·한글 라벨·0↔10 앵커·주종 baseline
    types.py       FlavorVector(점수+결측 마스크) · 결측 채움(baseline)·배열화
    vectorizer.py  ① 리뷰 → 벡터 (Claude tool structured output + 오프라인 Stub)
    embedder.py    ② 벡터 → 3D 좌표 (UMAP fit 1회 + transform, 등방 스케일)
    service.py     ①→② 오케스트레이션 + 코퍼스 학습/영속화

핵심 설계:
    · 미언급 축은 0이 아니라 null → 임베딩 시 주종 baseline으로 채워 왜곡 방지
    · 좌표 안정성: 전체 코퍼스로 UMAP을 한 번 fit → 신규 병은 transform만
    · numpy/umap 등 수치 의존성은 이 패키지 안에서 지연 import (코어 엔진 무의존 유지)
"""
from .types import FlavorVector
from .service import FlavorService, default_flavor_service

__all__ = ["FlavorVector", "FlavorService", "default_flavor_service"]
