"""One normalization path for import and web write-back."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation

from ..adapters import derive_attrs
from ..config import ALLOWED_CATEGORIES
from ..models import Product


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def number(value, field, places, maximum):
    if value is None or str(value).strip() == '':
        return None
    try:
        parsed = Decimal(str(value))
        if (not parsed.is_finite() or parsed < 0 or parsed > Decimal(str(maximum))
                or parsed != parsed.quantize(Decimal(10) ** -places)):
            raise ValueError(field + '_out_of_range_or_precision')
    except (InvalidOperation, TypeError):
        raise ValueError(field + '_invalid_number') from None
    return float(parsed)


def product_values(product: Product, rating_scale_max=None) -> dict:
    if product.category not in ALLOWED_CATEGORIES:
        raise ValueError('unsupported_category')
    if not all(isinstance(x, str) and x.strip() for x in (product.id, product.name, product.source)):
        raise ValueError('missing_id_name_or_source')
    if not isinstance(product.attributes, dict):
        raise ValueError('attributes_must_be_object')
    abv = number(product.abv, 'abv', 2, 100)
    price = number(product.price_usd, 'price_usd', 2, '9999999999.99')
    rating = number(product.rating, 'rating', 3, '99999.999')
    scale = number(rating_scale_max, 'rating_scale_max', 3, '99999.999')
    if (rating is None) != (scale is None) or (rating is not None and (not scale or rating > scale)):
        raise ValueError('rating_scale_required_or_invalid')
    values = dict(id=product.id, name=product.name, brand=product.brand, category=product.category,
                  variety=product.variety, abv=abv, price_usd=price, rating=rating, rating_scale_max=scale,
                  country=product.country, region=product.region, description=product.description,
                  attributes=product.attributes, source=product.source, is_active=True)
    # Validate nested numbers and NULs before PostgreSQL sees a row.
    encoded = json.dumps(values, ensure_ascii=False, allow_nan=False)
    if '\\u0000' in encoded:
        raise ValueError('nul_character')
    doc = product.doc_text().split()
    search = sorted(set(product.match_key().split()) | set(doc))
    values.update(doc_tokens=doc, search_tokens=search, search_text=' '.join(search))
    return values


def normalize_row(row: dict, integrated: bool) -> tuple[dict, dict]:
    if None in row or any(value is None for value in row.values()):
        raise ValueError('malformed_csv_row')
    if any('\x00' in value for value in row.values()):
        raise ValueError('nul_character')
    if integrated:
        category, name = row.get('카테고리', ''), row.get('이름', '')
        description = row.get('설명', '') or row.get('리뷰', '')
        variety, region = row.get('주종', ''), row.get('원산지_지역', '')
        # Keep the legacy attribute parser's description input unchanged.
        attrs = derive_attrs(category, name, row.get('설명', ''), variety, region)
        abv = number(row.get('도수'), 'abv', 2, 100)
        attrs['abv'] = abv
        product = Product(id=row.get('id', ''), name=name, brand=attrs.get('producer', ''),
                          category=category, variety=variety, region=region, abv=abv,
                          country=row.get('원산지_국가', ''), description=description,
                          attributes=attrs, source=row.get('출처', ''))
        scale = None
    else:
        try:
            attrs = json.loads(row.get('attributes') or '{}')
        except json.JSONDecodeError:
            raise ValueError('invalid_attributes_json') from None
        scale = row.get('rating_scale_max') or None
        # Unknown external rating scales are preserved in source attributes only.
        product = Product(id=row.get('id', ''), name=row.get('name', ''), brand=row.get('brand', ''),
                          category=row.get('category', ''), variety=row.get('variety', ''),
                          abv=number(row.get('abv'), 'abv', 2, 100),
                          price_usd=number(row.get('price_usd'), 'price_usd', 2, '9999999999.99'),
                          rating=number(row.get('rating'), 'rating', 3, '99999.999') if scale else None,
                          country=row.get('country', ''), region=row.get('region', ''),
                          description=row.get('description', ''), attributes=attrs, source=row.get('source') or 'gold')
    values = product_values(product, scale)
    provenance = dict(product_id=product.id, source_name=product.source, source_key=product.id,
                      content_hash=digest(row), attributes=row, review_status='unreviewed')
    return values, provenance
