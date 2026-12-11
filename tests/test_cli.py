import json
import urllib.request
from pathlib import Path

import pytest

from grok_edge_finder.cli import load_dotenv, main
from grok_edge_finder.grok_client import explain_opportunities


@pytest.fixture(autouse=True)
def _clear_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    monkeypatch.delenv("GROK_MODEL", raising=False)


def test_demo_json_is_offline_and_finds_both_shapes(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--demo", "--json", "--no-grok"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["source"] == "sample"
    assert report["events_screened"] == 4
    assert report["briefing"]["source"] == "offline-mock"
    assert report["briefing"]["model"] == "grok-4.7"
    assert any(row["way"] == 2 for row in report["arbitrage"])
    assert any(row["way"] == 3 for row in report["arbitrage"])
    assert report["plus_ev"]
    assert report["plus_ev"][0]["ev"] > 0
    text = json.dumps(report)
    assert "sk-" not in text
    assert "xai-" not in text


def test_demo_text_mentions_grok_and_the_responsible_gambling_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--demo", "--no-grok"]) == 0
    out = capsys.readouterr().out
    assert "Arbitrage" in out
    assert "FanDuel" in out
    assert "Grok was not called" in out
    assert "api.x.ai" in out
    assert "1-800-GAMBLER" in out
    assert "Pinnacle" in out


def test_demo_does_not_touch_the_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise AssertionError("network call")

    monkeypatch.setattr(urllib.request, "urlopen", explode)
    assert main(["--demo", "--json"]) == 0


def test_demo_calls_grok_when_a_key_is_set(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "xai-test-key")

    def fake_explain(facts: dict, *, api_key: str, model: str, timeout: float, opener: object = None) -> dict:
        assert api_key == "xai-test-key"
        assert facts["arbitrage"]
        assert model == "grok-4.7"
        return {
            "source": "grok",
            "model": model,
            "headline": "From Grok.",
            "briefs": [],
            "caveats": ["Books limit winners.", "Lines move.", "Bets can be voided."],
            "usage": {"prompt_tokens": 10, "completion_tokens": 4},
            "error": None,
        }

    monkeypatch.setattr("grok_edge_finder.briefing.explain_opportunities", fake_explain)
    assert main(["--demo", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["briefing"]["source"] == "grok"
    assert report["briefing"]["headline"] == "From Grok."


def test_sport_filter_and_unknown_sport(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--demo", "--sport", "basketball_nba", "--json", "--no-grok"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["events_screened"] == 1
    assert report["plus_ev"][0]["sport_key"] == "basketball_nba"
    assert main(["--demo", "--sport", "not_a_sport"]) == 1
    assert "not_a_sport" in capsys.readouterr().err


def test_live_run_without_a_key_fails_before_the_network(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise AssertionError("network call")

    monkeypatch.setattr(urllib.request, "urlopen", explode)
    assert main(["--sport", "americanfootball_nfl"]) == 1
    assert "ODDS_API_KEY" in capsys.readouterr().err


def test_bad_bankroll_and_conflicting_book_flags(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--demo", "--bankroll", "0"]) == 2
    assert "bankroll" in capsys.readouterr().err
    assert main(["--books", "pinnacle", "--regions", "eu"]) == 2
    assert "books" in capsys.readouterr().err.lower()


def test_model_flag_is_recorded_on_the_offline_briefing(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--demo", "--json", "--model", "grok-4", "--no-grok"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["briefing"]["model"] == "grok-4"
    assert report["briefing"]["source"] == "offline-mock"


def test_grok_failure_still_prints_the_math(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "xai-test-key")

    def broken(*args: object, **kwargs: object) -> dict:
        raise AssertionError("should be caught inside explain")

    def raise_grok(*args: object, **kwargs: object) -> dict:
        from grok_edge_finder.grok_client import GrokError

        raise GrokError("xAI API returned HTTP 503: unavailable")

    monkeypatch.setattr(explain_opportunities, "__call__", broken)
    monkeypatch.setattr("grok_edge_finder.briefing.explain_opportunities", raise_grok)
    assert main(["--demo", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["arbitrage"]
    assert report["briefing"]["source"] == "error"
    assert "503" in report["briefing"]["error"]


def test_dotenv_does_not_override_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('export ODDS_API_KEY="from-file"\nXAI_API_KEY=from-file\n# comment\n', encoding="utf-8")
    monkeypatch.setenv("ODDS_API_KEY", "from-env")
    load_dotenv(env_file)
    assert __import__("os").environ["ODDS_API_KEY"] == "from-env"
    assert __import__("os").environ["XAI_API_KEY"] == "from-file"


def test_env_example_has_empty_placeholders() -> None:
    text = Path(".env.example").read_text(encoding="utf-8")
    assert "ODDS_API_KEY=" in text
    assert "XAI_API_KEY=" in text
    assert "sk-" not in text
    for line in text.splitlines():
        if line.startswith("ODDS_API_KEY=") or line.startswith("XAI_API_KEY="):
            assert line.endswith("=")
