"""Opt-in PostgreSQL integration; all writes are in a unique disposable schema."""
import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from bottleuniverse.dataset import load_products
from bottleuniverse.matcher import Matcher
from bottleuniverse.models import LabelExtraction, Product
from bottleuniverse.pipeline import LookupService
from bottleuniverse.products.import_csv import import_catalog
from bottleuniverse.products.backfill_abv import backfill_abv, load_patch, InvalidABVPatch
from bottleuniverse.products.models import CatalogProduct, ProductSource
from bottleuniverse.products.repository import ProductRepository, refresh_statistics
from bottleuniverse.products.service import DatabaseLookupService

FIXTURE = Path(__file__).parent / 'fixtures/products.csv'


@pytest.fixture(scope='module')
def pg_sessions():
    url = os.getenv('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set TEST_DATABASE_URL for isolated PostgreSQL integration tests')
    admin = create_engine(url)
    schema = 'bu_catalog_test_' + uuid.uuid4().hex
    with admin.begin() as db:
        db.execute(text('CREATE SCHEMA ' + schema))
    engine = create_engine(url, connect_args={'options': '-csearch_path=' + schema})
    config = Config('alembic.ini')
    try:
        with engine.begin() as db:
            config.attributes['connection'] = db
            command.upgrade(config, '0001_auth')
            db.execute(text("INSERT INTO users(id,nickname,nickname_key,is_email_verified,is_active,created_at,updated_at) VALUES ('sentinel','sentinel','sentinel',false,true,now(),now())"))
            command.upgrade(config, 'head')
            assert db.scalar(text('SELECT count(*) FROM users')) == 1
            command.upgrade(config, 'head')
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text('DROP SCHEMA ' + schema + ' CASCADE'))
        admin.dispose()


@pytest.fixture
def catalog(pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text('DELETE FROM product_sources'))
        db.execute(text('DELETE FROM products'))
    result = import_catalog(FIXTURE, session_factory=pg_sessions, batch_size=2)
    assert result['inserted'] == 7
    return ProductRepository(pg_sessions)


def test_reimport_is_idempotent_and_preserves_review_decision(catalog, pg_sessions):
    with pg_sessions.begin() as db:
        db.execute(text("UPDATE product_sources SET review_status='approved' WHERE product_id='p01'"))
    report = import_catalog(FIXTURE, session_factory=pg_sessions)
    assert report['inserted'] == 0 and report['updated'] == 0 and report['unchanged'] == 7
    with pg_sessions() as db:
        assert db.scalar(text('SELECT count(*) FROM product_sources')) == 7
        assert db.scalar(text("SELECT review_status FROM product_sources WHERE product_id='p01'")) == 'approved'
        assert db.get(CatalogProduct, 'p05').abv is None
        assert db.scalar(text("SELECT attributes->>'리뷰' FROM product_sources WHERE product_id='p01'")) == 'Macallan oak review'


@pytest.mark.parametrize('query', [
    {'producer':'Macallan','expression':'Fine Oak','age':17},
    {'producer':'라프로익','age':10}, {'producer':'Rainstorm','expression':'Pinot Gris','vintage':2013},
    {'producer':'Long Trail','expression':'Ale'}, {'producer':'男山'}, {'producer':'Café Test'},
    {'producer':'notincatalog'}, {},
])
def test_global_scores_and_api_contract_match_legacy(catalog, query):
    legacy = LookupService(dataset_path=str(FIXTURE), flavor=None)
    current = DatabaseLookupService(catalog)
    extraction = LabelExtraction(**query)
    assert current.lookup(extraction) == legacy.lookup(extraction)


def test_category_filter_and_statistics_use_entire_corpus(catalog, pg_sessions):
    assert catalog.rank(LabelExtraction(producer='Macallan', category='맥주')) == []
    with pg_sessions() as db:
        assert db.scalar(text("SELECT corpus_size FROM product_term_stats WHERE token=''")) == 7
        assert db.scalar(text("SELECT document_frequency FROM product_term_stats WHERE token='oak'")) == 2
    ranked = catalog.rank(LabelExtraction(expression='oak'))
    legacy = Matcher(load_products(str(FIXTURE)))
    expected = legacy.rerank(LabelExtraction(expression='oak'), legacy.retrieve(LabelExtraction(expression='oak')))
    assert [(p.id,s) for p,s,_ in ranked] == [(p.id,s) for p,s,_ in expected]


def test_web_writeback_is_persistent_stable_and_unreviewed(catalog, pg_sessions):
    class FakeEnricher:
        def enrich(self, ex):
            return Product(id='unstable-provider-id', name='Newbrew Moon Ale', brand='Newbrew', category='맥주',
                           attributes={'producer':'Newbrew', 'web_confidence':0.9}, source='web_ondemand')
    ex = LabelExtraction(producer='Newbrew', expression='Moon Ale')
    service = DatabaseLookupService(catalog, enricher=FakeEnricher())
    first = service.lookup(ex)
    assert first['status'] == 'ENRICHED' and first['trust'] == 'web_low'
    assert len(first['product']['id']) == 68
    assert catalog.count() == 8
    saved = catalog.save_web(FakeEnricher().enrich(ex))
    assert saved.id == first['product']['id'] and catalog.count() == 8
    fresh = DatabaseLookupService(ProductRepository(pg_sessions))
    assert fresh.lookup(ex)['status'] == 'HIT'
    with pg_sessions() as db:
        assert db.scalar(select(ProductSource.review_status).where(ProductSource.product_id==saved.id)) == 'unreviewed'
        assert db.scalar(text("SELECT corpus_size FROM product_term_stats WHERE token=''")) == 8


def test_invalid_web_category_does_not_persist(catalog):
    class FakeEnricher:
        def enrich(self, ex):
            return Product(id='web_old', name='Unknown', category='기타', source='web_ondemand')
    assert DatabaseLookupService(catalog, enricher=FakeEnricher()).lookup(LabelExtraction(producer='unknown'))['status'] == 'MISS'
    assert catalog.count() == 7


def test_conflicting_source_rolls_back_entire_batch(catalog, pg_sessions, tmp_path):
    path = tmp_path / 'conflict.csv'
    path.write_text('id,name,category,source\nnewid,New,맥주,other\np01,Conflict,위스키,other\n')
    with pytest.raises(ValueError, match='product_id_conflicts'):
        import_catalog(path, session_factory=pg_sessions, batch_size=1)
    assert catalog.count() == 7


def test_changed_row_updates_search_and_global_frequencies(catalog, pg_sessions, tmp_path):
    path = tmp_path / 'update.csv'
    path.write_text(FIXTURE.read_text().replace('Macallan Fine Oak sherry vanilla', 'Macallan Fine Oak sherry vanilla newtoken'))
    report = import_catalog(path, session_factory=pg_sessions)
    assert report['updated'] == 1 and report['unchanged'] == 6
    assert catalog.rank(LabelExtraction(expression='newtoken'))[0][0].id == 'p01'
    with pg_sessions() as db:
        assert db.scalar(text("SELECT document_frequency FROM product_term_stats WHERE token='newtoken'")) == 1


def test_api_health_lookup_and_both_scan_formats_need_no_csv(catalog, monkeypatch):
    from bottleuniverse import api
    monkeypatch.setattr(api, 'ProductRepository', lambda: catalog)
    monkeypatch.setattr('bottleuniverse.dataset.load_products', lambda *a,**k: pytest.fail('API must not read CSV'))
    class FakeExtractor:
        name='test'
        def extract(self, **kwargs):
            return LabelExtraction(producer='Macallan', expression='Fine Oak', age=17)
    monkeypatch.setattr(api, 'default_extractor', FakeExtractor)
    monkeypatch.setattr(api, 'default_enricher', lambda: None)
    with TestClient(api.app) as client:
        health = client.get('/health').json()
        assert health['status'] == 'ok' and health['dataset_size'] == 7
        lookup = client.post('/lookup', json={'producer':'Macallan','expression':'Fine Oak','age':'17'}).json()
        assert lookup['status'] == 'HIT' and lookup['product']['id'] == 'p01'
        assert client.post('/scan', files={'image':('test.png',b'fake','image/png')}).json()['result'] == lookup
        assert client.post('/scan_base64', json={'image_base64':'ZmFrZQ=='}).json()['result'] == lookup


def test_empty_catalog_is_degraded_and_lookup_503(catalog, pg_sessions, monkeypatch):
    from bottleuniverse import api
    with pg_sessions.begin() as db:
        db.execute(text('DELETE FROM product_sources'))
        db.execute(text('DELETE FROM products'))
        refresh_statistics(db)
    monkeypatch.setattr(api, 'ProductRepository', lambda: catalog)
    with TestClient(api.app) as client:
        assert client.get('/health').json()['status'] == 'degraded'
        response = client.post('/lookup',json={'producer':'test'})
        assert response.status_code == 503 and response.json()['error']['code'] == 'catalog_unavailable'


def test_catalog_migration_roundtrip_keeps_authentication(pg_sessions):
    with pg_sessions.begin() as db:
        config = Config('alembic.ini')
        config.attributes['connection'] = db.connection()
        command.downgrade(config, '0001_auth')
        assert db.scalar(text("SELECT to_regclass('products')")) is None
        assert db.scalar(text('SELECT count(*) FROM users')) == 1
        command.upgrade(config, 'head')
        assert db.scalar(text("SELECT to_regclass('product_term_stats')")) is not None
        assert db.scalar(text('SELECT count(*) FROM products')) == 0
        assert db.scalar(text('SELECT count(*) FROM users')) == 1



def test_abv_backfill_requires_matching_name_and_missing_value(catalog, pg_sessions):
    valid = [{"product_id": "p05", "name": "男山 純米", "abv": __import__("decimal").Decimal("15.0"),
              "source_url": "https://example.com/sake"}]
    with pg_sessions() as db:
        preview = backfill_abv(db, valid)
        assert preview["status"] == "validated" and preview["updated"] == 0
    with pg_sessions() as db:
        assert db.get(CatalogProduct, "p05").abv is None
    with pg_sessions() as db:
        applied = backfill_abv(db, valid, apply=True)
        assert applied["status"] == "applied" and applied["updated"] == 1
    with pg_sessions() as db:
        assert float(db.get(CatalogProduct, "p05").abv) == 15.0
        assert db.get(CatalogProduct, "p05").attributes.get("abv") == 15.0
        assert backfill_abv(db, valid, apply=True)["status"] == "rejected"
        assert float(db.get(CatalogProduct, "p05").abv) == 15.0


def test_abv_backfill_is_all_or_nothing(catalog, pg_sessions):
    from decimal import Decimal
    good = {"product_id": "p05", "name": "男山 純米", "abv": Decimal("15"),
            "source_url": "https://example.com/sake"}
    bad = {"product_id": "p01", "name": "Macallan Fine Oak 17 year old", "abv": Decimal("45"),
           "source_url": "https://example.com/whisky"}
    with pg_sessions() as db:
        rejected = backfill_abv(db, [good, bad], apply=True)
        assert rejected["status"] == "rejected"
        assert rejected["problems"] == [{"product_id": "p01", "reason": "abv_already_present"}]
    with pg_sessions() as db:
        assert db.get(CatalogProduct, "p05").abv is None


def test_abv_backfill_manifest_validation(tmp_path):
    import json
    file = tmp_path / "patch.json"
    item = {"product_id": "p05", "name": "男山 純米", "abv": 15.25,
            "source_url": "https://example.com/product"}
    file.write_text(json.dumps({"version": 1, "items": [item]}, ensure_ascii=False), encoding="utf-8")
    assert load_patch(file)[0]["abv"] == __import__("decimal").Decimal("15.25")
    for abv in (-1, 101, 15.333):
        file.write_text(json.dumps({"version": 1, "items": [{**item, "abv": abv}]}, ensure_ascii=False))
        with pytest.raises(InvalidABVPatch):
            load_patch(file)
    file.write_text(json.dumps({"version": 1, "items": [{**item, "source_url": "http://127.0.0.1"}]},
                               ensure_ascii=False))
    with pytest.raises(InvalidABVPatch):
        load_patch(file)
