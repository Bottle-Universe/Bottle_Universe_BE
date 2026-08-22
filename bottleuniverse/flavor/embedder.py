"""② 15차원 향미 벡터 → 3D 향미 우주 좌표.

좌표 안정성이 핵심:
    전체 코퍼스로 UMAP을 **한 번 fit** → 이후 신규 병은 **transform** 만.
    (매번 fit_transform 하면 기존 별들의 좌표가 통째로 흔들려 사용자가 봐온 별자리가 바뀜)

스케일링:
    isotropic(권장) — 세 축을 같은 배율로 줄여 정육면체(-cube~cube)에 매핑.
                      UMAP이 만든 상대 거리를 보존(별 사이 거리 = 향미 유사도).
    anisotropic     — 축별 MinMax(-cube~cube). 꽉 채우지만 거리 왜곡.

의존성(numpy·umap-learn·scikit-learn)은 이 모듈에서만 지연 import — 코어 엔진은 무의존.
umap 미설치 시 scikit-learn PCA로 자동 폴백한다.
"""
from __future__ import annotations
import os
import pickle
from typing import Optional, Sequence


class FlavorEmbedder:
    """향미 벡터 ↔ 3D 좌표. fit 후 transform, save/load 지원."""

    def __init__(self, n_components: int = 3, cube: float = 4.0, scaling: str = "isotropic",
                 n_neighbors: int = 15, min_dist: float = 0.1, seed: int = 42,
                 backend: str = "auto"):
        self.n_components = n_components
        self.cube = float(cube)
        self.scaling = scaling
        self.n_neighbors = n_neighbors
        self.min_dist = min_dist
        self.seed = seed
        self.backend = backend            # 'auto' | 'umap' | 'pca'
        self._reducer = None
        self._used_backend: Optional[str] = None
        self._scale_center = None         # np.ndarray (n_components,)
        self._scale_factor = None         # float(isotropic) | np.ndarray(anisotropic)

    # ── 상태 ───────────────────────────────────────────────────────────
    @property
    def is_fitted(self) -> bool:
        return self._reducer is not None and self._scale_center is not None

    @property
    def info(self) -> dict:
        return {"fitted": self.is_fitted, "backend": self._used_backend,
                "scaling": self.scaling, "cube": self.cube, "n_components": self.n_components}

    # ── 학습 ───────────────────────────────────────────────────────────
    def fit(self, matrix: Sequence[Sequence[float]]) -> "FlavorEmbedder":
        import numpy as np
        X = np.asarray(matrix, dtype=float)
        if X.ndim != 2 or X.shape[0] < 2:
            raise ValueError("fit에는 최소 2개 이상의 벡터 행렬이 필요합니다.")

        self._reducer, self._used_backend = self._make_reducer(X.shape[0], X.shape[1])
        emb = self._reducer.fit_transform(X)
        self._fit_scale(emb)
        return self

    def transform(self, vectors: Sequence[Sequence[float]] | Sequence[float]):
        """벡터(1개 또는 N개) → 좌표 리스트[{x,y,z}, ...]."""
        import numpy as np
        if not self.is_fitted:
            raise RuntimeError("embedder가 아직 fit되지 않았습니다. build_from_corpus/fit 먼저 호출하세요.")
        X = np.asarray(vectors, dtype=float)
        if X.ndim == 1:
            X = X[None, :]
        emb = self._reducer.transform(X)
        scaled = self._apply_scale(emb)
        return [self._to_xyz(row) for row in scaled]

    def transform_one(self, vector: Sequence[float]) -> dict:
        return self.transform([vector])[0]

    # ── 내부: reducer 선택 ─────────────────────────────────────────────
    def _make_reducer(self, n_samples: int, n_features: int):
        want = self.backend
        if want in ("auto", "umap"):
            try:
                import umap  # type: ignore
                # n_neighbors는 표본 수보다 작아야 함
                nn = max(2, min(self.n_neighbors, n_samples - 1))
                reducer = umap.UMAP(n_components=self.n_components, n_neighbors=nn,
                                    min_dist=self.min_dist, init="random", random_state=self.seed)
                return reducer, "umap"
            except Exception as e:
                if want == "umap":
                    raise
                print(f"[flavor.embedder] umap 미사용({e}) → PCA 폴백")
        # PCA 폴백
        from sklearn.decomposition import PCA
        k = max(1, min(self.n_components, n_samples, n_features))
        return PCA(n_components=k, random_state=self.seed), "pca"

    # ── 내부: 스케일링 ─────────────────────────────────────────────────
    def _fit_scale(self, emb) -> None:
        import numpy as np
        emb = np.asarray(emb, dtype=float)
        lo = emb.min(axis=0)
        hi = emb.max(axis=0)
        self._scale_center = (lo + hi) / 2.0
        if self.scaling == "isotropic":
            # 중심에서 가장 먼 좌표가 정육면체 면에 닿도록 단일 배율(거리 보존)
            span = float(np.abs(emb - self._scale_center).max())
            self._scale_factor = (self.cube / span) if span > 1e-9 else 0.0
        elif self.scaling == "anisotropic":
            half = (hi - lo) / 2.0
            half[half < 1e-9] = 1.0
            self._scale_factor = self.cube / half   # 축별 배율
        else:
            raise ValueError(f"unknown scaling: {self.scaling}")

    def _apply_scale(self, emb):
        import numpy as np
        emb = np.asarray(emb, dtype=float)
        # 축 수가 모자라면(PCA k<3) 0으로 패딩
        if emb.shape[1] < self.n_components:
            pad = np.zeros((emb.shape[0], self.n_components - emb.shape[1]))
            emb = np.hstack([emb, pad])
        centered = emb - self._scale_center
        scaled = centered * self._scale_factor
        return np.clip(scaled, -self.cube, self.cube)

    def _to_xyz(self, row) -> dict:
        keys = ("x", "y", "z")
        return {keys[i]: round(float(row[i]), 3) for i in range(min(3, len(row)))}

    # ── 영속화 ─────────────────────────────────────────────────────────
    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @classmethod
    def load(cls, path: str) -> "FlavorEmbedder":
        with open(path, "rb") as f:
            obj = pickle.load(f)
        if not isinstance(obj, cls):
            raise TypeError("저장된 객체가 FlavorEmbedder가 아닙니다.")
        return obj
