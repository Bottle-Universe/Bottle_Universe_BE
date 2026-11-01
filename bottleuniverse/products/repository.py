from __future__ import annotations

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert

from ..config import CAND_LIMIT, MAX_DF
from ..database import SessionLocal
from ..matcher import Matcher
from ..models import Product, LabelExtraction
from ..normalize import norm_text
from .models import CatalogProduct, ProductSource
from .serialization import digest, number, product_values

CATALOG_LOCK = 6142824


def lock_catalog(db):
    db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': CATALOG_LOCK})


def refresh_statistics(db):
    db.execute(text('REFRESH MATERIALIZED VIEW product_term_stats'))


def upsert_batch(db, products: list[dict], sources: list[dict]) -> tuple[int, int, int]:
    existing = {pid: (source, active) for pid, source, active in db.execute(
        select(CatalogProduct.id, CatalogProduct.source, CatalogProduct.is_active).where(
            CatalogProduct.id.in_([p['id'] for p in products])))}
    for p in products:
        if p['id'] in existing and existing[p['id']][0] != p['source']:
            raise ValueError('product_id_conflicts_with_other_source: ' + p['id'])
    identities = {(s['source_name'], s['source_key']): s['product_id'] for s in sources}
    old_sources = db.execute(select(ProductSource.source_name, ProductSource.source_key,
                                   ProductSource.product_id, ProductSource.content_hash).where(
        tuple_(ProductSource.source_name, ProductSource.source_key).in_(list(identities)))).all()
    hashes = {}
    for name, key, product_id, content_hash in old_sources:
        if (name, key) in identities and identities[name, key] != product_id:
            raise ValueError('source_identity_conflict')
        hashes[name, key] = content_hash
    unchanged_ids = {s['product_id'] for s in sources
                     if hashes.get((s['source_name'], s['source_key'])) == s['content_hash']
                     and s['product_id'] in existing and existing[s['product_id']][1]}
    products = [p for p in products if p['id'] not in unchanged_ids]
    sources = [s for s in sources if s['product_id'] not in unchanged_ids]
    if not products:
        return 0, 0, len(unchanged_ids)
    statement = insert(CatalogProduct).values(products)
    updates = {key: getattr(statement.excluded, key) for key in products[0] if key != 'id'}
    updates['updated_at'] = func.now()
    db.execute(statement.on_conflict_do_update(index_elements=['id'], set_=updates))
    statement = insert(ProductSource).values(sources)
    updates = {key: getattr(statement.excluded, key) for key in sources[0] if key not in ('product_id', 'source_name', 'source_key')}
    updates.update(fetched_at=func.now(), updated_at=func.now())
    # Re-import must not undo an explicit reviewer decision.
    updates.pop('review_status', None)
    db.execute(statement.on_conflict_do_update(constraint='uq_product_sources_identity', set_=updates))
    updated = sum(p['id'] in existing for p in products)
    return len(products) - updated, updated, len(unchanged_ids)


def to_product(row: CatalogProduct) -> Product:
    return Product(id=row.id, name=row.name, brand=row.brand, category=row.category, variety=row.variety,
                   abv=float(row.abv) if row.abv is not None else None,
                   price_usd=float(row.price_usd) if row.price_usd is not None else None,
                   rating=float(row.rating) if row.rating is not None else None,
                   country=row.country, region=row.region, description=row.description,
                   attributes=dict(row.attributes), source=row.source)


class ProductRepository:
    def __init__(self, session_factory=SessionLocal):
        self.sessions = session_factory

    def count(self):
        with self.sessions() as db:
            return db.scalar(select(func.count()).select_from(CatalogProduct).where(CatalogProduct.is_active))

    def rank(self, ex: LabelExtraction):
        terms = sorted(set(ex.query_key().split()) | set(ex.query_doc().split()))
        if not terms:
            return []
        with self.sessions() as db:
            # Candidate rows and IDF statistics belong to the same committed catalog.
            db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
            rows = db.execute(text('SELECT token, document_frequency FROM product_term_stats WHERE token = ANY(:terms)'), {'terms': terms})
            query_df = dict(rows.all())
            terms = [t for t in terms if query_df.get(t, 0) <= MAX_DF]
            if not terms:
                return []
            # An exact token GIN fallback preserves Python's CJK/underscore token semantics,
            # which need not be identical to the PostgreSQL text parser.
            tsquery = ' | '.join("'" + t.replace("'", "''") + "'" for t in terms)
            ids = db.scalars(text('''
                SELECT id FROM products WHERE is_active
                AND (search_doc @@ to_tsquery('simple', :query) OR search_tokens && CAST(:terms AS text[]))
                AND (CAST(:category AS text) IS NULL OR category = CAST(:category AS text))
                ORDER BY (SELECT count(*) FROM unnest(CAST(:terms AS text[])) AS q(token)
                          WHERE q.token = ANY(products.search_tokens)) DESC, id
                LIMIT :limit
            '''), {'query': tsquery, 'terms': terms, 'category': ex.category or None, 'limit': CAND_LIMIT}).all()
            if not ids:
                return []
            by_id = {row.id: to_product(row) for row in db.scalars(select(CatalogProduct).where(CatalogProduct.id.in_(ids)))}
            products = [by_id[pid] for pid in ids]
            needed = sorted(set(ex.query_doc().split()).union(*(set(p.doc_text().split()) for p in products)))
            frequencies = dict(db.execute(text('SELECT token, document_frequency FROM product_term_stats WHERE token = ANY(:terms)'), {'terms': needed}).all())
            corpus_size = db.scalar(text("SELECT corpus_size FROM product_term_stats WHERE token = ''"))
            matcher = Matcher(products, corpus_size=corpus_size, document_frequencies=frequencies)
            return matcher.rerank(ex, matcher.retrieve(ex))

    def save_web(self, product: Product):
        attrs = product.attributes or {}
        identity = [norm_text(product.name), norm_text(product.brand), product.category,
                    str(attrs.get('age') or ''), str(attrs.get('vintage') or ''),
                    norm_text(attrs.get('cask')), str(product.abv), product.country, product.region]
        product.id = 'web_' + digest(identity)
        # Validate before taking the writer lock. Unsupported provider categories stay MISS.
        confidence = number(attrs.get('web_confidence'), 'confidence', 4, 1)
        values = product_values(product)
        with self.sessions.begin() as db:
            lock_catalog(db)
            old = db.get(CatalogProduct, product.id)
            if old is not None:
                return to_product(old) if old.is_active else None
            db.execute(insert(CatalogProduct).values(values))
            db.execute(insert(ProductSource).values(product_id=product.id, source_name='web_ondemand',
                       source_key=product.id, content_hash=digest(values), confidence=confidence,
                       attributes={'producer': product.brand, 'web_confidence': confidence}, review_status='unreviewed'))
            refresh_statistics(db)
        return product
