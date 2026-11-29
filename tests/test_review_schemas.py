import pytest
from pydantic import TypeAdapter, ValidationError

from bottleuniverse.flavor.axes import AXES
from bottleuniverse.reviews.repository import FlavorAggregate, InvalidCursor, decode_cursor
from bottleuniverse.reviews.schemas import LongReviewIn, ReviewIn, ShortReviewIn

adapter = TypeAdapter(ReviewIn)


def test_short_review_keeps_zero_and_null_distinct():
    review = adapter.validate_python({"type": "short", "scores": {"sweet": 0, "acidity": None}})
    assert isinstance(review, ShortReviewIn)
    scores = review.scores.as_dict()
    assert list(scores) == AXES and scores["sweet"] == 0 and scores["acidity"] is None and scores["body"] is None


@pytest.mark.parametrize("scores", [{}, {"sweet": None}, {"sweet": 10.0}, {"sweet": False}, {"nope": 1}])
def test_short_review_requires_a_real_integer_score(scores):
    with pytest.raises(ValidationError):
        adapter.validate_python({"type": "short", "scores": scores})


def test_long_review_body_is_trimmed():
    review = adapter.validate_python({"type": "long", "body": "   스모키하고 달콤한 맛   "})
    assert isinstance(review, LongReviewIn) and review.body == "스모키하고 달콤한 맛"


def test_aggregate_average_is_sum_over_count():
    zeros = {axis: 0 for axis in AXES}
    aggregate = FlavorAggregate(sums={**zeros, "sweet": 21}, counts={**zeros, "sweet": 3},
                                user_review_count=2, ai_evaluation_count=1,
                                app_scored_review_count=2, external_scored_review_count=0, review_count=2)
    assert aggregate.average("sweet") == 7.0 and aggregate.average("acidity") is None


def test_malformed_cursor_is_rejected():
    with pytest.raises(InvalidCursor):
        decode_cursor("bm90LWEtY3Vyc29y")
