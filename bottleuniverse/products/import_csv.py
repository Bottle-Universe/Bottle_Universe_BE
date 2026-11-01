"""Validate a CSV snapshot, then atomically import it. Never load the corpus into RAM.

python -m bottleuniverse.products.import_csv --input FILE --report reports/import.json [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from ..config import ALLOWED_CATEGORIES
from ..database import SessionLocal
from .repository import lock_catalog, refresh_statistics, upsert_batch
from .serialization import normalize_row


def import_catalog(path: Path, *, dry_run=False, session_factory=SessionLocal, batch_size=250):
    if not 1 <= batch_size <= 1000:
        raise ValueError('batch_size must be between 1 and 1000')
    started = time.monotonic()
    before = path.stat()
    checksum = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    report = dict(dataset=path.name, sha256=checksum.hexdigest(), bytes=before.st_size,
                  dry_run=dry_run, status='validating', rows=0, valid=0, inserted=0, updated=0,
                  unchanged=0, excluded=0, errors=0, missing_abv=0, categories={}, excluded_reasons={}, error_examples=[])
    categories, excluded = Counter(), Counter()
    seen = set()
    csv.field_size_limit(10**7)
    # The normalized snapshot is temporary and is destroyed on success/failure.
    with tempfile.TemporaryFile(mode='w+t', encoding='utf-8') as staged:
        with path.open(newline='', encoding='utf-8-sig') as stream:
            reader = csv.DictReader(stream)
            integrated = '이름' in (reader.fieldnames or [])
            required = {'id', '이름', '카테고리', '출처'} if integrated else {'id', 'name', 'category'}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError('missing_required_csv_headers')
            for line_number, row in enumerate(reader, 2):
                report['rows'] += 1
                category = row.get('카테고리' if integrated else 'category', '')
                categories[category] += 1
                try:
                    pid = row.get('id')
                    if not pid or not pid.strip():
                        raise ValueError('missing_id')
                    if pid in seen:
                        raise ValueError('duplicate_id')
                    seen.add(pid)
                    if category not in ALLOWED_CATEGORIES:
                        report['excluded'] += 1
                        excluded['unsupported_category:' + str(category)] += 1
                        continue
                    values, provenance = normalize_row(row, integrated)
                    if values['abv'] is None:
                        report['missing_abv'] += 1
                    staged.write(json.dumps([values, provenance], ensure_ascii=False, allow_nan=False) + '\n')
                    report['valid'] += 1
                except (ValueError, TypeError) as exc:
                    report['errors'] += 1
                    if len(report['error_examples']) < 100:
                        report['error_examples'].append(dict(line=line_number, reason=str(exc)))
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('input_changed_during_validation')
        report.update(categories=dict(categories), excluded_reasons=dict(excluded))
        if report['errors']:
            report['status'] = 'rejected'
        elif dry_run:
            report['status'] = 'validated'
        else:
            staged.seek(0)
            with session_factory.begin() as db:
                lock_catalog(db)
                products, sources = [], []
                for line in staged:
                    product, source = json.loads(line)
                    products.append(product)
                    sources.append(source)
                    if len(products) == batch_size:
                        added, updated, unchanged = upsert_batch(db, products, sources)
                        report['inserted'] += added
                        report['updated'] += updated
                        report['unchanged'] += unchanged
                        products, sources = [], []
                if products:
                    added, updated, unchanged = upsert_batch(db, products, sources)
                    report['inserted'] += added
                    report['updated'] += updated
                    report['unchanged'] += unchanged
                if report['inserted'] or report['updated']:
                    refresh_statistics(db)
            report['status'] = 'imported'
    report['seconds'] = round(time.monotonic() - started, 3)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--batch-size', type=int, default=250)
    args = parser.parse_args()
    if args.input.resolve() == args.report.resolve():
        parser.error('input and report paths must differ')
    try:
        report = import_catalog(args.input, dry_run=args.dry_run, batch_size=args.batch_size)
    except (OSError, ValueError, csv.Error, UnicodeError, SQLAlchemyError) as exc:
        # Connection/statement exceptions can contain credentials or input payloads.
        report = {'status': 'failed', 'error_type': type(exc).__name__,
                  'message': str(exc) if isinstance(exc, ValueError) else 'Import failed; check input, DB connection and migrations.'}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report['status'] in ('validated', 'imported') else 1


if __name__ == '__main__':
    raise SystemExit(main())
