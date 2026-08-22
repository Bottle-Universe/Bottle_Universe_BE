"""설정값: 임계값, 검색 파라미터, 경로. 환경변수로 오버라이드 가능."""
from __future__ import annotations
import os
from pathlib import Path

# ── 판정 임계값 (실 라벨 골드셋으로 튜닝 대상) ──────────────────────────
THETA_HIGH = float(os.getenv("BOTTLE_THETA_HIGH", "0.62"))  # ≥ : HIT
THETA_LOW = float(os.getenv("BOTTLE_THETA_LOW", "0.38"))    # 밴드: 후보3 폴백 / < : MISS

# ── 검색 스케일 파라미터 ────────────────────────────────────────────────
CAND_LIMIT = int(os.getenv("BOTTLE_CAND_LIMIT", "600"))     # 정밀 스코어링 최대 후보
MAX_DF = int(os.getenv("BOTTLE_MAX_DF", "8000"))            # 이보다 흔한 토큰은 후보생성 제외

# ── 미등록 처리 ─────────────────────────────────────────────────────────
CONF_MIN = float(os.getenv("BOTTLE_CONF_MIN", "0.5"))       # 추출 신뢰도 하한(미만이면 재촬영/후보)
ENRICH_MODEL = os.getenv("BOTTLE_ENRICH_MODEL", "claude-sonnet-5")  # 웹서치 폴백 모델

# ── 데이터 ──────────────────────────────────────────────────────────────
ALLOWED_CATEGORIES = {"위스키", "와인", "맥주", "사케"}      # 증류주 제외

_ROOT = Path(__file__).resolve().parent.parent
DATASET_PATH = os.getenv("BOTTLE_DATASET", str(_ROOT / "주류_통합_데이터셋_최종완성.csv"))
CACHE_PATH = os.getenv("BOTTLE_CACHE", str(_ROOT / "cache_bronze.csv"))
LOAD_LIMIT = int(os.getenv("BOTTLE_LIMIT", "0")) or None    # 디버깅용 로드 상한(0=무제한)

# ── 향미 우주 (리뷰 → 15차원 → 3D 좌표) ─────────────────────────────────
FLAVOR_MODEL = os.getenv("BOTTLE_FLAVOR_MODEL", "claude-haiku-4-5-20251001")  # 벡터 추출 LLM
# 조회/포지션 시 향미 벡터라이저: llm(기본·정밀·ANTHROPIC_API_KEY 있을 때) | stub(무료·키 없으면 자동 폴백)
# 'llm'이라도 키가 없으면 default_vectorizer가 Stub으로 떨어진다(extractor와 동일한 동작).
FLAVOR_VECTORIZER = os.getenv("BOTTLE_FLAVOR_VECTORIZER", "llm")
FLAVOR_FILL = os.getenv("BOTTLE_FLAVOR_FILL", "baseline")   # 결측 채움: baseline|neutral|zero
FLAVOR_DIMS = int(os.getenv("BOTTLE_FLAVOR_DIMS", "3"))     # 목표 차원(우주=3D)
FLAVOR_CUBE = float(os.getenv("BOTTLE_FLAVOR_CUBE", "4.0")) # 정육면체 경계 ±값
FLAVOR_SCALING = os.getenv("BOTTLE_FLAVOR_SCALING", "isotropic")  # isotropic|anisotropic
FLAVOR_NEIGHBORS = int(os.getenv("BOTTLE_FLAVOR_NEIGHBORS", "15"))  # UMAP n_neighbors
FLAVOR_SEED = int(os.getenv("BOTTLE_FLAVOR_SEED", "42"))    # 재현성 시드
FLAVOR_MODEL_PATH = os.getenv("BOTTLE_FLAVOR_MODEL_PATH", str(_ROOT / "flavor_embedder.pkl"))  # 학습된 좌표계
# 조회(HIT/후보) 응답에 향미 좌표를 부착할지(좌표계 fit돼 있을 때만). 0으로 끄면 /flavor/*만 사용.
FLAVOR_ON_LOOKUP = os.getenv("BOTTLE_FLAVOR_ON_LOOKUP", "1") not in ("0", "false", "False", "")
