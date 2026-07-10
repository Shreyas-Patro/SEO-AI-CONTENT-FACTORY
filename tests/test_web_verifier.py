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
    mock_llm.return_value = {"parsed": {"status": "confirmed", "source_index": 0, "matched_quote": "confirming the claim"}}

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
    mock_llm.return_value = {"parsed": {"status": "unclear", "source_index": None, "matched_quote": ""}}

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
    """An LLM failure while judging one claim must not crash the whole batch."""
    mock_search.return_value = [{"link": "https://example.com/a", "title": "Example", "snippet": "some snippet"}]
    mock_fetch.return_value = "some fetched page text"
    mock_llm.side_effect = RuntimeError("simulated LLM failure")

    result = verify_claims_on_web(["claim one", "claim two"], tenant_id="alldoors")

    assert [r["status"] for r in result] == ["unclear", "unclear"]
    assert [r["claim_text"] for r in result] == ["claim one", "claim two"]
