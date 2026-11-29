"""Apply manually verified ABV corrections without overwriting existing values.

Usage:
  python -m bottleuniverse.products.backfill_abv --input data/abv/verified_abv_v1.json
  python -m bottleuniverse.products.backfill_abv --input data/abv/verified_abv_v1.json --apply

Default: read-only dry run. Apply all rows atomically only if all product IDs, names,
existing ABVs and source URLs pass validation. Does not trigger a full catalog import.
"""
from __future__ import annotations

import argparse
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import CatalogProduct


class InvalidABVPatch(ValueError):
    pass


def load_patch(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 1 or not isinstance(raw.get("items"), list):
        raise InvalidABVPatch("invalid_patch_format")
    rows = raw["items"]
    if not rows or len(rows) > 100:
        raise InvalidABVPatch("patch_must_contain_1_to_100_items")
    seen = set()
    normalized = []
    for item in rows:
        if not isinstance(item, dict) or set(item) != {"product_id", "name", "abv", "source_url"}:
            raise InvalidABVPatch("invalid_patch_item")
        pid, name, url = item["product_id"], item["name"], item["source_url"]
        if not all(isinstance(value, str) and value.strip() for value in (pid, name, url)):
            raise InvalidABVPatch("missing_product_id_name_or_source")
        if pid in seen:
            raise InvalidABVPatch("duplicate_product_id")
        seen.add(pid)
        source = urlsplit(url)
        if source.scheme != "https" or not source.hostname or source.username or source.password or source.fragment:
            raise InvalidABVPatch("source_must_be_public_https_url")
        try:
            abv = Decimal(str(item["abv"]))
            if not abv.is_finite() or not (Decimal("0") <= abv <= Decimal("100")) or abv.as_tuple().exponent < -2:
                raise InvalidABVPatch("invalid_abv")
        except (InvalidOperation, TypeError):
            raise InvalidABVPatch("invalid_abv") from None
        normalized.append({"product_id": pid, "name": name, "abv": abv, "source_url": url})
    return normalized


def backfill_abv(db: Session, items: list[dict], *, apply: bool = False) -> dict:
    """All-or-nothing: an unexpected name or non-null ABV prevents *any* writes."""
    ids = [item["product_id"] for item in items]
    products = {p.id: p for p in db.scalars(
        select(CatalogProduct).where(CatalogProduct.id.in_(ids)).with_for_update() if apply
        else select(CatalogProduct).where(CatalogProduct.id.in_(ids))
    ).all()}
    problems = []
    for item in items:
        product = products.get(item["product_id"])
        if product is None or not product.is_active:
            problems.append({"product_id": item["product_id"], "reason": "product_unavailable"})
        elif product.name != item["name"]:
            problems.append({"product_id": item["product_id"], "reason": "name_mismatch"})
        elif product.abv is not None:
            problems.append({"product_id": item["product_id"], "reason": "abv_already_present"})
    if problems:
        db.rollback()
        return {"status": "rejected", "dry_run": not apply, "checked": len(items), "problems": problems}
    if apply:
        for item in items:
            product = products[item["product_id"]]
            product.abv = item["abv"]
            # Keep the legacy JSON mirror aligned when it exists.
            if "abv" in (product.attributes or {}):
                product.attributes = {**product.attributes, "abv": float(item["abv"])}
        db.commit()
    else:
        db.rollback()
    return {"status": "applied" if apply else "validated", "dry_run": not apply,
            "checked": len(items), "updated": len(items) if apply else 0,
            "items": [{"product_id": item["product_id"], "name": item["name"], "abv": str(item["abv"]),
                       "source_url": item["source_url"]} for item in items]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="explicitly commit changes to the current DATABASE_URL")
    args = parser.parse_args(argv)
    from ..database import SessionLocal
    try:
        items = load_patch(args.input)
        with SessionLocal() as db:
            result = backfill_abv(db, items, apply=args.apply)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result = {"status": "rejected", "reason": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in {"validated", "applied"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
