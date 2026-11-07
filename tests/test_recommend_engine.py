"""추천 순위 계산 단위 테스트(DB 불필요)."""
from bottleuniverse.recommend.engine import RecommendSettings, compare, recommend, signature_axis
from bottleuniverse.reviews.repository import FlavorProfile

SETTINGS = RecommendSettings()


def profile(pid, category="위스키", brand=None, reviews=0, ai=1, **scores):
    return FlavorProfile(pid, pid.title(), brand or pid, category, {k: float(v) for k, v in scores.items()},
                         {k: 1 for k in scores}, reviews, ai)


BASE = profile("islay", peaty_smoky=10, finish=8, spicy=5, fruity=3)


def test_similarity_uses_only_common_axes_and_needs_three():
    near = profile("near", peaty_smoky=9, finish=7, spicy=5)
    rec = compare(BASE, near, SETTINGS)
    assert rec.common_axes == 3 and abs(rec.similarity - (1 - (1 + 1 + 0) / 3 / 10)) < 1e-9
    assert compare(BASE, profile("two", peaty_smoky=9, finish=7), SETTINGS) is None


def test_signature_axis_must_exist_and_be_close():
    assert signature_axis(BASE, SETTINGS) == "peaty_smoky"
    no_peat = profile("sherry", finish=8, spicy=5, fruity=3, sweetness=7)
    far_peat = profile("lightpeat", peaty_smoky=3, finish=8, spicy=5)
    assert compare(BASE, no_peat, SETTINGS) is None        # 가장 강한 특징 정보가 없음
    assert compare(BASE, far_peat, SETTINGS) is None       # 가장 강한 특징 차이 7 > 3
    mild = profile("mild", sweetness=5, fruity=5, body=5)
    assert signature_axis(mild, SETTINGS) is None           # 7점 이상 항목이 없으면 조건 없음


def test_trusted_products_come_first_and_reasons_explain_matches():
    trusted = profile("trusted", reviews=3, ai=0, peaty_smoky=8, finish=6, spicy=4)
    ai_only = profile("ai_only", peaty_smoky=10, finish=8, spicy=5, fruity=3)
    result = recommend(BASE, [BASE, ai_only, trusted], SETTINGS, limit=5)
    assert [rec.profile.product_id for rec in result] == ["trusted", "ai_only"]   # 기준 상품 제외, 리뷰 충분 우선
    assert result[0].trusted and not result[1].trusted
    assert result[1].similarity == 1.0
    assert [m.axis for m in result[1].reasons] == ["peaty_smoky", "finish", "spicy"]
    assert result[1].reason_text == "피트·스모키, 피니시(여운), 스파이시 점수가 비슷해요"


def test_brand_cap_cross_category_share_and_minimum_similarity():
    same = [profile(f"w{i}", brand="Same", peaty_smoky=10, finish=8, spicy=5) for i in range(3)]
    others = [profile(f"x{i}", peaty_smoky=9, finish=8, spicy=5 + i % 2) for i in range(5)]
    cross = [profile(f"c{i}", category="맥주", peaty_smoky=10, finish=8, spicy=5) for i in range(4)]
    far = profile("far", peaty_smoky=10, finish=0, spicy=0)              # 유사도 < 0.7
    result = recommend(BASE, same + others + cross + [far], SETTINGS, limit=6)
    ids = [rec.profile.product_id for rec in result]
    assert len(ids) == 6 and "far" not in ids
    assert sum(1 for rec in result if rec.profile.brand == "Same") == 2
    assert sum(1 for rec in result if rec.cross_category) == 2           # 6 × 0.34 → 2

    only_cross = recommend(BASE, cross, SETTINGS, limit=3)              # 같은 주종이 없으면 다른 주종으로 채움
    assert len(only_cross) == 3 and all(rec.cross_category for rec in only_cross)


def test_base_without_enough_axes_returns_nothing():
    assert recommend(profile("thin", sweetness=5, body=4), [BASE], SETTINGS) == []
