"""상품 AI 향미 점수 파일 → flavor_observations(product_ai) 적재.

    python -m bottleuniverse.reviews.import_product_flavor --input data/flavor/manual_product_flavor_v1.json --dry-run
    python -m bottleuniverse.reviews.import_product_flavor --input data/flavor/manual_product_flavor_v1.json

- 파일을 만들 때의 상품 설명과 지금 DB의 설명이 다르면(input_hash 불일치) 그 상품은 건너뛴다.
- 적재 직전에 근거 인용을 현재 설명으로 다시 검증한다. 본문에 없는 인용이 있으면 파일 전체를 거절한다.
- 같은 (상품, source_key)는 교체하므로 다시 실행해도 평가 수가 늘지 않는다. 전체가 한 트랜잭션이다.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..products.models import CatalogProduct
from .analysis import AnalysisError, ground_scores
from .service import body_hash, put_product_ai_observation

REQUIRED_KEYS = ("version", "source_key", "model_name", "prompt_version", "items")


class InvalidFlavorFile(ValueError):
    pass


def load_file(path: Path) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [key for key in REQUIRED_KEYS if not doc.get(key)]
    if missing:
        raise InvalidFlavorFile(f"missing keys: {missing}")
    ids = [item.get("product_id") for item in doc["items"]]
    if len(ids) != len(set(ids)) or not all(ids):
        raise InvalidFlavorFile("product_id must be present and unique")
    return doc


def import_flavor_file(path: Path, session_factory: Callable[[], Session], dry_run: bool = False) -> dict:
    doc = load_file(path)
    report: Counter = Counter()
    problems: list[dict] = []
    with session_factory() as db:
        products = {p.id: p for p in db.scalars(select(CatalogProduct).where(
            CatalogProduct.id.in_([item["product_id"] for item in doc["items"]])))}
        for item in doc["items"]:
            product = products.get(item["product_id"])
            if product is None or not product.is_active:
                report["product_unavailable"] += 1
                problems.append({"product_id": item["product_id"], "reason": "product_unavailable"})
                continue
            if item.get("input_hash") != body_hash(product.description):
                report["description_changed"] += 1
                problems.append({"product_id": item["product_id"], "reason": "description_changed"})
                continue
            try:
                grounded = ground_scores(product.description, {"flavors": item["flavors"]})
            except AnalysisError as exc:
                raise InvalidFlavorFile(f"{item['product_id']}: {exc.code}") from exc
            if grounded.dropped_axes:
                raise InvalidFlavorFile(f"{item['product_id']}: evidence not found for {grounded.dropped_axes}")
            status = put_product_ai_observation(
                db, product.id, doc["source_key"], grounded.scores, model_name=doc["model_name"],
                prompt_version=doc["prompt_version"], input_hash=item["input_hash"], evidence=grounded.evidence)
            report[status] += 1
        if dry_run:
            db.rollback()
        else:
            db.commit()
    return {"file": str(path), "version": doc["version"], "dry_run": dry_run, "items": len(doc["items"]),
            **dict(sorted(report.items())), "problems": problems}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Import product AI flavor scores")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--dry-run", action="store_true", help="validate and count without committing")
    args = parser.parse_args(argv)
    from ..database import SessionLocal

    print(json.dumps(import_flavor_file(args.input, SessionLocal, args.dry_run), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
