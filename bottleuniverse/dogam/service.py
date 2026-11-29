"""도감: 국가별 상품 수 요약과 국가별 상품 목록.

- 국가는 지구본 ISO 숫자 코드 단위로 묶는다(countries.py). 국가를 알 수 없는 상품은 도감에 없다.
- 정상 등록 상품(is_active)만 센다. 로그인하면 내가 마셔 본 상품 수와 각 상품의 내 상태를 함께 준다.
- 전체 요약은 상품 데이터가 자주 바뀌지 않으므로 프로세스 안에서 CATALOG_TTL초 캐시한다.
"""
from __future__ import annotations

import base64
import binascii
import json
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..auth.models import User
from ..personal.models import UserProduct
from ..products.models import CatalogProduct
from .countries import COUNTRIES, Country, iso_for

CATALOG_TTL = 300.0


class DogamError(RuntimeError):
    def __init__(self, code: str, status_code: int):
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass
class CountryStat:
    country: Country
    raw_values: list[str] = field(default_factory=list)
    total: int = 0
    categories: dict[str, int] = field(default_factory=dict)
    tasted: Optional[int] = None
    tasted_categories: Optional[dict[str, int]] = None


_cache_lock = threading.Lock()
_cache: dict[str, object] = {"at": 0.0, "rows": None}


def clear_cache() -> None:
    with _cache_lock:
        _cache.update(at=0.0, rows=None)


def _catalog_rows(db: Session) -> list[tuple[str, str, int]]:
    with _cache_lock:
        rows, at = _cache["rows"], _cache["at"]
        if rows is not None and time.monotonic() - at < CATALOG_TTL:
            return rows  # type: ignore[return-value]
    rows = [(country, category, int(count)) for country, category, count in db.execute(
        select(CatalogProduct.country, CatalogProduct.category, func.count())
        .where(CatalogProduct.is_active.is_(True), CatalogProduct.country != "")
        .group_by(CatalogProduct.country, CatalogProduct.category)).all()]
    with _cache_lock:
        _cache.update(at=time.monotonic(), rows=rows)
    return rows


def country_stats(db: Session, user: Optional[User]) -> list[CountryStat]:
    stats: dict[str, CountryStat] = {}
    for raw, category, count in _catalog_rows(db):
        iso = iso_for(raw)
        if iso is None:
            continue
        stat = stats.setdefault(iso, CountryStat(COUNTRIES[iso]))
        if raw not in stat.raw_values:
            stat.raw_values.append(raw)
        stat.total += count
        stat.categories[category] = stat.categories.get(category, 0) + count
    if user is not None:
        for stat in stats.values():
            stat.tasted, stat.tasted_categories = 0, {}
        mine = db.execute(
            select(CatalogProduct.country, CatalogProduct.category, func.count())
            .join(UserProduct, UserProduct.product_id == CatalogProduct.id)
            .where(UserProduct.user_id == user.id, UserProduct.tasted_at.is_not(None),
                   CatalogProduct.is_active.is_(True))
            .group_by(CatalogProduct.country, CatalogProduct.category)).all()
        for raw, category, count in mine:
            stat = stats.get(iso_for(raw) or "")
            if stat is not None:
                stat.tasted += int(count)
                stat.tasted_categories[category] = stat.tasted_categories.get(category, 0) + int(count)
    return sorted(stats.values(), key=lambda s: (-s.total, s.country.iso))


def country_stat(db: Session, user: Optional[User], iso: str) -> CountryStat:
    for stat in country_stats(db, user):
        if stat.country.iso == iso:
            return stat
    raise DogamError("country_not_found", 404)


# ── 국가별 상품 목록: 이름순, 커서 = (이름, ID) ─────────────────────────
def encode_cursor(name: str, product_id: str) -> str:
    raw = json.dumps([name, product_id], ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str]:
    try:
        name, product_id = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode())
        if not isinstance(name, str) or not isinstance(product_id, str):
            raise ValueError("bad cursor")
        return name, product_id
    except (binascii.Error, UnicodeDecodeError, ValueError, TypeError) as exc:
        raise DogamError("invalid_cursor", 400) from exc


@dataclass
class DogamItem:
    product: CatalogProduct
    is_favorite: Optional[bool]
    tasted_at: Optional[object]


def country_products(db: Session, user: Optional[User], iso: str, category: Optional[str], tasted_only: bool,
                     limit: int, cursor: Optional[str], q: Optional[str] = None) -> tuple[CountryStat, list[DogamItem], Optional[str]]:
    stat = country_stat(db, user, iso)
    if tasted_only and user is None:
        raise DogamError("missing_access_token", 401)
    conditions = [CatalogProduct.is_active.is_(True), CatalogProduct.country.in_(stat.raw_values)]
    if category:
        conditions.append(CatalogProduct.category == category)
    # SQL LIKE 와일드카드를 일반 문자로 취급해 입력값이 필터를 넓히지 않도록 한다.
    search = (q or "").strip()
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        conditions.append(or_(
            CatalogProduct.name.ilike(pattern, escape="\\"),
            CatalogProduct.region.ilike(pattern, escape="\\"),
        ))
    if cursor:
        name, product_id = decode_cursor(cursor)
        conditions.append(or_(CatalogProduct.name > name,
                              and_(CatalogProduct.name == name, CatalogProduct.id > product_id)))
    if user is None:
        query = select(CatalogProduct)
    else:
        query = (select(CatalogProduct, UserProduct.is_favorite, UserProduct.tasted_at)
                 .outerjoin(UserProduct, and_(UserProduct.product_id == CatalogProduct.id,
                                              UserProduct.user_id == user.id)))
        if tasted_only:
            conditions.append(UserProduct.tasted_at.is_not(None))
    query = query.where(*conditions)
    rows = db.execute(query.order_by(CatalogProduct.name, CatalogProduct.id).limit(limit + 1)).all()
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1][0]
        next_cursor = encode_cursor(last.name, last.id)
    if user is None:
        items = [DogamItem(row[0], None, None) for row in rows]
    else:
        items = [DogamItem(row[0], bool(row[1]) if row[1] is not None else False, row[2]) for row in rows]
    return stat, items, next_cursor
