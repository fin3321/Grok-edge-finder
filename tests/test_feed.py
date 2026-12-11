import io
import json
import urllib.error
import urllib.request

import pytest

from grok_edge_finder.feed import (
    OddsApiError,
    build_odds_url,
    fetch_odds,
    parse_events,
)


def test_build_odds_url_uses_regions_and_keeps_the_key_off_the_query() -> None:
    url = build_odds_url(
        sport="basketball_nba",
        market="h2h",
        regions="us,eu",
        books=None,
    )
    assert url.startswith("https://api.the-odds-api.com/v4/sports/basketball_nba/odds/?")
    assert "regions=us%2Ceu" in url or "regions=us,eu" in url
    assert "oddsFormat=decimal" in url
    assert "markets=h2h" in url
    assert "apiKey" not in url
    assert "secret" not in url


def test_build_odds_url_books_replace_regions() -> None:
    url = build_odds_url(
        sport="americanfootball_nfl",
        market="h2h",
        regions="us",
        books="draftkings,pinnacle",
    )
    assert "bookmakers=draftkings%2Cpinnacle" in url or "bookmakers=draftkings,pinnacle" in url
    assert "regions=" not in url


def test_build_odds_url_rejects_injection() -> None:
    with pytest.raises(ValueError):
        build_odds_url(sport="../admin", market="h2h", regions="us", books=None)


class _Response:
    def __init__(self, body: bytes, headers: dict[str, str]) -> None:
        self._body = body
        self.headers = headers

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_fetch_odds_sends_the_key_as_a_header_and_reads_quota() -> None:
    seen: dict[str, str] = {}

    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        seen["url"] = request.full_url
        seen["key"] = request.get_header("X-api-key") or ""
        assert timeout == 15
        body = json.dumps([{"id": "1", "bookmakers": []}]).encode()
        return _Response(
            body,
            {
                "x-requests-remaining": "488",
                "x-requests-used": "12",
                "x-requests-last": "1",
            },
        )

    payload, usage = fetch_odds(
        sport="americanfootball_ncaaf",
        api_key="secret-key",
        timeout=15,
        opener=opener,
    )
    assert payload == [{"id": "1", "bookmakers": []}]
    assert seen["key"] == "secret-key"
    assert "secret-key" not in seen["url"]
    assert usage.requests_remaining == 488
    assert usage.requests_used == 12
    assert usage.requests_last == 1


def test_fetch_odds_error_does_not_echo_the_key() -> None:
    def opener(request: urllib.request.Request, timeout: float = 0) -> _Response:
        raise urllib.error.HTTPError(
            request.full_url,
            401,
            "Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"message":"Usage quota has been reached"}'),
        )

    with pytest.raises(OddsApiError) as caught:
        fetch_odds(sport="basketball_nba", api_key="secret-key", opener=opener)
    message = str(caught.value)
    assert "secret-key" not in message
    assert "quota" in message


def test_parse_american_wrapper_and_skip_a_bad_price() -> None:
    payload = {
        "odds_format": "american",
        "events": [
            {
                "id": "g1",
                "sport_key": "americanfootball_nfl",
                "sport_title": "NFL",
                "commence_time": "2026-12-13T18:00:00Z",
                "home_team": "Home",
                "away_team": "Away",
                "bookmakers": [
                    {
                        "key": "draftkings",
                        "title": "DraftKings",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Away", "price": 150},
                                    {"name": "Home", "price": -120},
                                ],
                            },
                            {
                                "key": "spreads",
                                "outcomes": [
                                    {"name": "Away", "price": -110, "point": 3.5},
                                    {"name": "Home", "price": -110, "point": -3.5},
                                ],
                            },
                        ],
                    },
                    {
                        "key": "fanduel",
                        "title": "FanDuel",
                        "markets": [
                            {
                                "key": "h2h",
                                "outcomes": [
                                    {"name": "Away", "price": "nope"},
                                    {"name": "Home", "price": -110},
                                ],
                            }
                        ],
                    },
                ],
            }
        ],
    }
    events, warnings = parse_events(payload)
    assert len(events) == 1
    prices = {(quote.book_key, quote.outcome): quote.decimal_odds for quote in events[0].quotes}
    assert prices[("draftkings", "Away")] == pytest.approx(2.5)
    assert prices[("draftkings", "Home")] == pytest.approx(1.0 + 100.0 / 120.0)
    assert ("fanduel", "Away") not in prices
    assert any("nope" in warning for warning in warnings)
    assert all(quote.outcome != "point" for quote in events[0].quotes)


def test_negative_price_selects_american_format() -> None:
    payload = [
        {
            "id": "g1",
            "home_team": "Home",
            "away_team": "Away",
            "bookmakers": [
                {
                    "key": "caesars",
                    "title": "Caesars",
                    "markets": [
                        {
                            "key": "h2h",
                            "outcomes": [
                                {"name": "Away", "price": 130},
                                {"name": "Home", "price": -150},
                            ],
                        }
                    ],
                }
            ],
        }
    ]
    events, warnings = parse_events(payload)
    assert warnings == []
    away = next(quote for quote in events[0].quotes if quote.outcome == "Away")
    assert away.decimal_odds == pytest.approx(2.3)
