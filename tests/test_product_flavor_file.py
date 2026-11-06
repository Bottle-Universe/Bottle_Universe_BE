"""저장소에 포함된 상품 AI 향미 점수 파일의 형식 검사(DB 불필요)."""
import re
from collections import Counter
from pathlib import Path

from bottleuniverse.flavor.axes import AXES
from bottleuniverse.reviews.import_product_flavor import load_file

FILE = Path(__file__).resolve().parents[1] / "data/flavor/manual_product_flavor_v1.json"


def test_manual_file_shape_and_provenance():
    doc = load_file(FILE)
    assert doc["source_key"] == "description" and doc["prompt_version"] == "manual-session-v1"
    assert "Claude Code session" in doc["model_name"]
    assert Counter(item["category"] for item in doc["items"]) == {"위스키": 50, "와인": 50, "맥주": 50, "사케": 30}
    for item in doc["items"]:
        assert re.fullmatch(r"[0-9a-f]{64}", item["input_hash"]), item["product_id"]
        axes = [flavor["axis"] for flavor in item["flavors"]]
        assert len(axes) == len(set(axes)) and set(axes) <= set(AXES), item["product_id"]
        for flavor in item["flavors"]:
            assert type(flavor["score"]) is int and 0 <= flavor["score"] <= 10
            assert isinstance(flavor["evidence"], str) and len(flavor["evidence"].strip()) >= 2


def test_manual_file_spot_checks():
    items = {item["product_id"]: {f["axis"]: f["score"] for f in item["flavors"]} for item in load_file(FILE)["items"]}
    assert items["whisky_wd_0163"]["peaty_smoky"] >= 9          # Laphroaig 10
    assert items["whisky_1244"]["peaty_smoky"] == 0             # Dalwhinnie 15: "it isn't smoky"
    assert items["beer_1308"]["carbonation"] >= 8               # Asahi Super Dry
    assert items["wine_088077"]["acidity"] >= 7                 # Dr. Loosen dry Riesling
    assert items["beer_1019"] == {}                             # Corona: 설명에 향미 근거 없음
