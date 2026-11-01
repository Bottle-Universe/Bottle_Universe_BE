import csv
from pathlib import Path

import pytest

from bottleuniverse.dataset import load_products
from bottleuniverse.products.import_csv import import_catalog
from bottleuniverse.products.serialization import normalize_row, number

FIXTURE = Path(__file__).parent / 'fixtures/products.csv'


def test_fixture_dry_run_never_connects_to_database():
    def forbidden():
        raise AssertionError('dry-run must not connect')
    report = import_catalog(FIXTURE, dry_run=True, session_factory=forbidden)
    assert report['status'] == 'validated'
    assert report['rows'] == 8 and report['valid'] == 7 and report['excluded'] == 1
    assert report['missing_abv'] == 1 and report['errors'] == 0


def test_csv_normalization_preserves_legacy_products():
    legacy = {p.id: p for p in load_products(str(FIXTURE))}
    with FIXTURE.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['id'] not in legacy:
                continue
            values, source = normalize_row(row, True)
            product = legacy[row['id']]
            for key in ['id', 'name', 'brand', 'category', 'variety', 'abv', 'country', 'region', 'description', 'attributes', 'source']:
                assert values[key] == getattr(product, key)
            assert source['attributes']['리뷰'] == row['리뷰']
            assert source['attributes']['주종_원문'] == row['주종_원문']


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-1', '101', '40.001', 'abc'])
def test_invalid_abv_is_not_silently_rounded(value):
    with pytest.raises(ValueError):
        number(value, 'abv', 2, 100)


def test_invalid_and_duplicate_rows_reject_whole_import(tmp_path):
    path = tmp_path / 'bad.csv'
    path.write_text('id,name,category,abv\na,Alpha,맥주,5\na,Beta,맥주,5\nb,Invalid,맥주,101\nc,,맥주,5\n', encoding='utf-8-sig')
    report = import_catalog(path, session_factory=lambda: pytest.fail('invalid input must not write'))
    assert report['status'] == 'rejected'
    assert report['errors'] == 3
    assert [e['line'] for e in report['error_examples']] == [3, 4, 5]


def test_gold_malformed_json_is_reported(tmp_path):
    path = tmp_path / 'bad.csv'
    path.write_text('id,name,category,attributes\na,Alpha,맥주,not-json\n', encoding='utf-8')
    report = import_catalog(path, dry_run=True)
    assert report['status'] == 'rejected'
    assert report['error_examples'][0]['reason'] == 'invalid_attributes_json'


def test_missing_headers_are_rejected(tmp_path):
    path = tmp_path / 'bad.csv'
    path.write_text('name\nAlpha\n')
    with pytest.raises(ValueError, match='missing_required_csv_headers'):
        import_catalog(path, dry_run=True)


def test_database_unavailable_is_sanitized(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError
    from bottleuniverse import api
    class OfflineRepository:
        def count(self):
            raise OperationalError('sensitive-db-statement',{},Exception('sensitive-connection-detail'))
    monkeypatch.setattr(api,'ProductRepository',OfflineRepository)
    monkeypatch.setattr(api,'default_flavor_service',lambda:None)
    monkeypatch.setattr(api,'default_enricher',lambda:None)
    with TestClient(api.app) as client:
        health=client.get('/health')
        assert health.json()['dataset_error']=='catalog_unavailable'
        response=client.post('/lookup',json={'producer':'example'})
        assert response.status_code==503
        assert response.json()['error']['code']=='catalog_unavailable'
        assert 'sensitive' not in health.text+response.text
