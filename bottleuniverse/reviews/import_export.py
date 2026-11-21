"""내보낸 데이터셋(products / reviews / review_scores / product_flavor CSV)으로 상품·리뷰·향미 점수를 교체한다.

    python -m bottleuniverse.reviews.import_export --dir /path/to/export --dry-run
    python -m bottleuniverse.reviews.import_export --dir /path/to/export

한 트랜잭션에서 다음을 한다.
1. 파일 검증: 키 관계, 15개 향미 항목, 점수 0~10 정수. product_flavor.csv는 review_scores로 다시 계산해 대조한다.
2. 향미 평가·외부 리뷰를 비운다. 앱 사용자 리뷰(product_reviews)가 있으면 지우지 않고 멈춘다(--delete-user-reviews로 허용).
3. 파일에 없는 상품은 기본으로 그대로 둔다(활성 유지). 점수가 없는 상품은 추천 후보에서 자동으로 빠진다.
   --deactivate-missing을 주면 파일에 없는 상품을 비활성(is_active=false)으로 돌린다(삭제하지 않음).
4. 파일의 상품을 넣거나 갱신하고 활성화한다. 검색용 파생 컬럼도 다시 만든다.
5. 리뷰 원문을 external_reviews에, 점수를 flavor_observations에 넣는다.
   - expert_review(평론가 노트, 상품 설명 성격) → product_ai. 사용자 리뷰 수에 세지 않는다.
   - user_review(외부 사이트 사용자 리뷰) → external_review. 사용자 리뷰 수에 센다.
   - 점수가 하나도 없는 리뷰는 원문만 저장한다.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..flavor.axes import AXES, SCORE_MAX, SCORE_MIN
from ..models import Product
from ..products.models import CatalogProduct, ProductSource
from ..products.repository import lock_catalog, refresh_statistics, to_product
from ..products.serialization import digest, number, product_values
from .models import (SOURCE_EXTERNAL_REVIEW, SOURCE_PRODUCT_AI, ExternalReview, FlavorObservation, ProductReview)

FILES = ("products.csv", "reviews.csv", "review_scores.csv", "product_flavor.csv")
SOURCE_NAME = "bu_export"
TEXT_TYPE_SOURCE = {"expert_review": SOURCE_PRODUCT_AI, "user_review": SOURCE_EXTERNAL_REVIEW}


class InvalidExport(ValueError):
    pass


def _read(path: Path) -> tuple[list[str], list[dict]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _require(fields: list[str], needed: list[str], name: str) -> None:
    missing = [field for field in needed if field not in fields]
    if missing:
        raise InvalidExport(f"{name}: missing columns {missing}")


def _score(value: str, where: str) -> Optional[int]:
    value = value.strip()
    if not value:
        return None
    try:
        parsed = float(value)
    except ValueError:
        raise InvalidExport(f"{where}: not a number") from None
    if parsed != int(parsed) or not SCORE_MIN <= parsed <= SCORE_MAX:
        raise InvalidExport(f"{where}: score must be an integer 0~10")
    return int(parsed)


def _vintage(value: str) -> Optional[int]:
    value = value.strip()
    return int(float(value)) if value else None


def load_export(directory: Path) -> dict:
    """파일 4개를 읽고 검증한 결과. DB를 건드리지 않는다."""
    tables = {}
    for name in FILES:
        if not (directory / name).exists():
            raise InvalidExport(f"missing file {name}")
        tables[name] = _read(directory / name)
    (pf, products), (rf, reviews), (sf, scores), (ff, flavors) = (tables[n] for n in FILES)
    _require(pf, ["product_id", "name", "name_orig", "category", "style", "style_orig", "country", "region", "abv",
                  "abv_estimated", "vintage", "wine_key", "description", "source", "image_url", "image_source"], "products.csv")
    _require(rf, ["review_id", "product_id", "source", "text_type", "lang", "text", "source_url", "rating"], "reviews.csv")
    _require(sf, ["review_id", *AXES, "model", "prompt_version"], "review_scores.csv")
    _require(ff, ["product_id", "n_reviews", *AXES, *[f"{a}_n" for a in AXES], "axes_filled"], "product_flavor.csv")

    product_ids = [p["product_id"] for p in products]
    if len(product_ids) != len(set(product_ids)) or not all(pid.strip() for pid in product_ids):
        raise InvalidExport("products.csv: product_id must be present and unique")
    known = set(product_ids)
    review_ids = [r["review_id"] for r in reviews]
    if len(review_ids) != len(set(review_ids)):
        raise InvalidExport("reviews.csv: review_id must be unique")
    for r in reviews:
        if r["product_id"] not in known:
            raise InvalidExport(f"reviews.csv: unknown product {r['product_id']}")
        if r["text_type"] not in TEXT_TYPE_SOURCE:
            raise InvalidExport(f"reviews.csv: unknown text_type {r['text_type']}")
        if not r["text"].strip():
            raise InvalidExport(f"reviews.csv: empty text {r['review_id']}")
    review_product = {r["review_id"]: r["product_id"] for r in reviews}
    parsed_scores = {}
    for s in scores:
        if s["review_id"] not in review_product or s["review_id"] in parsed_scores:
            raise InvalidExport(f"review_scores.csv: unknown or duplicate review {s['review_id']}")
        if not s["model"].strip() or not s["prompt_version"].strip():
            raise InvalidExport(f"review_scores.csv: model and prompt_version required ({s['review_id']})")
        parsed_scores[s["review_id"]] = {a: _score(s[a], f"{s['review_id']}.{a}") for a in AXES} | {
            "model": s["model"].strip(), "prompt_version": s["prompt_version"].strip()}

    # product_flavor.csv는 계산 결과이므로 저장하지 않고 대조만 한다.
    totals = defaultdict(lambda: defaultdict(list))
    for rid, values in parsed_scores.items():
        for axis in AXES:
            if values[axis] is not None:
                totals[review_product[rid]][axis].append(values[axis])
    per_product = Counter(review_product.values())
    mismatches = []
    for row in flavors:
        pid = row["product_id"]
        if pid not in known:
            raise InvalidExport(f"product_flavor.csv: unknown product {pid}")
        if int(row["n_reviews"]) != per_product.get(pid, 0):
            mismatches.append((pid, "n_reviews"))
        for axis in AXES:
            got = totals[pid][axis]
            if int(row[f"{axis}_n"] or 0) != len(got):
                mismatches.append((pid, f"{axis}_n"))
            expected = round(sum(got) / len(got), 2) if got else None
            stated = float(row[axis]) if row[axis].strip() else None
            if (expected is None) != (stated is None) or (expected is not None and abs(expected - stated) > 0.011):
                mismatches.append((pid, axis))
    if mismatches:
        raise InvalidExport(f"product_flavor.csv does not match review_scores.csv: {mismatches[:5]} ({len(mismatches)} total)")
    return {"products": products, "reviews": reviews, "scores": parsed_scores, "flavor_rows": len(flavors)}


def _catalog_values(row: dict, existing: Optional[CatalogProduct]) -> dict:
    """파일 행 → products 값. 기존 상품의 설명·속성·출처 라벨은 유지하고 파일 값으로 갱신한다."""
    abv = number(row["abv"], "abv", 2, 100)
    vintage = _vintage(row["vintage"])
    if existing is not None:
        product = to_product(existing)
        attributes = dict(product.attributes)
    else:
        product = Product(id=row["product_id"], name=row["name"], category=row["category"], source=row["source"])
        attributes = {}
    if vintage is not None:
        attributes["vintage"] = vintage
    if abv is not None:
        attributes["abv"] = abv
    product.name = row["name"].strip()
    product.category = row["category"].strip()
    product.variety = row["style"].strip()
    product.country = row["country"].strip()
    product.region = row["region"].strip()
    product.abv = abv
    product.attributes = attributes
    if row["description"].strip():
        product.description = row["description"].strip()
    values = product_values(product)
    values.update(
        name_orig=row["name_orig"].strip() or None,
        style_orig=row["style_orig"].strip(),
        vintage=vintage,
        wine_key=row["wine_key"].strip() or None,
        abv_estimated=row["abv_estimated"].strip().lower() == "true",
        image_url=row["image_url"].strip() or None,
        image_source=row["image_source"].strip() or None,
        is_active=True,
    )
    return values


def import_export(directory: Path, session_factory: Callable[[], Session], *, dry_run: bool = False,
                  delete_user_reviews: bool = False, deactivate_missing: bool = False) -> dict:
    data = load_export(Path(directory))
    report: Counter = Counter()
    with session_factory() as db:
        lock_catalog(db)
        user_reviews = db.scalar(select(func.count()).select_from(ProductReview))
        if user_reviews and not delete_user_reviews:
            db.rollback()
            raise InvalidExport(f"{user_reviews} app user reviews exist; pass --delete-user-reviews to remove them")
        report["deleted_observations"] = db.execute(delete(FlavorObservation)).rowcount
        report["deleted_user_reviews"] = db.execute(delete(ProductReview)).rowcount
        report["deleted_external_reviews"] = db.execute(delete(ExternalReview)).rowcount

        export_ids = [row["product_id"] for row in data["products"]]
        if deactivate_missing:
            report["deactivated_products"] = db.execute(
                update(CatalogProduct).where(CatalogProduct.is_active.is_(True), CatalogProduct.id.not_in(export_ids))
                .values(is_active=False, updated_at=func.now())).rowcount
        existing = {p.id: p for p in db.scalars(select(CatalogProduct).where(CatalogProduct.id.in_(export_ids)))}
        rows = [_catalog_values(row, existing.get(row["product_id"])) for row in data["products"]]
        report["inserted_products"] = sum(1 for row in rows if row["id"] not in existing)
        report["updated_products"] = len(rows) - report["inserted_products"]
        for start in range(0, len(rows), 500):
            batch = rows[start:start + 500]
            statement = insert(CatalogProduct).values(batch)
            changes = {key: getattr(statement.excluded, key) for key in batch[0] if key not in ("id", "source")}
            changes["updated_at"] = func.now()
            db.execute(statement.on_conflict_do_update(index_elements=["id"], set_=changes))
        sources = [dict(product_id=row["product_id"], source_name=SOURCE_NAME, source_key=row["product_id"],
                        content_hash=digest(row), attributes=row, review_status="unreviewed") for row in data["products"]]
        for start in range(0, len(sources), 500):
            statement = insert(ProductSource).values(sources[start:start + 500])
            db.execute(statement.on_conflict_do_update(
                constraint="uq_product_sources_identity",
                set_={"content_hash": statement.excluded.content_hash, "attributes": statement.excluded.attributes,
                      "fetched_at": func.now(), "updated_at": func.now()}))

        external = []
        observations = []
        for review in data["reviews"]:
            rating = number(review["rating"], "rating", 2, 9999) if review["rating"].strip() else None
            external.append(dict(id=review["review_id"], product_id=review["product_id"], source=review["source"],
                                 text_type=review["text_type"], lang=review["lang"] or "en", body=review["text"].strip(),
                                 source_url=review["source_url"].strip() or None, source_rating=rating))
            values = data["scores"].get(review["review_id"])
            if values is None or all(values[a] is None for a in AXES):
                report["reviews_without_scores"] += 1
                continue
            source_type = TEXT_TYPE_SOURCE[review["text_type"]]
            observations.append(dict(
                product_id=review["product_id"], source_type=source_type, external_review_id=review["review_id"],
                source_key=review["review_id"] if source_type == SOURCE_PRODUCT_AI else None,
                model_name=values["model"], prompt_version=values["prompt_version"],
                input_hash=digest(review["text"].strip()), evidence={}, **{a: values[a] for a in AXES}))
            report[f"observations_{source_type}"] += 1
        for start in range(0, len(external), 500):
            db.execute(insert(ExternalReview).values(external[start:start + 500]))
        for start in range(0, len(observations), 500):
            db.execute(insert(FlavorObservation).values(observations[start:start + 500]))
        report["external_reviews"] = len(external)
        refresh_statistics(db)
        if dry_run:
            db.rollback()
        else:
            db.commit()
    return {"dir": str(directory), "dry_run": dry_run, "products_in_file": len(data["products"]),
            "flavor_rows_checked": data["flavor_rows"], **dict(sorted(report.items()))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Replace catalog reviews and flavor scores with an export dataset")
    parser.add_argument("--dir", required=True, type=Path, help="folder holding the four export CSV files")
    parser.add_argument("--dry-run", action="store_true", help="run everything and roll back")
    parser.add_argument("--delete-user-reviews", action="store_true", help="allow deleting existing app user reviews")
    parser.add_argument("--deactivate-missing", action="store_true",
                        help="deactivate products that are not in the export (default: leave them as they are)")
    args = parser.parse_args(argv)
    from ..database import SessionLocal

    print(json.dumps(import_export(args.dir, SessionLocal, dry_run=args.dry_run, delete_user_reviews=args.delete_user_reviews,
                                   deactivate_missing=args.deactivate_missing), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
