import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch
from agents.web_verifier import verify_claims_on_web, generate_correction


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_confirmed(mock_search, mock_fetch, mock_llm):
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "snippet text"}]
    mock_fetch.return_value = "Full page text confirming the claim in detail."
    mock_llm.return_value = {"parsed": {"results": [
        {"status": "confirmed", "source_index": 0, "matched_quote": "confirming the claim"},
    ]}}

    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")

    assert len(result) == 1
    assert result[0]["claim_text"] == "some claim"
    assert result[0]["status"] == "confirmed"
    assert result[0]["source_url"] == "https://example.com/a"
    assert result[0]["matched_quote"] == "confirming the claim"


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_falls_back_to_snippet_when_fetch_fails(mock_search, mock_fetch, mock_llm):
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "the actual snippet"}]
    mock_fetch.return_value = ""  # every fetch failed
    mock_llm.return_value = {"parsed": {"results": [
        {"status": "unclear", "source_index": None, "matched_quote": ""},
    ]}}

    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")

    assert result[0]["status"] == "unclear"
    call_args = mock_llm.call_args
    assert "the actual snippet" in call_args[0][0]


@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_returns_unclear_with_no_search_results(mock_search):
    mock_search.return_value = []
    result = verify_claims_on_web(["some claim"], tenant_id="alldoors")
    assert result[0]["status"] == "unclear"
    assert result[0]["source_url"] == ""


def test_verify_claims_on_web_preserves_input_order_and_count():
    with patch("agents.web_verifier._search_web_for_claim", return_value=[]):
        result = verify_claims_on_web(["claim one", "claim two", "claim three"])
    assert [r["claim_text"] for r in result] == ["claim one", "claim two", "claim three"]


@patch("agents.web_verifier.call_llm_json")
def test_verify_claims_on_web_with_no_evidence_skips_llm_call_entirely(mock_llm):
    """A claim with zero search results/evidence should never consume an LLM call."""
    with patch("agents.web_verifier._search_web_for_claim", return_value=[]):
        result = verify_claims_on_web(["claim one", "claim two"])
    assert [r["status"] for r in result] == ["unclear", "unclear"]
    mock_llm.assert_not_called()


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_batches_multiple_claims_into_one_llm_call(mock_search, mock_fetch, mock_llm):
    """Up to 5 claims with evidence should be judged in a single LLM call, not one per claim."""
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "some snippet"}]
    mock_fetch.return_value = "some fetched page text"
    mock_llm.return_value = {"parsed": {"results": [
        {"status": "confirmed", "source_index": 0, "matched_quote": "quote A"},
        {"status": "contradicted", "source_index": 0, "matched_quote": "quote B"},
        {"status": "unclear", "source_index": None, "matched_quote": ""},
    ]}}

    result = verify_claims_on_web(["claim A", "claim B", "claim C"])

    assert mock_llm.call_count == 1
    assert [r["status"] for r in result] == ["confirmed", "contradicted", "unclear"]
    assert [r["claim_text"] for r in result] == ["claim A", "claim B", "claim C"]


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_splits_into_multiple_batches_over_batch_size(mock_search, mock_fetch, mock_llm):
    """More than _JUDGE_BATCH_SIZE (5) claims should split across multiple LLM calls."""
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "some snippet"}]
    mock_fetch.return_value = "some fetched page text"

    def _fake_llm(prompt, **kwargs):
        n_claims = prompt.count("CLAIM ")
        return {"parsed": {"results": [
            {"status": "unclear", "source_index": None, "matched_quote": ""} for _ in range(n_claims)
        ]}}
    mock_llm.side_effect = _fake_llm

    claims = [f"claim {i}" for i in range(7)]
    result = verify_claims_on_web(claims)

    assert mock_llm.call_count == 2  # 5 + 2
    assert len(result) == 7
    assert [r["claim_text"] for r in result] == claims


@patch("agents.web_verifier.call_llm_json")
def test_generate_correction_returns_corrected_text(mock_llm):
    mock_llm.return_value = {"parsed": {"corrected_text": "60 square metres under complying development"}}
    result = generate_correction("claim", "90 square metres", "60 square metres per the source")
    assert result == "60 square metres under complying development"


def test_generate_correction_returns_empty_without_source_quote():
    assert generate_correction("claim", "matched", "") == ""


@patch("agents.web_verifier.call_llm_json")
def test_generate_correction_returns_empty_when_llm_call_raises(mock_llm):
    """An LLM failure (rate limit, billing, network) must degrade to '', not raise."""
    mock_llm.side_effect = RuntimeError("simulated LLM failure")
    result = generate_correction("claim", "matched", "a real source quote")
    assert result == ""


@patch("agents.web_verifier.call_llm_json")
@patch("agents.web_verifier._fetch_page_text")
@patch("agents.web_verifier._search_web_for_claim")
def test_verify_claims_on_web_degrades_to_unclear_when_judge_llm_call_raises(mock_search, mock_fetch, mock_llm):
    """An LLM failure while judging a batch must not crash the whole review."""
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "some snippet"}]
    mock_fetch.return_value = "some fetched page text"
    mock_llm.side_effect = RuntimeError("simulated LLM failure")

    result = verify_claims_on_web(["claim one", "claim two"], tenant_id="alldoors")

    assert [r["status"] for r in result] == ["unclear", "unclear"]
    assert [r["claim_text"] for r in result] == ["claim one", "claim two"]
