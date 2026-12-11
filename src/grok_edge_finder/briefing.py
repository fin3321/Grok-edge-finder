"""Build the facts Grok sees, and a local briefing when no API key is set."""

from __future__ import annotations

from typing import Any

from grok_edge_finder.grok_client import DEFAULT_MODEL, GrokError, explain_opportunities


def briefing_facts(report: dict[str, Any]) -> dict[str, Any]:
    """Compact, rounded copy of the rows that will be shown to the user."""
    return {
        "bankroll": report["bankroll"],
        "kelly_fraction": report["kelly_fraction"],
        "min_ev_percent": round(float(report["min_ev"]) * 100, 4),
        "devig": report["devig"],
        "sharp_book": report["sharp_book"],
        "arbitrage_hidden": report["arbitrage_hidden"],
        "plus_ev_hidden": report["plus_ev_hidden"],
        "notes": [
            "Each stake is sized on its own against the full bankroll. Do not add the stakes.",
            "Kelly stakes use the single-bet formula at kelly_fraction.",
            "fair_source pinnacle means that book's proportional no-vig line. market_average means the average of every complete book's no-vig line.",
            "Pinnacle prices in this feed can lag the book.",
        ],
        "arbitrage": [_arb_fact(row) for row in report["arbitrage"]],
        "plus_ev": [_ev_fact(row) for row in report["plus_ev"]],
    }


def make_briefing(
    report: dict[str, Any],
    *,
    api_key: str | None,
    model: str | None,
    timeout: float,
    skip: bool,
) -> dict[str, Any]:
    chosen = model or DEFAULT_MODEL
    facts = briefing_facts(report)
    if skip or not (api_key or "").strip():
        briefing = offline_briefing(facts)
        briefing["model"] = chosen
        briefing["source"] = "offline-mock"
        briefing["usage"] = None
        briefing["error"] = None
        return briefing
    try:
        return explain_opportunities(facts, api_key=api_key or "", model=chosen, timeout=timeout)
    except GrokError as exc:
        return {
            "source": "error",
            "model": chosen,
            "headline": "Grok briefing failed.",
            "briefs": [],
            "caveats": [],
            "usage": None,
            "error": str(exc),
        }


def offline_briefing(facts: dict[str, Any]) -> dict[str, Any]:
    """Plain-English stand-in used when Grok is not called.

    The wording is produced from the screened numbers. It is not a model reply.
    """
    briefs: list[dict[str, str]] = []
    for arb in facts["arbitrage"]:
        legs = "; ".join(
            (
                f"{leg['outcome']} {_american(leg['american_odds'])} "
                f"({leg['decimal_odds']:.2f}) at {leg['book']} "
                f"for {_dollars(leg['stake'])}"
            )
            for leg in arb["legs"]
        )
        briefs.append(
            {
                "label": f"{arb['event']} — {arb['way']}-way arbitrage",
                "explanation": (
                f"Best available prices: {legs}. "
                f"Those prices imply {arb['implied_sum'] * 100:.1f}% combined, "
                f"so splitting {_dollars(arb['bankroll'])} returns about {_dollars(arb['profit'])} "
                f"({arb['roi'] * 100:.3f}%) whichever outcome wins, but only if every "
                f"bet is accepted at the quoted price."
                ),
                "main_risk": (
                    "One book can move, reject, or limit the stake before the other legs "
                    "are filled. The unfilled part is an ordinary bet, not a locked result."
                ),
            }
        )
    for edge in facts["plus_ev"]:
        if edge["fair_source"] == "pinnacle":
            priced_by = "Pinnacle's no-vig line"
        elif edge["fair_source"] == "market_average":
            priced_by = "The no-vig market average"
        else:
            priced_by = f"The no-vig {edge['fair_source']} line"
        briefs.append(
            {
                "label": f"{edge['event']} — {edge['outcome']} at {edge['book']}",
                "explanation": (
                    f"{edge['book']} offers {edge['outcome']} at {_american(edge['american_odds'])} "
                    f"({edge['decimal_odds']:.2f}). {priced_by} puts that side at "
                    f"{edge['fair_probability'] * 100:.1f}%, which is {edge['ev'] * 100:+.2f}% "
                    f"expected value per unit stake. At {facts['kelly_fraction']:.2f} Kelly the "
                    f"stake on {_dollars(facts['bankroll'])} is {_dollars(edge['stake'])}."
                ),
                "main_risk": (
                    "The edge is gone if the quote is stale, the no-vig model is off, "
                    "or the book limits the account after it is hit."
                ),
            }
        )

    arb_count = len(facts["arbitrage"])
    ev_count = len(facts["plus_ev"])
    if arb_count == 0 and ev_count == 0:
        headline = "Nothing cleared the arbitrage and +EV filters on this slate."
    else:
        headline = (
            f"{arb_count} arbitrage and {ev_count} plus-EV "
            f"{'price' if ev_count == 1 else 'prices'} cleared the filters."
        )
    hidden = int(facts.get("arbitrage_hidden") or 0) + int(facts.get("plus_ev_hidden") or 0)
    if hidden == 1:
        headline += " 1 more price was hidden by the top limit."
    elif hidden:
        headline += f" {hidden} more prices were hidden by the top limit."

    return {
        "headline": headline,
        "briefs": briefs,
        "caveats": [
            "This section was written locally because Grok was not called. It restates the table; it is not a model judgment.",
            "Sportsbooks limit or close accounts that take closing-line value, and they can pull a price before the bet is accepted.",
            "A line on the screen may already be gone. Beating a delayed number is not the same as beating the close.",
            "Bets are voided or repriced after postponements, bad listings, and obvious errors. Related hedges do not void with them.",
            "Stake figures are alternatives against one bankroll. Adding them overstates the amount at risk and ignores that the bets overlap.",
        ],
    }


def _arb_fact(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": row["event"],
        "sport": row["sport_title"] or row["sport_key"],
        "commence_time": row["commence_time"],
        "way": row["way"],
        "implied_sum": round(float(row["implied_sum"]), 6),
        "roi": round(float(row["roi"]), 8),
        "profit": round(float(row["profit"]), 2),
        "bankroll": row["bankroll"],
        "legs": [
            {
                "outcome": leg["outcome"],
                "book": leg["book"],
                "decimal_odds": leg["decimal_odds"],
                "american_odds": leg["american_odds"],
                "stake": leg["stake"],
                "last_update": leg.get("last_update"),
            }
            for leg in row["legs"]
        ],
    }


def _ev_fact(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": row["event"],
        "sport": row["sport_title"] or row["sport_key"],
        "commence_time": row["commence_time"],
        "outcome": row["outcome"],
        "book": row["book"],
        "decimal_odds": row["decimal_odds"],
        "american_odds": row["american_odds"],
        "fair_probability": round(float(row["fair_probability"]), 4),
        "fair_source": row["fair_source"],
        "ev": round(float(row["ev"]), 4),
        "stake": round(float(row["stake"]), 2),
        "last_update": row.get("last_update"),
    }


def _american(american: int) -> str:
    return f"+{american}" if american > 0 else str(american)


def _dollars(amount: float) -> str:
    if abs(amount - round(amount)) < 0.001:
        return f"${amount:,.0f}"
    return f"${amount:,.2f}"
