from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth.models import User
from ..database import get_db
from ..products.image_proxy import proxy_path
from ..personal.router import optional_user
from . import service

router = APIRouter(prefix="/v1/dogam", tags=["dogam"])

Category = Literal["위스키", "와인", "맥주", "사케"]


def _raise(exc: service.DogamError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code})


class CountryOut(BaseModel):
    iso: str = Field(description="ISO 3166-1 숫자 코드(지구본 world-atlas id)")
    code: str = Field(description="ISO 3166-1 alpha-2")
    name_ko: str
    name_en: str
    total: int = Field(description="정상 등록 상품 수")
    categories: dict[str, int] = Field(description="주종별 상품 수")
    tasted: Optional[int] = Field(default=None, description="내가 마셔 본 상품 수(로그인 시)")
    tasted_categories: Optional[dict[str, int]] = Field(default=None, description="주종별 마셔 본 수(로그인 시)")


class DogamCountriesOut(BaseModel):
    country_count: int
    product_total: int
    tasted_country_count: Optional[int] = Field(default=None, description="한 병이라도 마셔 본 국가 수(로그인 시)")
    countries: list[CountryOut]


class DogamProductOut(BaseModel):
    id: str
    name: str
    brand: str
    category: str
    region: str
    abv: Optional[float]
    image_url: Optional[str]
    image_proxy_url: Optional[str] = None


class DogamItemOut(BaseModel):
    product: DogamProductOut
    is_favorite: Optional[bool] = Field(description="로그인 시에만 값이 있음")
    tasted_at: Optional[datetime] = Field(description="로그인하고 마셔 봤을 때만 값이 있음")


class DogamProductPageOut(BaseModel):
    country: CountryOut
    items: list[DogamItemOut]
    next_cursor: Optional[str]


def country_out(stat: service.CountryStat) -> CountryOut:
    c = stat.country
    return CountryOut(iso=c.iso, code=c.code, name_ko=c.name_ko, name_en=c.name_en, total=stat.total,
                      categories=stat.categories, tasted=stat.tasted, tasted_categories=stat.tasted_categories)


@router.get("/countries", response_model=DogamCountriesOut)
def list_countries(user: Optional[User] = Depends(optional_user), db: Session = Depends(get_db)):
    """지구본 도감: 국가별 상품 수(많은 순). 로그인하면 마셔 본 수도 준다."""
    stats = service.country_stats(db, user)
    return DogamCountriesOut(
        country_count=len(stats),
        product_total=sum(s.total for s in stats),
        tasted_country_count=None if user is None else sum(1 for s in stats if s.tasted),
        countries=[country_out(s) for s in stats])


@router.get("/countries/{iso}/products", response_model=DogamProductPageOut)
def list_country_products(iso: str, category: Optional[Category] = Query(default=None),
                          q: Optional[str] = Query(default=None, max_length=100, description="상품명·지역명 부분 일치 검색"),
                          tasted_only: bool = Query(default=False, description="마셔 본 상품만(로그인 필요)"),
                          limit: int = Query(default=20, ge=1, le=50),
                          cursor: Optional[str] = Query(default=None, max_length=400),
                          user: Optional[User] = Depends(optional_user), db: Session = Depends(get_db)):
    """국가별 상품 목록(이름순, 상품명·지역명 부분 검색 지원)."""
    try:
        stat, items, next_cursor = service.country_products(db, user, iso, category, tasted_only, limit, cursor, q=q)
    except service.DogamError as exc:
        _raise(exc)
    return DogamProductPageOut(
        country=country_out(stat),
        items=[DogamItemOut(
            product=DogamProductOut(id=item.product.id, name=item.product.name, brand=item.product.brand or "",
                                    category=item.product.category, region=item.product.region or "",
                                    abv=None if item.product.abv is None else float(item.product.abv),
                                    image_url=item.product.image_url, image_proxy_url=proxy_path(item.product)),
            is_favorite=item.is_favorite, tasted_at=item.tasted_at) for item in items],
        next_cursor=next_cursor)
