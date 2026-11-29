"""상품 상세 API.

- 정상 등록 상품(is_active)만 공개한다. 비활성 상품은 404이지만, 로그인한 사용자가 보관함에 담았거나
  리뷰를 쓴 상품이면 본인에게는 보여준다(보관함·내 리뷰에서 눌렀을 때 404가 나지 않게).
- 향미 점수(/flavor)와 비슷한 술(/recommendations)은 각자의 API로 따로 받는다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from ..auth.models import User
from ..database import get_db
from ..dogam.countries import COUNTRIES, iso_for
from ..personal.models import UserProduct
from ..personal.router import optional_user
from ..reviews.models import ProductReview
from .models import CatalogProduct
from .image_proxy import image_response, proxy_path

router = APIRouter(prefix="/v1", tags=["products"])


class OriginOut(BaseModel):
    country: str = Field(description="상품 데이터의 국가 표기(예: 스코틀랜드)")
    iso: Optional[str] = Field(description="지구본 ISO 숫자 코드. 모르는 국가면 null")
    name_ko: Optional[str] = Field(description="도감 국가 이름(스코틀랜드 → 영국)")
    name_en: Optional[str]
    region: str


class MyProductStateOut(BaseModel):
    is_favorite: bool
    tasted_at: Optional[datetime]
    has_review: bool = Field(description="이 상품에 내 리뷰가 있음")


class ProductDetailOut(BaseModel):
    id: str
    name: str
    name_orig: Optional[str] = Field(description="원문 이름(있으면)")
    brand: str
    category: str
    variety: str = Field(description="세부 종류(예: 재패니즈 위스키, 로제, 아메리칸 IPA)")
    style: str = Field(description="원문 스타일 표기")
    vintage: Optional[int]
    abv: Optional[float]
    abv_estimated: bool = Field(description="도수가 추정값")
    origin: OriginOut
    description: str
    attributes: dict[str, Any] = Field(description="주종별 추가 정보(숙성 연수, 캐스크, 생산자 등). 키는 주종마다 다름")
    image_url: Optional[str]
    image_proxy_url: Optional[str] = Field(description="활성화된 경우 서버가 제공하는 이미지 경로. null이면 원본 또는 placeholder 사용")
    source: str = Field(description="데이터 출처")
    is_active: bool
    me: Optional[MyProductStateOut] = Field(description="로그인 시 내 관심·마셔 봄·리뷰 여부")


def _my_state(db: Session, user: User, product_id: str) -> MyProductStateOut:
    row = db.get(UserProduct, (user.id, product_id))
    has_review = db.scalar(select(exists().where(ProductReview.user_id == user.id,
                                                 ProductReview.product_id == product_id)))
    return MyProductStateOut(is_favorite=bool(row and row.is_favorite), tasted_at=row.tasted_at if row else None,
                             has_review=bool(has_review))


@router.get("/products/{product_id}/image", response_class=Response)
def get_product_image(product_id: str, db: Session = Depends(get_db)):
    """검증된 외부 이미지 출처만 서버에서 가져온다(옵트인)."""
    return image_response(db, product_id)


@router.get("/products/{product_id}", response_model=ProductDetailOut)
def get_product(product_id: str, user: Optional[User] = Depends(optional_user), db: Session = Depends(get_db)):
    """상품 상세(상세 화면의 원산지·소개). 로그인하면 내 상태도 함께 준다."""
    product = db.get(CatalogProduct, product_id)
    me = _my_state(db, user, product_id) if (product is not None and user is not None) else None
    visible = product is not None and (product.is_active or (me is not None and (
        me.is_favorite or me.tasted_at is not None or me.has_review)))
    if not visible:
        raise HTTPException(status_code=404, detail={"code": "product_not_found"})
    iso = iso_for(product.country)
    country = COUNTRIES.get(iso) if iso else None
    return ProductDetailOut(
        id=product.id, name=product.name, name_orig=product.name_orig, brand=product.brand or "",
        category=product.category, variety=product.variety or "", style=product.style_orig or "",
        vintage=product.vintage, abv=None if product.abv is None else float(product.abv),
        abv_estimated=bool(product.abv_estimated),
        origin=OriginOut(country=product.country or "", iso=iso, name_ko=country.name_ko if country else None,
                         name_en=country.name_en if country else None, region=product.region or ""),
        description=product.description or "", attributes=product.attributes or {},
        image_url=product.image_url, image_proxy_url=proxy_path(product), source=product.source, is_active=product.is_active, me=me)
