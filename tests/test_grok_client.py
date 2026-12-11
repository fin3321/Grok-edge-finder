import io
import json
import urllib.error
import urllib.request

import pytest

from grok_edge_finder.briefing import briefing_facts, offline_briefing
from grok_edge_finder.grok_client import (
    BRIEFING_SCHEMA,
    XAI_CHAT_COMPLETIONS_URL,
    GrokError,
    build_chat_body,
    explain_opportunities,
)


FACTS = {
    "bankroll": 1000,
    "kelly_fraction": 0.25,
    "min_ev_percent": 1,
    "devig": "proportional",
    "sharp_book": "pinnacle",
    "arbitrage_hidden": 0,
    "plus_ev_hidden": 0,
    "notes": ["Stakes are alternatives."],
    "arbitrage": [
        {
            "event": "Kansas City Chiefs @ Buffalo Bills",
            "sport": "NFL",
            "commence_time": "2026-12-13T18:00:00Z",
            "way": 2,
            "implied_sum": 0.9529,
            "roi": 0.0494,
            "profit": 49.41,
            "bankroll": 1000,
            "legs": [
                {
                    "outcome": "Buffalo Bills",
                    "book": "FanDuel",
                    "decimal_odds": 2.15,
                    "american_odds": 115,
                    "stake": 488.1,
                    "last_update": None,
                }
            ],
        }
    ],
    "plus_ev": [],
}


def _completion(content: str) -> bytes:
    return json.dumps(
        {
            "choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 80},
        }
    ).encode()


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_chat_body_targets_structured_output() -> None:
    body = build_chat_body(FACTS, model="grok-4.7")
    assert body["model"] == "grok-4.7"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == BRIEFING_SCHEMA
    assert body["response_format"]["json_schema"]["strict"] is True
    user = body["messages"][1]["content"]
    assert "Kansas City Chiefs @ Buffalo Bills" in user
    assert "FanDuel" in user
    assert body["reasoning_effort"] == "low"


def test_explain_opportunities_posts_to_xai_and_parses_json() -> None:
    seen: dict[str, object] = {}

    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["timeout"] = timeout
        payload = json.loads(request.data.decode())
        seen["model"] = payload["model"]
        assert payload["response_format"]["json_schema"]["name"] == "edge_briefing"
        content = json.dumps(
            {
                "headline": "One arbitrage cleared.",
                "briefs": [
                    {
                        "label": "Chiefs @ Bills",
                        "explanation": "The two best prices imply less than 100 percent.",
                        "main_risk": "A book can pull the line before both bets are in.",
                    }
                ],
                "caveats": [
                    "Books limit accounts.",
                    "Lines move.",
                    "Bets can be voided.",
                ],
            }
        )
        return _Response(_completion(content))

    briefing = explain_opportunities(
        FACTS,
        api_key="xai-test-key",
        model="grok-4.7",
        timeout=12,
        opener=opener,
    )
    assert seen["url"] == XAI_CHAT_COMPLETIONS_URL
    assert seen["auth"] == "Bearer xai-test-key"
    assert seen["timeout"] == 12
    assert seen["model"] == "grok-4.7"
    assert briefing["source"] == "grok"
    assert briefing["headline"] == "One arbitrage cleared."
    assert briefing["usage"]["completion_tokens"] == 80
    assert "xai-test-key" not in json.dumps(briefing)


def test_reasoning_effort_is_retried_once_when_the_model_rejects_it() -> None:
    calls: list[dict[str, object]] = []

    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        payload = json.loads(request.data.decode())
        calls.append(payload)
        if len(calls) == 1:
            raise urllib.error.HTTPError(
                request.full_url,
                400,
                "Bad Request",
                hdrs=None,
                fp=io.BytesIO(b'{"error":"reasoning_effort is not supported for this model"}'),
            )
        content = json.dumps(
            {
                "headline": "Retried.",
                "briefs": [],
                "caveats": ["Limits.", "Line moves.", "Voids."],
            }
        )
        return _Response(_completion(content))

    briefing = explain_opportunities(FACTS, api_key="xai-test-key", opener=opener)
    assert len(calls) == 2
    assert "reasoning_effort" in calls[0]
    assert "reasoning_effort" not in calls[1]
    assert briefing["headline"] == "Retried."


def test_unrelated_api_error_is_not_retried_and_hides_the_key() -> None:
    calls = {"n": 0}

    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        calls["n"] += 1
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"error":"Incorrect API key"}'),
        )

    with pytest.raises(GrokError) as caught:
        explain_opportunities(FACTS, api_key="xai-test-key", opener=opener)
    assert calls["n"] == 1
    assert "xai-test-key" not in str(caught.value)
    assert "401" in str(caught.value)


def test_invalid_briefing_json_raises() -> None:
    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        return _Response(_completion("not json"))

    with pytest.raises(GrokError):
        explain_opportunities(FACTS, api_key="xai-test-key", opener=opener)


def test_offline_briefing_uses_the_numbers_and_does_not_claim_to_be_grok() -> None:
    briefing = offline_briefing(FACTS)
    text = json.dumps(briefing)
    assert "FanDuel" in text
    assert "49.41" in text
    assert "locally" in text.lower() or "not" in briefing["caveats"][0].lower()
    assert len(briefing["caveats"]) >= 3
    facts = briefing_facts(
        {
            "bankroll": 1000,
            "kelly_fraction": 0.25,
            "min_ev": 0.01,
            "devig": "proportional",
            "sharp_book": "pinnacle",
            "arbitrage_hidden": 0,
            "plus_ev_hidden": 1,
            "arbitrage": [],
            "plus_ev": [
                {
                    "event": "Away @ Home",
                    "sport_title": "NBA",
                    "sport_key": "basketball_nba",
                    "commence_time": "2026-12-07T00:30:00Z",
                    "outcome": "Away",
                    "book": "FanDuel",
                    "decimal_odds": 2.0,
                    "american_odds": 100,
                    "fair_probability": 0.55,
                    "fair_source": "pinnacle",
                    "ev": 0.1,
                    "stake": 12.3456,
                    "last_update": None,
                }
            ],
        }
    )
    assert facts["plus_ev"][0]["stake"] == 12.35
    assert facts["plus_ev_hidden"] == 1
