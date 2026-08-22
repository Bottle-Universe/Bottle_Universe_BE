"""CLI — 데모 실행 또는 단건 조회.

  python -m bottleuniverse --data 주류_통합_데이터셋.csv            # 데모
  python -m bottleuniverse --producer Macallan --expression "Fine Oak" --age 17 --json
"""
from __future__ import annotations
import argparse
import json
import time

from .config import DATASET_PATH
from .models import LabelExtraction
from .pipeline import LookupService

DEMOS = [
    ("위스키 — 정상 인식",
     LabelExtraction(producer="Macallan", expression="Fine Oak", age="17yr")),
    ("위스키 — 한글 라벨 별칭 정규화",
     LabelExtraction(producer="라프로익", age="10년", cask="버번")),
    ("와인 — 빈티지+품종",
     LabelExtraction(producer="Rainstorm", expression="Pinot Gris", vintage="2013")),
    ("맥주 — 스타일 인식",
     LabelExtraction(producer="Long Trail", expression="Ale", abv=5.0)),
    ("사케 — CJK 라벨",
     LabelExtraction(producer="男山")),
    ("MISS — 미등록 술",
     LabelExtraction(producer="Ki One", expression="Tiger Edition", age="3")),
]


def _show(title, ex, res):
    print(f"\n{'='*70}\n▶ {title}")
    print(f"  status={res['status']}")
    if res["status"] == "HIT":
        p = res["product"]
        print(f"  → [{res['score']}] {p['name']} | {p['variety']} | "
              f"{p['country']} {p['region']} | 근거={res['why']}")
    elif res["status"] == "AMBIGUOUS":
        for i, c in enumerate(res["candidates"], 1):
            print(f"     {i}. {c['score']}  {c['product']['name']}")
    else:
        w = res.get("web_result")
        print(f"  → MISS(로컬 {res['top_local_score']}) → 웹폴백 "
              f"{w['name'] if w else None}")


def main():
    ap = argparse.ArgumentParser(prog="bottleuniverse")
    ap.add_argument("--data", default=DATASET_PATH)
    ap.add_argument("--category", default="all")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--producer"); ap.add_argument("--expression")
    ap.add_argument("--age"); ap.add_argument("--abv", type=float)
    ap.add_argument("--cask"); ap.add_argument("--vintage")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    t0 = time.time()
    svc = LookupService(dataset_path=args.data, category=args.category,
                        limit=args.limit)
    if not args.json:
        print(f"인덱스 빌드: {svc.size}종 in {time.time()-t0:.2f}s")

    single = any([args.producer, args.expression, args.age,
                  args.abv, args.cask, args.vintage])
    if single:
        ex = LabelExtraction(producer=args.producer, expression=args.expression,
                             age=args.age, abv=args.abv, cask=args.cask,
                             vintage=args.vintage)
        res = svc.lookup(ex)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            _show("단건 조회", ex, res)
        return

    for title, ex in DEMOS:
        _show(title, ex, svc.lookup(ex))


if __name__ == "__main__":
    main()
