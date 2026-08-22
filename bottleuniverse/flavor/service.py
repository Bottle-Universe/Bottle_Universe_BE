"""①→② 오케스트레이션 — 리뷰/벡터를 받아 향미 우주 좌표까지.

FlavorService
  vectorize(text, category)        → FlavorVector (15축, 결측 null)
  position(text|scores, category)  → {coordinates, flavor}   (임베더 fit 필요)
  build_from_corpus(items)         → 코퍼스로 임베더 fit + 저장(좌표계 확정)

임베더는 '한 번 fit → 신규는 transform' 이므로, 서비스 생성 시 저장된 모델을
로드하고, 없으면 position()은 명확한 에러를 낸다(build_from_corpus 유도).
"""
from __future__ import annotations
import os
from typing import Optional, Sequence

from .types import FlavorVector
from .vectorizer import FlavorVectorizer, default_vectorizer
from .embedder import FlavorEmbedder


class FlavorService:
    def __init__(self, vectorizer: FlavorVectorizer | None = None,
                 embedder: FlavorEmbedder | None = None,
                 fill: str = "baseline", model_path: str | None = None):
        self.vectorizer = vectorizer or default_vectorizer()
        self.fill = fill
        self.model_path = model_path
        # 저장된 임베더 우선 로드
        if embedder is not None:
            self.embedder = embedder
        elif model_path and os.path.exists(model_path):
            try:
                self.embedder = FlavorEmbedder.load(model_path)
            except Exception as e:
                print(f"[flavor] 임베더 로드 실패({e}) → 미학습 상태")
                self.embedder = FlavorEmbedder()
        else:
            self.embedder = FlavorEmbedder()

    # ── ① 리뷰 → 벡터 ──────────────────────────────────────────────────
    def vectorize(self, text: str, category: str | None = None) -> FlavorVector:
        return self.vectorizer.vectorize(text, category)

    # ── ② 벡터/리뷰 → 좌표 ─────────────────────────────────────────────
    def position(self, *, text: str | None = None, scores: dict | None = None,
                 category: str | None = None) -> dict:
        """text 또는 scores(dict) 중 하나로 좌표를 만든다."""
        if not self.embedder.is_fitted:
            raise RuntimeError(
                "향미 좌표계가 아직 학습되지 않았습니다. build_from_corpus()로 코퍼스를 먼저 학습하세요.")
        if scores is not None:
            fv = FlavorVector.from_dict(scores, category=category, source="input")
        else:
            fv = self.vectorize(text or "", category)
        coord = self.embedder.transform_one(fv.to_list(fill=self.fill))
        return {"coordinates": coord, "flavor": fv.to_public()}

    # ── 코퍼스 학습(좌표계 확정) ───────────────────────────────────────
    def build_from_corpus(self, items: Sequence[FlavorVector | dict], *, save: bool = True) -> dict:
        """items: FlavorVector 목록 또는 {scores, category} dict 목록.
        전체를 임베딩 공간에 fit해 좌표계를 확정하고(선택) 저장한다."""
        vectors: list[FlavorVector] = []
        for it in items:
            if isinstance(it, FlavorVector):
                vectors.append(it)
            else:
                vectors.append(FlavorVector.from_dict(
                    it.get("scores", {}), category=it.get("category"), source="dataset"))
        matrix = [v.to_list(fill=self.fill) for v in vectors]
        self.embedder.fit(matrix)
        if save and self.model_path:
            self.embedder.save(self.model_path)
        return {"fitted": self.embedder.is_fitted, "count": len(matrix), **self.embedder.info,
                "saved_to": self.model_path if (save and self.model_path) else None}


def default_flavor_service() -> FlavorService:
    """config 기반 기본 서비스. 조회용 벡터라이저는 기본 stub(무료·빌드와 일치)."""
    from .. import config as C
    from .vectorizer import StubVectorizer, default_vectorizer
    vec = default_vectorizer() if getattr(C, "FLAVOR_VECTORIZER", "stub") == "llm" else StubVectorizer()
    return FlavorService(
        vectorizer=vec,
        fill=getattr(C, "FLAVOR_FILL", "baseline"),
        model_path=getattr(C, "FLAVOR_MODEL_PATH", None),
        embedder=FlavorEmbedder(
            n_components=getattr(C, "FLAVOR_DIMS", 3),
            cube=getattr(C, "FLAVOR_CUBE", 4.0),
            scaling=getattr(C, "FLAVOR_SCALING", "isotropic"),
            n_neighbors=getattr(C, "FLAVOR_NEIGHBORS", 15),
            seed=getattr(C, "FLAVOR_SEED", 42),
        ) if not (getattr(C, "FLAVOR_MODEL_PATH", None) and os.path.exists(C.FLAVOR_MODEL_PATH)) else None,
    )
