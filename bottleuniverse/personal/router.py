from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..auth.config import AuthSettings, get_auth_settings
from ..auth.models import User
from ..auth.router import bearer, current_user
from ..database import get_db
from ..products.models import CatalogProduct
from ..products.image_proxy import proxy_path
from ..reviews.config import ReviewSettings, get_review_settings
from . import service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/users/me", tags=["personal"])

Limit = Query(default=20, ge=1, le=50)
Cursor = Query(default=None, max_length=200)


def optional_user(credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
                  db: Session = Depends(get_db),
                  settings: AuthSettings = Depends(get_auth_settings)) -> Optional[User]:
    """토큰이 없으면 익명(None). 토큰을 보냈는데 잘못됐으면 current_user와 같은 401/403."""
    if credentials is None:
        return None
    return current_user(credentials, db, settings)


def _raise(exc: service.PersonalError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})


# ── 스키마 ───────────────────────────────────────────────────────────────
class PersonalProductOut(BaseModel):
    id: str
    name: str
    brand: str
    category: str
    country: str
    region: str
    abv: Optional[float]
    image_url: Optional[str]
    image_proxy_url: Optional[str] = None
    is_active: bool


class CollectionStateOut(BaseModel):
    product_id: str
    is_favorite: bool
    tasted: bool
    tasted_at: Optional[datetime]
    updated_at: Optional[datetime] = Field(description="보관함에 없으면 null")


class CollectionItemOut(BaseModel):
    product: PersonalProductOut
    is_favorite: bool
    tasted_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class CollectionPageOut(BaseModel):
    items: list[CollectionItemOut]
    next_cursor: Optional[str]


class CountOut(BaseModel):
    value: str
    count: int


class CollectionSummaryOut(BaseModel):
    tasted_count: int
    favorite_count: int
    categories: list[CountOut] = Field(description="마셔 본 상품의 주종 분포")
    countries: list[CountOut] = Field(description="마셔 본 상품의 국가 분포(상품 데이터의 국가명)")
    average_abv: Optional[float] = Field(description="마셔 본 상품 중 도수가 있는 상품의 평균")


class TastedIn(BaseModel):
    tasted_at: Optional[AwareDatetime] = Field(default=None, description="생략하면 현재 시각. 시간대 필수")


class TastedBatchItemIn(BaseModel):
    product_id: str = Field(min_length=1, max_length=200)
    tasted_at: Optional[AwareDatetime] = Field(default=None, description="생략하면 현재 시각")


class TastedBatchIn(BaseModel):
    items: list[TastedBatchItemIn] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def reject_duplicate_products(self):
        ids = [item.product_id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate product_id in batch")
        return self


class TastedBatchOut(BaseModel):
    items: list[CollectionStateOut]


class ScanCandidateOut(BaseModel):
    product_id: str
    score: Optional[float]


class ScanOut(BaseModel):
    id: uuid.UUID
    result_status: str
    matched_product: Optional[PersonalProductOut]
    extraction: dict
    candidates: list[ScanCandidateOut]
    match_score: Optional[float]
    extraction_confidence: Optional[float]
    created_at: datetime


class ScanPageOut(BaseModel):
    items: list[ScanOut]
    next_cursor: Optional[str]


def product_out(product: CatalogProduct) -> PersonalProductOut:
    return PersonalProductOut(id=product.id, name=product.name, brand=product.brand or "",
                              category=product.category, country=product.country or "", region=product.region or "",
                              abv=None if product.abv is None else float(product.abv), image_url=product.image_url,
                              image_proxy_url=proxy_path(product),
                              is_active=product.is_active)


def state_out(state: service.CollectionState) -> CollectionStateOut:
    return CollectionStateOut(product_id=state.product_id, is_favorite=state.is_favorite,
                              tasted=state.tasted_at is not None, tasted_at=state.tasted_at,
                              updated_at=state.updated_at)


# ── 보관함 ───────────────────────────────────────────────────────────────
@router.get("/products", response_model=CollectionPageOut)
def list_my_products(filter: Literal["all", "favorite", "tasted"] = Query(default="all"), limit: int = Limit,
                     cursor: Optional[str] = Cursor, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """내 보관함. tasted는 마신 시각 최신순, all·favorite는 최근 변경순."""
    try:
        rows, next_cursor = service.list_collection(db, user, filter, limit, cursor)
    except service.PersonalError as exc:
        _raise(exc)
    items = [CollectionItemOut(product=product_out(product), is_favorite=row.is_favorite, tasted_at=row.tasted_at,
                               created_at=row.created_at, updated_at=row.updated_at) for row, product in rows]
    return CollectionPageOut(items=items, next_cursor=next_cursor)


@router.get("/products/summary", response_model=CollectionSummaryOut)
def my_products_summary(user: User = Depends(current_user), db: Session = Depends(get_db)):
    summary = service.collection_summary(db, user)
    return CollectionSummaryOut(
        tasted_count=summary.tasted_count, favorite_count=summary.favorite_count,
        categories=[CountOut(value=v, count=c) for v, c in summary.categories],
        countries=[CountOut(value=v, count=c) for v, c in summary.countries],
        average_abv=summary.average_abv)


@router.get("/products/{product_id}", response_model=CollectionStateOut)
def my_product_state(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """상세 화면용: 이 상품을 관심 표시했는지, 마셔 봤는지."""
    try:
        return state_out(service.get_state(db, user, product_id))
    except service.PersonalError as exc:
        _raise(exc)


@router.put("/products/{product_id}/favorite", response_model=CollectionStateOut)
def put_favorite(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return state_out(service.set_favorite(db, user, product_id))
    except service.PersonalError as exc:
        _raise(exc)


@router.delete("/products/{product_id}/favorite", response_model=CollectionStateOut)
def delete_favorite(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return state_out(service.clear_favorite(db, user, product_id))


@router.post("/products/tasted:batch", response_model=TastedBatchOut)
def put_tasted_batch(body: TastedBatchIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """기기의 여러 시음 기록을 한 번에 동기화한다. 실패 시 전체 미적용."""
    try:
        states = service.set_tasted_batch(db, user, [(item.product_id, item.tasted_at) for item in body.items])
    except service.PersonalError as exc:
        _raise(exc)
    return TastedBatchOut(items=[state_out(state) for state in states])


@router.put("/products/{product_id}/tasted", response_model=CollectionStateOut)
def put_tasted(product_id: str, body: Optional[TastedIn] = Body(default=None), user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    """마셔 봄 기록. 이미 있으면 마신 시각을 바꾼다."""
    try:
        return state_out(service.set_tasted(db, user, product_id, body.tasted_at if body else None))
    except service.PersonalError as exc:
        _raise(exc)


@router.delete("/products/{product_id}/tasted", response_model=CollectionStateOut)
def delete_tasted(product_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return state_out(service.clear_tasted(db, user, product_id))


# ── 취향 리포트 ───────────────────────────────────────────────────────────
class TasteAxisOut(BaseModel):
    axis: str
    label: str
    average: float = Field(description="마셔 본 상품들의 원래 점수 평균(0~10)")
    position: float = Field(description="같은 주종 안 상대 위치 평균(0~1)")
    level: str = Field(description="높음 / 보통 / 낮음 (같은 주종 기준)")
    product_count: int = Field(description="이 항목 점수가 있는 마셔 본 상품 수")


class TasteCountryOut(BaseModel):
    iso: Optional[str] = Field(description="지구본 ISO 숫자 코드. 모르는 국가면 null")
    name: str
    count: int


class TasteRecentOut(BaseModel):
    product: PersonalProductOut
    tasted_at: datetime


class TasteReportOut(BaseModel):
    tasted_count: int
    flavor_product_count: int = Field(description="마셔 본 상품 중 향미 점수가 있는 상품 수")
    enough_data: bool = Field(description="향미 점수가 있는 상품이 3개 이상이면 true. false면 axes·top_axes가 비어 있음")
    axes: list[TasteAxisOut] = Field(description="점수가 있는 항목만, 15개 항목 고정 순서")
    top_axes: list[TasteAxisOut] = Field(description="두드러진 맛 항목 최대 3개(탄닌·탄산·알코올 제외)")
    summary_text: Optional[str]
    trend_text: Optional[str] = Field(description="향미 점수가 있는 상품이 6개 이상일 때 앞·뒤 절반 비교")
    earlier_top_axes: list[str]
    recent_top_axes: list[str]
    categories: list[CountOut]
    countries: list[TasteCountryOut]
    average_abv: Optional[float]
    recent: list[TasteRecentOut] = Field(description="최근 마신 상품 최대 5개")


def axis_out(stat: service.AxisStat) -> TasteAxisOut:
    return TasteAxisOut(axis=stat.axis, label=stat.label, average=stat.average, position=stat.position,
                        level=stat.level, product_count=stat.product_count)


@router.get("/taste-report", response_model=TasteReportOut)
def my_taste_report(user: User = Depends(current_user), db: Session = Depends(get_db),
                    settings: ReviewSettings = Depends(get_review_settings)):
    """마셔 본 기록으로 만든 취향 리포트. 향미 강도는 '마신 술의 특징'이며 선호 점수가 아니다."""
    report = service.taste_report(db, user, settings.recommend_min_category_samples)
    return TasteReportOut(
        tasted_count=report.tasted_count, flavor_product_count=report.flavor_product_count,
        enough_data=report.enough_data, axes=[axis_out(s) for s in report.axes],
        top_axes=[axis_out(s) for s in report.top_axes], summary_text=report.summary_text,
        trend_text=report.trend_text, earlier_top_axes=report.earlier_top_axes,
        recent_top_axes=report.recent_top_axes,
        categories=[CountOut(value=v, count=c) for v, c in report.categories],
        countries=[TasteCountryOut(iso=iso, name=name, count=n) for iso, name, n in report.countries],
        average_abv=report.average_abv,
        recent=[TasteRecentOut(product=product_out(p), tasted_at=at) for p, at in report.recent])


# ── 스캔 이력 ─────────────────────────────────────────────────────────────
@router.get("/scans", response_model=ScanPageOut)
def list_my_scans(limit: int = Limit, cursor: Optional[str] = Cursor, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    try:
        rows, next_cursor = service.list_scans(db, user, limit, cursor)
    except service.PersonalError as exc:
        _raise(exc)
    items = [ScanOut(id=scan.id, result_status=scan.result_status,
                     matched_product=product_out(product) if product is not None else None,
                     extraction=scan.extraction or {},
                     candidates=[ScanCandidateOut(**c) for c in scan.candidates or []],
                     match_score=None if scan.match_score is None else float(scan.match_score),
                     extraction_confidence=None if scan.extraction_confidence is None
                     else float(scan.extraction_confidence),
                     created_at=scan.created_at) for scan, product in rows]
    return ScanPageOut(items=items, next_cursor=next_cursor)


@router.delete("/scans/{scan_id}", status_code=204)
def delete_my_scan(scan_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        service.delete_scan(db, user, scan_id)
    except service.PersonalError as exc:
        _raise(exc)
    return Response(status_code=204)


def save_scan(db: Session, user: Optional[User], extraction: dict, result: dict) -> Optional[uuid.UUID]:
    """스캔 응답에 붙일 이력 ID. 익명이면 저장하지 않는다. 저장 실패가 스캔 응답을 깨지 않는다."""
    if user is None:
        return None
    try:
        return service.record_scan(db, user, extraction, result)
    except (SQLAlchemyError, ValueError):
        db.rollback()
        logger.exception("scan history not saved")
        return None
