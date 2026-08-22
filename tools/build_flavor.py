#!/usr/bin/env python3
"""향미 좌표계 학습 — 데이터셋 '설명(리뷰)'로 15차원 벡터를 만들어 UMAP을 fit,
flavor_embedder.pkl(좌표계)을 생성한다. 이 파일이 있어야 /flavor/position 과
조회 응답의 향미 좌표가 활성화된다(좌표계는 '한 번 fit → 신규는 transform').

사용 예:
  python tools/build_flavor.py                     # 전체, Stub 벡터라이저(오프라인·무료)
  python tools/build_flavor.py --sample 8000       # 무작위 표본 8천으로 fit(빠름·권장)
  python tools/build_flavor.py --limit 20000       # 앞 2만개만 로드
  python tools/build_flavor.py --vectorizer llm    # Claude로 벡터화(정밀·유료·느림)
  python tools/build_flavor.py --backend pca       # UMAP 대신 PCA
  python tools/build_flavor.py --out /경로/flavor_embedder.pkl

주의: --vectorizer llm 은 표본 1건당 API 1콜이다. 반드시 --sample 로 규모를 줄여 쓸 것.
"""
from __future__ import annotations
import argparse
import os
import random
import sys
import time

# backend/ 를 import 경로에 추가 (설치 없이 실행 가능하게)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bottleuniverse import config as C
from bottleuniverse.dataset import load_products
from bottleuniverse.pipeline import product_text
from bottleuniverse.flavor.vectorizer import StubVectorizer, default_vectorizer
from bottleuniverse.flavor.embedder import FlavorEmbedder
from bottleuniverse.flavor.service import FlavorService


def main() -> None:
    ap = argparse.ArgumentParser(prog="build_flavor")
    ap.add_argument("--data", default=C.DATASET_PATH, help="데이터셋 CSV 경로")
    ap.add_argument("--limit", type=int, default=None, help="로드 상한(디버깅)")
    ap.add_argument("--sample", type=int, default=None, help="fit에 쓸 무작위 표본 수")
    ap.add_argument("--vectorizer", choices=["stub", "llm"], default="stub")
    ap.add_argument("--backend", choices=["auto", "umap", "pca"], default="auto")
    ap.add_argument("--out", default=C.FLAVOR_MODEL_PATH, help="좌표계 저장 경로(.pkl)")
    args = ap.parse_args()

    t = time.time()
    products = load_products(args.data, "all", args.limit)
    print(f"① 데이터 로드: {len(products):,}종 in {time.time()-t:.1f}s")
    if not products:
        sys.exit("데이터셋이 비었습니다. --data 경로를 확인하세요.")

    if args.sample and args.sample < len(products):
        random.seed(C.FLAVOR_SEED)
        products = random.sample(products, args.sample)
        print(f"   표본 {len(products):,}종으로 좌표계 fit")

    vec = StubVectorizer() if args.vectorizer == "stub" else default_vectorizer()
    print(f"② 벡터화 (vectorizer={vec.name}): 설명→15차원")
    t = time.time()
    vectors = []
    for i, p in enumerate(products):
        vectors.append(vec.vectorize(product_text(p), p.category))
        if args.vectorizer == "llm" and (i + 1) % 50 == 0:
            print(f"   {i+1}/{len(products)} …")
    cov = sum(v.coverage for v in vectors) / len(vectors)
    print(f"   완료 in {time.time()-t:.1f}s (평균 언급 커버리지 {cov:.0%})")

    svc = FlavorService(
        vectorizer=vec,
        embedder=FlavorEmbedder(backend=args.backend, scaling=C.FLAVOR_SCALING,
                                n_neighbors=C.FLAVOR_NEIGHBORS, cube=C.FLAVOR_CUBE,
                                n_components=C.FLAVOR_DIMS, seed=C.FLAVOR_SEED),
        fill=C.FLAVOR_FILL, model_path=args.out,
    )
    print(f"③ 좌표계 fit + 저장 (fill={C.FLAVOR_FILL}, scaling={C.FLAVOR_SCALING}) …")
    t = time.time()
    info = svc.build_from_corpus(vectors, save=True)
    print(f"   완료 in {time.time()-t:.1f}s")
    print(f"\n✅ 좌표계 저장: {info.get('saved_to')}")
    print(f"   backend={info.get('backend')} count={info.get('count'):,} "
          f"cube=±{C.FLAVOR_CUBE} dims={C.FLAVOR_DIMS}")
    print("   → 이제 서버를 재기동하면 조회 응답과 /flavor/position 에 좌표가 실립니다.")


if __name__ == "__main__":
    main()
