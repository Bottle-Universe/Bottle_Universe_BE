from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..auth.config import AuthSettings, get_auth_settings
from ..auth.models import User
from ..auth.router import bearer, current_user
from ..database import get_db
from ..products.models import CatalogProduct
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
