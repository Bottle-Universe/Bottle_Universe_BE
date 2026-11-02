"""Read-only catalog verification; disables AI calls for repeatable measurements.

python tools/verify_catalog.py --report reports/catalog-api-check.json [--legacy-csv FILE]
"""
import argparse
import json
import math
import statistics
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from bottleuniverse import api
from bottleuniverse.database import engine
from bottleuniverse.models import LabelExtraction
from bottleuniverse.pipeline import LookupService

QUERIES = [
    {'producer':'Macallan','expression':'Fine Oak','age':'17'},
    {'producer':'라프로익','age':'10','cask':'버번'},
    {'producer':'Rainstorm','expression':'Pinot Gris','vintage':'2013'},
    {'producer':'Long Trail','expression':'Ale','abv':5},
    {'producer':'男山'},
    {'producer':'nonexistentbottlexyz'},
]


def summary(result):
    if result.get('product'):
        ids = [result['product']['id']]
    else:
        ids = [r['product']['id'] for r in result.get('candidates', [])]
    return {'status': result['status'], 'ids': ids, 'score': result.get('score')}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--legacy-csv',type=Path)
    parser.add_argument('--repeats',type=int,default=5)
    args=parser.parse_args()
    if args.repeats < 1:
        parser.error('repeats must be positive')
    # Only DB lookup timing is measured. No external provider may be invoked.
    api.default_enricher=lambda: None
    api.default_flavor_service=lambda: None
    latencies=[]
    results=[]
    with TestClient(api.app) as client:
        health=client.get('/health').json()
        assert health['status']=='ok', health
        for query in QUERIES:
            warmup=client.post('/lookup',json=query)
            assert warmup.status_code==200
            for _ in range(args.repeats):
                start=time.perf_counter()
                response=client.post('/lookup',json=query)
                latencies.append((time.perf_counter()-start)*1000)
                assert response.status_code==200
            results.append({'query':query,'database':summary(response.json())})
        assert client.post('/lookup',json={}).json()['status']=='MISS'
    latencies.sort()
    report={'dataset_size':health['dataset_size'],'ai_disabled':True,'requests':len(latencies),
            'p50_ms':round(statistics.median(latencies),3),
            'p95_ms':round(latencies[math.ceil(len(latencies)*.95)-1],3),'queries':results}
    with engine.connect() as db:
        report['database']={
            'products':db.scalar(text('SELECT count(*) FROM products')),
            'sources':db.scalar(text('SELECT count(*) FROM product_sources')),
            'missing_abv':db.scalar(text('SELECT count(*) FROM products WHERE abv IS NULL')),
            'search_statistics_corpus':db.scalar(text("SELECT corpus_size FROM product_term_stats WHERE token=''")),
            'migration':db.scalar(text('SELECT version_num FROM alembic_version'))}
    if args.legacy_csv:
        baseline=LookupService(dataset_path=str(args.legacy_csv),flavor=None)
        for item in results:
            old=summary(baseline.lookup(LabelExtraction(**item['query'])))
            item.update(legacy=old,equal=(old==item['database']))
        report['legacy_equal_queries']=sum(item['equal'] for item in results)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':
    main()
