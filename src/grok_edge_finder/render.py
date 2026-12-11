"""Text and JSON rendering for a screened slate."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import Any

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from grok_edge_finder import __version__


def render_report(report: dict[str, Any], *, json_output: bool) -> None:
    if json_output:
        json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return
    console = Console(highlight=False)
    rule_box = box.ROUNDED if console.is_terminal else box.ASCII
    _header(console, report)
    if report.get("warnings"):
        for warning in report["warnings"]:
            console.print(Text(f"warning: {warning}", style="yellow"))
    _arbitrage(console, report["arbitrage"], rule_box)
    _plus_ev(console, report["plus_ev"], rule_box)
    _briefing(console, report["briefing"], rule_box)
    _footer(console, report)


def _header(console: Console, report: dict[str, Any]) -> None:
    source = {
        "sample": "bundled sample, offline",
        "file": f"file {report.get('odds_file')}",
        "the-odds-api": "The Odds API",
    }.get(str(report["source"]), str(report["source"]))
    sport = report.get("sport") or "all sports"
    console.print(Text.assemble(("grok-edge-finder", "bold"), (f"  {__version__}", "dim")))
    console.print(
        f"{source}  ·  {sport}  ·  h2h  ·  ${report['bankroll']:,.2f} bankroll\n"
        f"{report['kelly_fraction']:g} Kelly  ·  min EV {report['min_ev'] * 100:g}%"
    )
    screened = report["events_screened"]
    skipped = report["events_skipped"]
    names = report.get("book_titles") or report["books"]
    books = ", ".join(names) if names else "none"
    console.print(
        f"Screened {screened} event{'s' if screened != 1 else ''} across {books}."
    )
    if skipped:
        console.print(
            f"Skipped {skipped} event{'s' if skipped != 1 else ''} with no complete market."
        )
    console.print(_fair_line_sentence(report))
    quiet = report.get("quiet") or []
    if quiet:
        console.print("No edge cleared the filters on " + "; ".join(quiet) + ".")
    usage = report.get("usage") or {}
    if usage.get("requests_remaining") is not None:
        console.print(
            "Odds API credits: "
            f"{usage['requests_remaining']} remaining, "
            f"{usage['requests_used']} used, "
            f"last request cost {usage['requests_last']}."
        )
    hidden = int(report["arbitrage_hidden"]) + int(report["plus_ev_hidden"])
    if hidden == 1:
        console.print(f"1 more price is hidden by --top {report['top']}.")
    elif hidden:
        console.print(f"{hidden} more prices are hidden by --top {report['top']}.")
    console.print()


def _fair_line_sentence(report: dict[str, Any]) -> str:
    sources: dict[str, int] = report["fair_sources"]
    if not sources:
        return "No complete market to devig."
    parts = []
    for name, count in sorted(sources.items(), key=lambda item: (-item[1], item[0])):
        label = "Pinnacle" if name == "pinnacle" else (
            "market average" if name == "market_average" else name
        )
        noun = "event" if count == 1 else "events"
        parts.append(f"{label} on {count} {noun}")
    sentence = "Fair line: " + ", ".join(parts) + "."
    if sources.get("market_average"):
        sentence += (
            "\nPinnacle is an eu book. Add it with --books to use it on every event."
        )
    return sentence


def _arbitrage(console: Console, rows: list[dict[str, Any]], rule_box: box.Box) -> None:
    console.print(Text(f"Arbitrage  ({len(rows)})", style="bold"))
    if not rows:
        console.print("No cross-book arbitrage at the current prices.")
        console.print()
        return
    for row in rows:
        table = Table(box=box.SIMPLE, show_header=True, pad_edge=False, expand=False)
        table.add_column("Outcome")
        table.add_column("Book")
        table.add_column("Price", justify="right")
        table.add_column("Stake", justify="right")
        for leg in row["legs"]:
            table.add_row(
                Text(str(leg["outcome"])),
                Text(str(leg["book"])),
                Text(_price(leg["american_odds"], leg["decimal_odds"])),
                Text(f"${leg['stake']:,.2f}"),
            )
        summary = Text.assemble(
            (f"ROI {row['roi'] * 100:.3f}%", "green"),
            "   ",
            (f"profit ${row['profit']:,.2f}", "green"),
            "   ",
            (f"{row['way']}-way", "dim"),
            "   ",
            (_when(str(row["commence_time"])), "dim"),
            "   ",
            (f"implied {row['implied_sum'] * 100:.1f}%", "dim"),
        )
        note = Text(
            "Profit counts only if every leg is accepted at the quoted price.",
            style="dim",
        )
        console.print(
            Panel(
                Group(summary, table, note),
                title=Text(str(row["event"])),
                box=rule_box,
                padding=(0, 1),
            )
        )
    console.print()


def _plus_ev(console: Console, rows: list[dict[str, Any]], rule_box: box.Box) -> None:
    console.print(Text(f"+EV vs no-vig line  ({len(rows)})", style="bold"))
    if not rows:
        console.print("No price cleared the +EV filter.")
        console.print()
        return
    for row in rows:
        console.print(
            Text.assemble(
                (f"{row['ev'] * 100:+.2f}%", "green"),
                "   ",
                (f"${row['stake']:,.2f}", "bold"),
                "   ",
                (
                    f"{row['outcome']} {_price(row['american_odds'], row['decimal_odds'])} "
                    f"at {row['book']}"
                ),
            )
        )
        console.print(
            Text(
                f"fair {row['fair_probability'] * 100:.1f}% "
                f"{_source_label(str(row['fair_source']))}  ·  {row['event']}",
                style="dim",
            )
        )
    console.print()


def _briefing(console: Console, briefing: dict[str, Any], rule_box: box.Box) -> None:
    source = briefing.get("source")
    model = briefing.get("model") or ""
    if source == "grok":
        banner = f"Grok briefing  ·  {model}  ·  api.x.ai"
    elif source == "error":
        banner = f"Grok briefing failed  ·  {model}"
    else:
        banner = "Briefing  ·  local stand-in, Grok was not called"
    blocks: list[Any] = []
    if source == "offline-mock":
        blocks.append(
            Text(
                f"Set XAI_API_KEY to replace this section with a reply from {model} "
                "via POST https://api.x.ai/v1/chat/completions.",
                style="yellow",
            )
        )
    if briefing.get("error"):
        blocks.append(Text(str(briefing["error"]), style="red"))
    headline = str(briefing.get("headline") or "")
    if headline:
        blocks.append(Text(headline, style="bold"))
    for brief in briefing.get("briefs") or []:
        blocks.append(Text(""))
        blocks.append(Text(str(brief["label"]), style="bold"))
        blocks.append(Text(str(brief["explanation"])))
        blocks.append(Text(f"Risk: {brief['main_risk']}", style="dim"))
    caveats = briefing.get("caveats") or []
    if caveats:
        blocks.append(Text(""))
        blocks.append(Text("Caveats", style="bold"))
        for caveat in caveats:
            blocks.append(Text(f"• {caveat}"))
    usage = briefing.get("usage") or None
    if isinstance(usage, dict) and usage.get("completion_tokens") is not None:
        blocks.append(Text(""))
        blocks.append(
            Text(
                f"Tokens: {usage.get('prompt_tokens')} prompt, {usage.get('completion_tokens')} completion.",
                style="dim",
            )
        )
    console.print(Panel(Group(*blocks), title=banner, box=rule_box, padding=(1, 2)))
    console.print()


def _footer(console: Console, report: dict[str, Any]) -> None:
    console.print(
        "Each stake is an alternative sized against the same bankroll, not a group of bets to place together."
    )
    console.print(
        "Informational only. Not a recommendation to bet. 21+. "
        "If gambling is a problem, call 1-800-GAMBLER (US)."
    )
    generated = report.get("generated_at")
    if generated:
        console.print(Text(f"Generated {generated}", style="dim"))


def _price(american: int, decimal_odds: float) -> str:
    sign = f"+{american}" if american > 0 else str(american)
    return f"{sign} ({decimal_odds:.2f})"


def _source_label(source: str) -> str:
    if source == "pinnacle":
        return "Pinnacle"
    if source == "market_average":
        return "market avg"
    return source


def _when(value: str) -> str:
    if not value:
        return "time n/a"
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value
    return moment.strftime("%b %d %H:%MZ")
