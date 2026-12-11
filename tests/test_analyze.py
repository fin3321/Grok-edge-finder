import json

import pytest

from grok_edge_finder.analyze import screen_events
from grok_edge_finder.feed import bundled_sample_path, load_odds_file, parse_events
from grok_edge_finder.models import Event, Quote
from grok_edge_finder.odds_math import devig_proportional, expected_value, fractional_kelly_stake


def _event(rows: list[tuple[str, str, dict[str, float]]], *, event_id: str = "e1") -> Event:
    quotes: list[Quote] = []
    for key, title, outcomes in rows:
        for name, price in outcomes.items():
            quotes.append(Quote(key, title, name, price))
    return Event(
        id=event_id,
        sport_key="basketball_nba",
        sport_title="NBA",
        commence_time="2026-12-07T00:00:00Z",
        home_team="Home",
        away_team="Away",
        quotes=tuple(quotes),
    )


def test_sharp_book_beats_the_market_average() -> None:
    event = _event(
        [
            ("pinnacle", "Pinnacle", {"Away": 1.87, "Home": 2.02}),
            ("soft", "Soft", {"Away": 2.10, "Home": 1.70}),
        ]
    )
    report = screen_events(
        [event],
        bankroll=1000,
        kelly_multiplier=0.25,
        min_ev=0.01,
        min_roi=0.0,
        sharp_book="pinnacle",
        top=5,
    )
    assert report["fair_sources"] == {"pinnacle": 1}
    fair = devig_proportional({"Away": 1.87, "Home": 2.02})
    edge = expected_value(fair["Away"], 2.10)
    rows = report["plus_ev"]
    assert len(rows) == 1
    assert rows[0]["book_key"] == "soft"
    assert rows[0]["outcome"] == "Away"
    assert rows[0]["ev"] == pytest.approx(edge)
    assert rows[0]["stake"] == pytest.approx(
        fractional_kelly_stake(1000, fair["Away"], 2.10, 0.25)
    )


def test_market_average_when_sharp_book_is_absent() -> None:
    event = _event(
        [
            ("draftkings", "DraftKings", {"Away": 2.10, "Home": 1.80}),
            ("fanduel", "FanDuel", {"Away": 1.70, "Home": 2.20}),
        ]
    )
    report = screen_events(
        [event],
        bankroll=500,
        kelly_multiplier=0.5,
        min_ev=0.0,
        min_roi=0.0,
        top=5,
    )
    assert report["fair_sources"] == {"market_average": 1}
    first = devig_proportional({"Away": 2.10, "Home": 1.80})
    second = devig_proportional({"Away": 1.70, "Home": 2.20})
    away = (first["Away"] + second["Away"]) / 2
    home = (first["Home"] + second["Home"]) / 2
    total = away + home
    fair_away = away / total
    matched = next(row for row in report["plus_ev"] if row["outcome"] == "Away")
    assert matched["fair_probability"] == pytest.approx(fair_away)
    assert matched["fair_source"] == "market_average"


def test_one_sided_quote_does_not_define_the_market() -> None:
    event = _event(
        [
            ("pinnacle", "Pinnacle", {"Away": 1.91, "Home": 1.91}),
            ("soft", "Soft", {"Away": 2.20}),
        ]
    )
    report = screen_events(
        [event],
        bankroll=1000,
        kelly_multiplier=0.25,
        min_ev=0.01,
        min_roi=0.0,
        top=5,
    )
    assert report["events_skipped"] == 0
    assert report["arbitrage"][0]["way"] == 2
    assert {leg["outcome"] for leg in report["arbitrage"][0]["legs"]} == {"Home", "Away"}
    assert [row["book_key"] for row in report["plus_ev"]] == ["soft"]


def test_outcome_names_match_case_insensitively() -> None:
    event = _event(
        [
            ("a", "A", {"Away": 3.2, "Home": 3.4, "Draw": 3.6}),
            ("b", "B", {"away": 2.5, "home": 2.4, "draw": 4.2}),
        ]
    )
    report = screen_events(
        [event],
        bankroll=1000,
        kelly_multiplier=0.25,
        min_ev=0.5,
        min_roi=0.0,
        top=5,
    )
    assert report["events_screened"] == 1
    assert report["arbitrage"][0]["way"] == 3


def test_sample_slate_finds_known_edges() -> None:
    events, warnings = parse_events(load_odds_file(bundled_sample_path()))
    assert warnings == []
    assert len(events) == 4
    report = screen_events(
        events,
        bankroll=1000,
        kelly_multiplier=0.25,
        min_ev=0.01,
        min_roi=0.0,
        top=10,
    )
    ways = sorted(row["way"] for row in report["arbitrage"])
    assert ways == [2, 3]
    nfl = next(row for row in report["arbitrage"] if row["event_id"] == "nfl-demo-chiefs-bills")
    assert nfl["roi"] == pytest.approx(1.0 / (1.0 / 2.15 + 1.0 / 2.05) - 1.0)
    assert {leg["book_key"] for leg in nfl["legs"]} == {"fanduel", "draftkings"}
    assert sum(leg["stake"] for leg in nfl["legs"]) == pytest.approx(1000)

    epl = next(row for row in report["arbitrage"] if row["sport_key"] == "soccer_epl")
    assert epl["way"] == 3
    assert epl["roi"] == pytest.approx(1.0 / (1.0 / 2.55 + 1.0 / 3.55 + 1.0 / 3.30) - 1.0)
    assert {leg["book"] for leg in epl["legs"]} == {"DraftKings", "FanDuel", "BetMGM"}

    nba = [row for row in report["plus_ev"] if row["event_id"] == "nba-demo-lakers-celtics"]
    assert len(nba) == 1
    assert nba[0]["book_key"] == "fanduel"
    assert nba[0]["outcome"] == "Los Angeles Lakers"
    assert nba[0]["fair_source"] == "pinnacle"
    fair = devig_proportional({"Los Angeles Lakers": 1.87, "Boston Celtics": 1.95})
    assert nba[0]["ev"] == pytest.approx(expected_value(fair["Los Angeles Lakers"], 2.05))
    assert all(row["event_id"] != "nba-demo-lakers-celtics" for row in report["arbitrage"])

    flagged = {row["event_id"] for row in report["arbitrage"]} | {
        row["event_id"] for row in report["plus_ev"]
    }
    assert "nfl-demo-cowboys-eagles" not in flagged
    assert report["quiet"] == ["Dallas Cowboys @ Philadelphia Eagles"]
    assert report["fair_sources"]["pinnacle"] == 3
    assert report["fair_sources"]["market_average"] == 1
    assert json.dumps(report)


def test_top_hides_the_tail() -> None:
    events, _ = parse_events(load_odds_file(bundled_sample_path()))
    report = screen_events(
        events,
        bankroll=1000,
        kelly_multiplier=0.25,
        min_ev=0.01,
        min_roi=0.0,
        top=1,
    )
    assert len(report["plus_ev"]) == 1
    assert report["plus_ev_hidden"] >= 1
    assert len(report["arbitrage"]) == 1
    assert report["arbitrage_hidden"] == 1
