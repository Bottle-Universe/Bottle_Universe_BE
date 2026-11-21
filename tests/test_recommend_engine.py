"""추천 순위 계산 단위 테스트(DB 불필요)."""
from dataclasses import replace

from bottleuniverse.recommend.engine import (RecommendSettings, TasteSpace, compare, level, recommend,
                                             signature_axis)
from bottleuniverse.reviews.repository import FlavorProfile

SETTINGS = RecommendSettings()


def profile(pid, category="위스키", brand=None, reviews=0, ai=1, **scores):
    return FlavorProfile(pid, pid.title(), brand or pid, category, {k: float(v) for k, v in scores.items()},
                         {k: 1 for k in scores}, reviews, ai)


def raw_space():
    """표본이 적어 원래 점수 / 10을 쓰는 공간(백분위 계산 전 단계 확인용)."""
    return TasteSpace([], min_samples=30)


BASE = profile("islay", peat_smoky=10, finish=8, spicy=5, fruity=3)


def test_percentile_is_relative_to_category_and_falls_back_on_small_samples():
    whiskies = [profile(f"w{i}", body=v) for i, v in enumerate([2, 4, 6, 8])]
    wines = [profile(f"r{i}", category="와인", body=v) for i, v in enumerate([1, 2, 3, 4])]
    space = TasteSpace(whiskies + wines, min_samples=4)
    assert space.percentile("위스키", "body", 6) == 0.625        # 2·4 아래, 6 동점 → (2 + 0.5) / 4
    assert space.percentile("와인", "body", 4) == 0.875          # 와인 안에서는 바디 4가 높은 편
    assert space.percentile("맥주", "body", 7) == 0.7            # 표본 부족 → 원래 점수 / 10
    assert level(0.9) == "높음" and level(0.5) == "보통" and level(0.1) == "낮음"


def test_similarity_needs_three_common_axes_and_drops_structural_axes_across_categories():
    space = raw_space()
    near = profile("near", peat_smoky=9, finish=7, spicy=5)
    rec = compare(BASE, near, SETTINGS, space)
    assert rec.common_axes == 3 and abs(rec.similarity - (1 - (0.1 + 0.1 + 0) / 3)) < 1e-9
    assert compare(BASE, profile("two", peat_smoky=9, finish=7), SETTINGS, space) is None
    wine_base = profile("red", category="와인", fruity=7, body=6, tannin=8, alcohol=6, acidity=5)
    whisky = profile("dram", fruity=7, body=6, tannin=2, alcohol=9, sweet=4)
    assert compare(wine_base, whisky, SETTINGS, space) is None          # 탄닌·알코올 제외 → 공통 2개(과일향·바디)
    whisky_more = profile("dram2", fruity=7, body=6, acidity=5, tannin=2, alcohol=9)
    cross = compare(wine_base, whisky_more, SETTINGS, space)
    assert cross.cross_category and cross.common_axes == 3 and cross.similarity == 1.0


def test_signature_uses_taste_axes_only_and_must_be_close():
    space = raw_space()
    positions = space.positions(BASE)
    assert signature_axis(BASE, positions, SETTINGS) == "peat_smoky"
    tannic = profile("tannic", category="와인", tannin=10, fruity=6, body=5, acidity=4)
    assert signature_axis(tannic, space.positions(tannic), SETTINGS) is None   # 탄닌은 대표 특징에서 제외
    no_peat = profile("sherry", finish=8, spicy=5, fruity=3, sweet=7)
    far_peat = profile("lightpeat", peat_smoky=3, finish=8, spicy=5)
    assert compare(BASE, no_peat, SETTINGS, space) is None
    assert compare(BASE, far_peat, SETTINGS, space) is None


def test_reasons_prefer_shared_high_axes_and_keep_raw_scores():
    space = raw_space()
    smoky = profile("smoky", peat_smoky=9, finish=8, spicy=5, fruity=3, tannin=4)
    base = profile("base", peat_smoky=10, finish=8, spicy=5, fruity=3, tannin=4)
    rec = compare(base, smoky, SETTINGS, space)
    assert [m.axis for m in rec.reasons] == ["peat_smoky", "finish", "spicy"]
    first = rec.reasons[0]
    assert (first.base, first.candidate, first.base_level, first.candidate_level) == (10.0, 9.0, "높음", "높음")
    assert rec.reason_text == "피트·스모키, 피니시(여운), 스파이시 수준이 비슷해요"


def test_similarity_leads_ranking_and_trusted_products_get_a_small_bonus():
    space = raw_space()
    trusted_far = profile("trusted_far", reviews=3, ai=0, peat_smoky=8, finish=6, spicy=4)
    ai_exact = profile("ai_exact", peat_smoky=10, finish=8, spicy=5, fruity=3)
    ai_close = profile("ai_close", peat_smoky=10, finish=8, spicy=5, fruity=4)
    trusted_close = profile("trusted_close", reviews=5, ai=0, peat_smoky=10, finish=8, spicy=5, fruity=4)
    result = recommend(BASE, [BASE, trusted_far, ai_exact, ai_close, trusted_close], SETTINGS, 5, space)
    ids = [rec.profile.product_id for rec in result]
    assert ids[0] == "trusted_close" and ids.index("ai_exact") < ids.index("trusted_far")   # 유사도 중심
    assert ids.index("trusted_close") < ids.index("ai_close")                              # 동일 유사도면 리뷰 충분 우선
    no_bonus = recommend(BASE, [ai_close, trusted_close], replace(SETTINGS, trust_bonus=0.0), 5, space)
    assert [r.profile.product_id for r in no_bonus][0] == "trusted_close"                  # 동점은 리뷰 수로


def test_brand_cap_cross_category_share_and_minimum_similarity():
    space = raw_space()
    same = [profile(f"w{i}", brand="Same", peat_smoky=10, finish=8, spicy=5) for i in range(3)]
    others = [profile(f"x{i}", peat_smoky=9, finish=8, spicy=5 + i % 2) for i in range(5)]
    cross = [profile(f"c{i}", category="맥주", peat_smoky=10, finish=8, spicy=5) for i in range(4)]
    far = profile("far", peat_smoky=10, finish=0, spicy=0)
    result = recommend(BASE, same + others + cross + [far], SETTINGS, 6, space)
    ids = [rec.profile.product_id for rec in result]
    assert len(ids) == 6 and "far" not in ids
    assert sum(1 for rec in result if rec.profile.brand == "Same") == 2
    assert sum(1 for rec in result if rec.cross_category) == 2           # 6 × 0.34 → 2
    only_cross = recommend(BASE, cross, SETTINGS, 3, space)
    assert len(only_cross) == 3 and all(rec.cross_category for rec in only_cross)


def test_base_without_enough_axes_returns_nothing():
    assert recommend(profile("thin", sweet=5, body=4), [BASE], SETTINGS) == []
