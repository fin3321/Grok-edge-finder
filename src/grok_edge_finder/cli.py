"""Command line entry for grok-edge-finder."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from grok_edge_finder import __version__
from grok_edge_finder.analyze import screen_events
from grok_edge_finder.briefing import make_briefing
from grok_edge_finder.feed import (
    OddsApiError,
    build_odds_url,
    bundled_sample_path,
    fetch_odds,
    load_odds_file,
    parse_events,
)
from grok_edge_finder.grok_client import DEFAULT_MODEL
from grok_edge_finder.models import Event
from grok_edge_finder.render import render_report

EXAMPLES = """
examples:
  python -m grok_edge_finder --demo
  python -m grok_edge_finder --demo --json
  python -m grok_edge_finder --sport basketball_nba --bankroll 500
  python -m grok_edge_finder --sport americanfootball_nfl \\
      --books draftkings,fanduel,betmgm,caesars,pinnacle
""".strip()


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return 0
        return int(code) if isinstance(code, int) else 2
    if args.version:
        print(__version__)
        return 0
    try:
        _validate(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    try:
        report = build_report(args)
    except (OddsApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    render_report(report, json_output=args.json)
    return 0


def build_report(args: argparse.Namespace) -> dict[str, object]:
    load_dotenv(Path(args.env_file) if args.env_file else Path(".env"))
    model = args.model or os.environ.get("GROK_MODEL") or DEFAULT_MODEL
    events, warnings, meta = _load_events(args)
    screened = screen_events(
        events,
        bankroll=args.bankroll,
        kelly_multiplier=args.kelly_fraction,
        min_ev=args.min_ev / 100.0,
        min_roi=args.min_roi / 100.0,
        sharp_book=args.sharp,
        top=args.top,
    )
    books = sorted({quote.book_key for event in events for quote in event.quotes})
    book_titles = sorted({quote.book_title for event in events for quote in event.quotes})
    report: dict[str, object] = {
        "tool": "grok-edge-finder",
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": meta["source"],
        "odds_file": meta.get("odds_file"),
        "sport": meta.get("sport"),
        "market": "h2h",
        "regions": meta.get("regions"),
        "books_query": meta.get("books_query"),
        "bankroll": args.bankroll,
        "kelly_fraction": args.kelly_fraction,
        "min_ev": args.min_ev / 100.0,
        "min_roi": args.min_roi / 100.0,
        "top": args.top,
        "books": books,
        "book_titles": book_titles,
        "warnings": warnings,
        "usage": meta.get("usage"),
        **screened,
    }
    report["briefing"] = make_briefing(
        report,
        api_key=os.environ.get("XAI_API_KEY"),
        model=model,
        timeout=args.grok_timeout,
        skip=args.no_grok,
    )
    return report


def _load_events(
    args: argparse.Namespace,
) -> tuple[list[Event], list[str], dict[str, object]]:
    if args.demo and args.odds_file:
        raise OddsApiError("Pass either --demo or --odds-file, not both.")
    if args.market != "h2h":
        raise OddsApiError(
            "This version screens the h2h market (two-way and three-way moneylines). "
            "Spreads, totals, and outrights are not compared yet."
        )

    if args.demo or args.odds_file:
        path = bundled_sample_path() if args.demo else Path(args.odds_file)
        if not path.is_file():
            raise OddsApiError(f"Odds file not found: {path}")
        payload = load_odds_file(path)
        events, warnings = parse_events(payload, market="h2h")
        sport = args.sport
        if sport:
            events = [event for event in events if event.sport_key == sport]
            if not events:
                available = _sport_keys(parse_events(payload, market="h2h")[0])
                raise OddsApiError(
                    f"No events for sport {sport}. This file includes: {available or 'nothing'}."
                )
        return events, warnings, {
            "source": "sample" if args.demo else "file",
            "odds_file": path.name,
            "sport": sport,
            "regions": None,
            "books_query": None,
            "usage": None,
        }

    sport = args.sport or "americanfootball_nfl"
    api_key = os.environ.get("ODDS_API_KEY", "")
    if not api_key.strip():
        raise OddsApiError(
            "ODDS_API_KEY is not set. Copy .env.example to .env, or run with --demo."
        )
    payload, usage = fetch_odds(
        sport=sport,
        api_key=api_key,
        market="h2h",
        regions=None if args.books else (args.regions or "us"),
        books=args.books,
        timeout=args.timeout,
    )
    events, warnings = parse_events(payload, market="h2h")
    return events, warnings, {
        "source": "the-odds-api",
        "odds_file": None,
        "sport": sport,
        "regions": None if args.books else (args.regions or "us"),
        "books_query": args.books,
        "usage": usage.as_dict(),
    }


def _sport_keys(events: list[Event]) -> str:
    keys = sorted({event.sport_key for event in events if event.sport_key})
    return ", ".join(keys)


def _validate(args: argparse.Namespace) -> None:
    if args.bankroll <= 0:
        raise ValueError("--bankroll must be greater than 0")
    if not 0 <= args.kelly_fraction <= 1:
        raise ValueError("--kelly-fraction must be between 0 and 1")
    if args.min_ev < 0 or args.min_roi < 0:
        raise ValueError("thresholds must be zero or positive")
    if args.top < 1:
        raise ValueError("--top must be at least 1")
    if args.books and args.regions:
        raise ValueError("Pass either --regions or --books. --books replaces regions.")
    if args.demo or args.odds_file:
        return
    regions = args.regions or "us"
    if not args.books:
        args.regions = regions
    # Touch the URL builder early so a bad sport key fails before the request.
    build_odds_url(
        sport=args.sport or "americanfootball_nfl",
        market=args.market,
        regions=regions,
        books=args.books,
    )


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines into the environment without overriding real vars."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grok-edge-finder",
        description=(
            "Find cross-book arbitrage and no-vig +EV moneylines, then ask Grok "
            "to explain the top opportunities and the ways they fail."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=EXAMPLES,
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    parser.add_argument(
        "--sport",
        help="Odds API sport key. Live runs default to americanfootball_nfl. "
        "Demo and --odds-file default to every event in the file.",
    )
    parser.add_argument(
        "--regions",
        default=None,
        help="Odds API region list (default: us). Do not combine with --books. "
        "Pinnacle is in the eu region.",
    )
    parser.add_argument(
        "--books",
        help="Comma-separated bookmaker keys instead of --regions. "
        "Up to 10 keys cost one credit. Example: "
        "draftkings,fanduel,betmgm,caesars,pinnacle",
    )
    parser.add_argument(
        "--market",
        default="h2h",
        help="featured market (only h2h is screened)",
    )
    parser.add_argument("--bankroll", type=float, default=1000.0, help="stake budget (default: 1000)")
    parser.add_argument(
        "--kelly-fraction",
        type=float,
        default=0.25,
        help="fraction of full Kelly for +EV stakes (default: 0.25)",
    )
    parser.add_argument(
        "--min-ev",
        type=float,
        default=1.0,
        help="minimum +EV to show, in percent (default: 1)",
    )
    parser.add_argument(
        "--min-roi",
        type=float,
        default=0.0,
        help="minimum arbitrage ROI to show, in percent (default: 0)",
    )
    parser.add_argument("--top", type=int, default=5, help="max arbitrage rows and max +EV rows (default: 5)")
    parser.add_argument(
        "--sharp",
        default="pinnacle",
        help="book key used as the no-vig reference when it posts every outcome (default: pinnacle)",
    )
    parser.add_argument("--model", help=f"xAI model (default: {DEFAULT_MODEL}, or GROK_MODEL)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use the bundled sample odds and do not call The Odds API",
    )
    parser.add_argument("--odds-file", help="screen a saved Odds API JSON file instead of the live feed")
    parser.add_argument(
        "--no-grok",
        action="store_true",
        help="do not call the xAI API; print the local briefing instead",
    )
    parser.add_argument("--timeout", type=float, default=20.0, help="Odds API timeout in seconds")
    parser.add_argument("--grok-timeout", type=float, default=90.0, help="xAI API timeout in seconds")
    parser.add_argument(
        "--env-file",
        help="dotenv path (default: .env). Existing environment variables win.",
    )
    return parser
