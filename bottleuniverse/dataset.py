"""데이터 로딩 — 통합(한글 컬럼) / Gold(영문) 스키마 자동 감지 + 카테고리 필터."""
from __future__ import annotations
import csv
import json

from .config import ALLOWED_CATEGORIES
from .adapters import derive_attrs
from .models import Product


def load_products(path: str, category: str | None = "all",
                  limit: int | None = None) -> list[Product]:
    csv.field_size_limit(10 ** 7)
    all_cats = category in (None, "", "all", "ALL", "전체")
    out: list[Product] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        integrated = "이름" in (r.fieldnames or [])
        for row in r:
            if integrated:
                cat = row.get("카테고리", "")
                if all_cats:
                    if cat not in ALLOWED_CATEGORIES:   # 증류주 등 제외
                        continue
                elif cat != category:
                    continue
                name = row.get("이름", "")
                variety, region = row.get("주종", ""), row.get("원산지_지역", "")
                attrs = derive_attrs(cat, name, row.get("설명", ""), variety, region)
                attrs["abv"] = float(row["도수"]) if row.get("도수") else None
                out.append(Product(
                    id=row.get("id", ""), name=name, brand=attrs.get("producer", ""),
                    category=cat, variety=variety, abv=attrs["abv"],
                    country=row.get("원산지_국가", ""), region=region,
                    description=row.get("설명", "") or row.get("리뷰", ""),
                    attributes=attrs, source=row.get("출처", "")))
            else:  # Gold 스키마
                try:
                    attrs = json.loads(row.get("attributes") or "{}")
                except Exception:
                    attrs = {}
                out.append(Product(
                    id=row.get("id", ""), name=row.get("name", ""),
                    brand=row.get("brand", ""), category=row.get("category", ""),
                    variety=row.get("variety", ""),
                    abv=float(row["abv"]) if row.get("abv") else None,
                    country=row.get("country", ""), region=row.get("region", ""),
                    description=row.get("description", ""), attributes=attrs,
                    source=row.get("source", "gold")))
            if limit and len(out) >= limit:
                break
    return out
