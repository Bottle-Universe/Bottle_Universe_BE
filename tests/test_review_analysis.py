"""긴 리뷰 분석기 단위 테스트. 실제 Claude API를 호출하지 않는다."""
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from bottleuniverse.flavor.axes import AXES
from bottleuniverse.reviews.analysis import (OUTPUT_SCHEMA, AnalysisError, AnalyzerUnavailable,
                                             ClaudeReviewAnalyzer, ground_scores)

BODY = "꿀처럼 달고   은은한 Vanilla 향. 탄산은 전혀 없어요."


def raw(**items):
    return {"flavors": [{"axis": axis, "score": score, "evidence": quote} for axis, (score, quote) in items.items()]}


def test_only_scores_quoted_from_the_review_are_kept():
    result = ground_scores(BODY, raw(
        sweetness=(7, "꿀처럼 달고"),
        woody_vanilla=(6, "은은한 vanilla 향"),     # 공백·대소문자 차이는 허용
        carbonation=(0, "탄산은 전혀 없어요"),      # 0은 근거가 있는 '특성 없음'
        peaty_smoky=(8, "스모키한 피트"),           # 본문에 없는 인용 → 버림
        body=(5, None),                             # 근거 없는 점수 → 버림
    ))
    assert result.scores["sweetness"] == 7 and result.scores["woody_vanilla"] == 6 and result.scores["carbonation"] == 0
    assert result.scores["peaty_smoky"] is None and result.scores["body"] is None and result.scores["acidity"] is None
    assert sorted(result.dropped_axes) == ["body", "peaty_smoky"]
    assert set(result.evidence) == {"sweetness", "woody_vanilla", "carbonation"}


def test_empty_list_means_no_flavor_and_duplicates_keep_the_first():
    assert all(v is None for v in ground_scores(BODY, {"flavors": []}).scores.values())
    result = ground_scores(BODY, {"flavors": [{"axis": "sweetness", "score": 7, "evidence": "꿀처럼 달고"},
                                              {"axis": "sweetness", "score": 2, "evidence": "꿀처럼 달고"}]})
    assert result.scores["sweetness"] == 7


@pytest.mark.parametrize("bad", [raw(sweetness=(11, "꿀처럼 달고")), raw(sweetness=(True, "꿀처럼 달고")),
                                 raw(sweetness=("7", "꿀처럼 달고")), raw(unknown_axis=(3, "꿀처럼 달고")),
                                 {"sweetness": {"score": 1, "evidence": "꿀"}}, {"flavors": ["x"]}, []])
def test_malformed_output_is_rejected(bad):
    with pytest.raises(AnalysisError) as error:
        ground_scores(BODY, bad)
    assert error.value.code == "invalid_llm_output" and not error.value.retryable


def _count_unions(node):
    if isinstance(node, dict):
        own = int("anyOf" in node or "oneOf" in node or isinstance(node.get("type"), list))
        return own + sum(_count_unions(v) for v in node.values())
    if isinstance(node, list):
        return sum(_count_unions(v) for v in node)
    return 0


def test_schema_fits_structured_output_limits():
    item = OUTPUT_SCHEMA["properties"]["flavors"]["items"]
    assert item["properties"]["axis"]["enum"] == AXES and item["additionalProperties"] is False
    assert _count_unions(OUTPUT_SCHEMA) <= 16  # Anthropic: union 타입 파라미터 16개 한도


class FakeMessages:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def client_for(outcome):
    messages = FakeMessages(outcome)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def response(payload, stop_reason="end_turn", model="claude-opus-5-5"):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return SimpleNamespace(stop_reason=stop_reason, model=model, content=[SimpleNamespace(type="text", text=text)])


def test_claude_request_uses_structured_output_and_records_serving_model():
    client, messages = client_for(response(raw(sweetness=(7, "꿀처럼 달고")), model="claude-opus-4-8"))
    result = ClaudeReviewAnalyzer("claude-opus-5-5", client=client).analyze(BODY, "위스키")
    assert result.scores["sweetness"] == 7 and result.model_name == "claude-opus-4-8"
    assert result.prompt_version == "review-flavor-v2"
    call = messages.calls[0]
    assert call["model"] == "claude-opus-5-5" and "tool_choice" not in call and "tools" not in call
    assert call["output_config"]["format"] == {"type": "json_schema", "schema": OUTPUT_SCHEMA}
    assert call["fallbacks"] == "default" and call["betas"] == ["server-side-fallback-2026-07-01"]
    assert "<review>\n" + BODY + "\n</review>" in call["messages"][0]["content"] and "위스키" in call["messages"][0]["content"]


REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(cls, code):
    return cls("error", response=httpx.Response(code, request=REQUEST), body=None)


@pytest.mark.parametrize("outcome,code,retryable", [
    (response({}, stop_reason="refusal"), "llm_refusal", False),
    (response({}, stop_reason="max_tokens"), "invalid_llm_output", False),
    (response("not json"), "invalid_llm_output", False),
    (status_error(anthropic.RateLimitError, 429), "llm_rate_limited", True),
    (status_error(anthropic.InternalServerError, 500), "llm_unavailable", True),
    (status_error(anthropic.BadRequestError, 400), "llm_bad_request", False),
    (anthropic.APITimeoutError(request=REQUEST), "llm_connection_error", True),
])
def test_failures_are_classified(outcome, code, retryable):
    client, _ = client_for(outcome)
    with pytest.raises(AnalysisError) as error:
        ClaudeReviewAnalyzer("claude-opus-5-5", client=client).analyze(BODY)
    assert (error.value.code, error.value.retryable) == (code, retryable)


@pytest.mark.parametrize("cls,code", [(anthropic.AuthenticationError, 401), (anthropic.NotFoundError, 404)])
def test_configuration_errors_stop_the_worker(cls, code):
    client, _ = client_for(status_error(cls, code))
    with pytest.raises(AnalyzerUnavailable):
        ClaudeReviewAnalyzer("claude-opus-5-5", client=client).analyze(BODY)


def test_gateway_mode_omits_anthropic_only_fallback_and_reads_prose_json():
    payload = json.dumps(raw(sweetness=(7, "꿀처럼 달고")), ensure_ascii=False)
    wrapped = response(f"분석 결과입니다.\n```json\n{payload}\n```", model="anthropic/claude-opus-5.5")
    client, messages = client_for(wrapped)
    result = ClaudeReviewAnalyzer("anthropic/claude-opus-5.5", client=client, server_fallback=False).analyze(BODY)
    assert result.scores["sweetness"] == 7 and result.model_name == "anthropic/claude-opus-5.5"
    assert "fallbacks" not in messages.calls[0] and "betas" not in messages.calls[0]
    assert "output_config" in messages.calls[0]


def test_gateway_settings_configure_the_sdk_client(monkeypatch):
    from bottleuniverse.reviews import config
    from bottleuniverse.reviews.analysis import default_analyzer

    monkeypatch.setenv("REVIEW_ANALYSIS_BASE_URL", "https://api.bizrouter.ai")
    monkeypatch.setenv("BIZROUTER_API_KEY", "sk-br-v1-test-only")
    monkeypatch.setenv("REVIEW_ANALYSIS_SERVER_FALLBACK", "false")
    monkeypatch.setenv("REVIEW_ANALYSIS_MODEL", "anthropic/claude-opus-5.5")
    config.get_review_settings.cache_clear()
    try:
        analyzer = default_analyzer()
    finally:
        config.get_review_settings.cache_clear()
    assert str(analyzer.client.base_url).rstrip("/") == "https://api.bizrouter.ai"
    assert analyzer.client.api_key == "sk-br-v1-test-only" and analyzer.server_fallback is False
    assert analyzer.model == "anthropic/claude-opus-5.5"
    assert "sk-br-v1-test-only" not in repr(config.ReviewSettings(_env_file=None))
