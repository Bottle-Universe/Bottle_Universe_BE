"""HTTP API — 프론트 연동용. FastAPI.

엔드포인트 (MVP: 라벨 스캔 → 데이터 탐색):
  GET  /health           서버·인덱스 상태
  POST /lookup           추출 JSON → 조회 결과
  POST /scan             이미지 업로드(+힌트) → 추출 → 조회 결과
  POST /scan_base64      base64 이미지 → 추출 → 조회 결과
  (두 스캔은 로그인 토큰이 있으면 결과를 스캔 이력에 저장하고 scan_id를 함께 돌려준다)

API는 PostgreSQL 상품 저장소를 조회하며 CSV/전체 메모리 인덱스를 로드하지 않는다.
실행:  uvicorn bottleuniverse.api:app --reload
문서:  http://localhost:8000/docs
"""
from __future__ import annotations
import base64 as _base64
import binascii
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .models import LabelExtraction
from .products.repository import ProductRepository
from .products.service import DatabaseLookupService
from .extractor import default_extractor
from .enricher import default_enricher
from .flavor import default_flavor_service
from .auth.router import router as auth_router
from .reviews.router import router as review_router
from .recommend.router import router as recommend_router
from .personal.router import optional_user, router as personal_router, save_scan
from .dogam.router import router as dogam_router
from .products.router import router as product_router
from .auth.models import User
from .database import get_db
from .auth.config import get_auth_settings
from .errors import ERROR_RESPONSES, register_error_handlers

state: dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ANTHROPIC_API_KEY 있으면 Claude Vision/웹서치, 없으면 Stub/폴백 비활성
    enricher = default_enricher()
    # 향미 우주 서비스 — 저장된 좌표계 있으면 로드(없으면 build 유도)
    flavor = default_flavor_service()
    state["flavor"] = flavor
    # No CSV, catalog rows or in-memory search index are loaded at API startup.
    state["service"] = DatabaseLookupService(ProductRepository(), enricher=enricher, flavor=flavor)
    state["extractor"] = default_extractor()
    state["enricher"] = enricher
    yield
    state.clear()


app = FastAPI(title="바틀 유니버스 API", version="0.2.0", lifespan=lifespan, responses=ERROR_RESPONSES)
cors_origins = tuple(get_auth_settings().allowed_cors_origins())
register_error_handlers(app, cors_origins=cors_origins)
app.include_router(auth_router)
app.include_router(review_router)
app.include_router(recommend_router)
app.include_router(personal_router)
app.include_router(dogam_router)
app.include_router(product_router)

# 프론트(로컬 개발 서버 등)에서 호출 가능하도록 CORS 허용
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


# ── 요청/응답 스키마 ─────────────────────────────────────────────────────
class ExtractionIn(BaseModel):
    producer: Optional[str] = None
    brand: Optional[str] = None
    expression: Optional[str] = None
    age: Optional[str] = None
    abv: Optional[float] = None
    cask: Optional[str] = None
    vintage: Optional[str] = None
    category: Optional[str] = None
    country: Optional[str] = None


class ScanB64In(BaseModel):
    """프론트(Expo)가 이미 가진 base64 이미지를 그대로 받는 스캔 입력.

    expo-camera/image-picker가 만드는 base64는 순수 바이트 base64이거나
    'data:image/...;base64,' 프리픽스가 붙을 수 있어 둘 다 허용한다.
    """
    image_base64: str
    mime: Optional[str] = None


class FlavorVectorizeIn(BaseModel):
    """리뷰 텍스트 → 15차원 향미 벡터."""
    text: str
    category: Optional[str] = None      # 위스키/와인/맥주/사케 (결측 채움용)


class FlavorPositionIn(BaseModel):
    """리뷰 또는 이미 뽑은 점수 → 3D 향미 우주 좌표. 좌표계 학습(fit) 필요."""
    text: Optional[str] = None
    scores: Optional[dict] = None       # {axis: 0~10|null} — text 대신 직접 전달 가능
    category: Optional[str] = None


def lookup_service() -> DatabaseLookupService:
    svc = state.get("service")
    try:
        ready = svc is not None and svc.size > 0
    except SQLAlchemyError:
        ready = False
    if not ready:
        raise HTTPException(status_code=503, detail={"code": "catalog_unavailable"})
    return svc


@app.get("/health")
def health():
    svc = state.get("service")
    try:
        count = svc.size if svc else 0
        catalog_error = None if count else "catalog_empty"
    except SQLAlchemyError:
        count, catalog_error = 0, "catalog_unavailable"
    enr = state.get("enricher")
    flv = state.get("flavor")
    return {"status": "ok" if count else "degraded",
            "dataset_size": count,
            "auth": "ready",
            "dataset_error": catalog_error,
            "extractor": state.get("extractor").name if state.get("extractor") else None,
            "enricher": enr.name if enr else None,
            "flavor": {"vectorizer": flv.vectorizer.name if flv else None,
                       **(flv.embedder.info if flv else {})} if flv else None}


@app.post("/lookup")
def lookup(body: ExtractionIn):
    """이미 추출된 라벨 정보로 데이터셋 조회."""
    svc = lookup_service()
    ex = LabelExtraction.from_dict(body.model_dump(exclude_none=True))
    return svc.lookup(ex)


@app.post("/scan")
async def scan(
    image: Optional[UploadFile] = File(default=None),
    # 개발/데모용 힌트(실제 비전 모델 붙기 전 계약 검증). multipart form 필드.
    producer: Optional[str] = Form(default=None),
    expression: Optional[str] = Form(default=None),
    age: Optional[str] = Form(default=None),
    abv: Optional[float] = Form(default=None),
    cask: Optional[str] = Form(default=None),
    vintage: Optional[str] = Form(default=None),
    user: Optional[User] = Depends(optional_user),
    db: Session = Depends(get_db),
):
    """라벨 이미지 → (익스트랙터) → 조회 결과.

    지금은 StubExtractor라 hint 폼 필드를 추출 결과로 사용한다.
    실제 배포 시 이 자리에 VisionLLMExtractor를 꽂으면 image_bytes를 읽는다.
    """
    svc = lookup_service()
    extractor = state["extractor"]
    img = await image.read() if image is not None else None
    hint = {"producer": producer, "expression": expression, "age": age,
            "abv": abv, "cask": cask, "vintage": vintage}
    hint = {k: v for k, v in hint.items() if v is not None}
    ex = extractor.extract(image_bytes=img, hint=hint)
    result = svc.lookup(ex)
    return {"extraction": ex.__dict__, "result": result, "scan_id": save_scan(db, user, ex.__dict__, result)}


@app.post("/scan_base64")
def scan_base64(body: ScanB64In, user: Optional[User] = Depends(optional_user), db: Session = Depends(get_db)):
    """라벨 base64 이미지 → (익스트랙터) → 조회 결과.

    /scan 과 동일하지만 multipart 대신 JSON(base64)을 받는다 — RN/Expo는
    카메라 결과를 base64로 들고 있어 이 경로가 프론트에 가장 잘 맞는다.
    반환 형태는 /scan 과 동일: {extraction, result, scan_id}.
    """
    svc = lookup_service()
    extractor = state["extractor"]
    raw = (body.image_base64 or "").strip()
    if raw.startswith("data:") and "," in raw:  # data URL 프리픽스 제거
        raw = raw.split(",", 1)[1]
    try:
        img = _base64.b64decode(raw) if raw else None
    except (binascii.Error, ValueError):
        img = None
    ex = extractor.extract(image_bytes=img, hint=None)
    result = svc.lookup(ex)
    return {"extraction": ex.__dict__, "result": result, "scan_id": save_scan(db, user, ex.__dict__, result)}


# ── 향미 우주 (리뷰 → 15차원 → 3D 좌표) ─────────────────────────────────
@app.post("/flavor/vectorize")
def flavor_vectorize(body: FlavorVectorizeIn):
    """리뷰 텍스트 → 15차원 향미 벡터(결측은 null). 좌표계 학습과 무관하게 동작."""
    flv = state["flavor"]
    fv = flv.vectorize(body.text, body.category)
    return fv.to_public()


@app.post("/flavor/position")
def flavor_position(body: FlavorPositionIn):
    """리뷰 또는 점수 → 3D 향미 우주 좌표 {x,y,z}. 좌표계(fit)가 있어야 한다.

    좌표계가 아직 없으면 409로 안내(build 필요). text/scores 중 하나는 필수.
    """
    flv = state["flavor"]
    if not flv.embedder.is_fitted:
        raise HTTPException(status_code=409, detail={"code": "flavor_space_not_built"})
    if not (body.text or body.scores):
        raise HTTPException(status_code=400, detail={"code": "text_or_scores_required"})
    return flv.position(text=body.text, scores=body.scores, category=body.category)
