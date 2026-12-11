"""Find cross-book arbitrage and plus-EV prices against a no-vig line."""

from __future__ import annotations

from collections import defaultdict

from grok_edge_finder.models import Event, Quote
from grok_edge_finder.odds_math import (
    allocate_stakes,
    arbitrage_roi,
    decimal_to_american,
    devig_proportional,
    expected_value,
    fractional_kelly_stake,
    kelly_fraction,
)


def screen_events(
    events: list[Event],
    *,
    bankroll: float,
    kelly_multiplier: float,
    min_ev: float,
    min_roi: float,
    sharp_book: str = "pinnacle",
    top: int = 5,
) -> dict[str, object]:
    """Screen h2h events.

    The fair price is the sharp book's proportional no-vig line when that book
    posts every outcome. Otherwise it is the average of each complete book's
    no-vig line, renormalized. Plus-EV is ``fair_probability * decimal_odds - 1``.
    Arbitrage uses the best decimal price of each outcome across books.
    """
    if top < 1:
        raise ValueError("top must be at least 1")
    sharp_keys = [part.strip().casefold() for part in sharp_book.split(",") if part.strip()]
    if not sharp_keys:
        raise ValueError("sharp book key is empty")

    arbitrage: list[dict[str, object]] = []
    plus_ev: list[dict[str, object]] = []
    quiet: list[str] = []
    fair_sources: dict[str, int] = defaultdict(int)
    skipped = 0

    for event in events:
        screened = _screen_event(
            event,
            bankroll=bankroll,
            kelly_multiplier=kelly_multiplier,
            min_ev=min_ev,
            min_roi=min_roi,
            sharp_keys=sharp_keys,
        )
        if screened is None:
            skipped += 1
            continue
        source, arbs, edges = screened
        fair_sources[source] += 1
        if not arbs and not edges:
            quiet.append(event.label)
        arbitrage.extend(arbs)
        plus_ev.extend(edges)

    arbitrage.sort(key=lambda row: float(row["roi"]), reverse=True)
    plus_ev.sort(key=lambda row: (-float(row["ev"]), str(row["event"]), str(row["book_key"])))
    return {
        "arbitrage": arbitrage[:top],
        "plus_ev": plus_ev[:top],
        "arbitrage_hidden": max(0, len(arbitrage) - top),
        "plus_ev_hidden": max(0, len(plus_ev) - top),
        "events_screened": len(events) - skipped,
        "events_skipped": skipped,
        "quiet": quiet,
        "fair_sources": dict(fair_sources),
        "devig": "proportional",
        "sharp_book": sharp_keys[0],
    }


def _screen_event(
    event: Event,
    *,
    bankroll: float,
    kelly_multiplier: float,
    min_ev: float,
    min_roi: float,
    sharp_keys: list[str],
) -> tuple[str, list[dict[str, object]], list[dict[str, object]]] | None:
    by_book, display_names = _index_quotes(event.quotes)
    fair, source = _fair_probabilities(by_book, sharp_keys)
    if fair is None or source is None:
        return None
    outcomes = list(fair)
    best = _best_quotes(event.quotes, outcomes, display_names)
    arbitrage: list[dict[str, object]] = []
    if len(best) == len(outcomes):
        prices = [best[name].decimal_odds for name in outcomes]
        roi = arbitrage_roi(prices)
        if roi is not None and roi >= min_roi:
            arbitrage.append(_arbitrage_row(event, outcomes, best, prices, roi, bankroll))

    edges: list[dict[str, object]] = []
    for quote in event.quotes:
        key = _norm(quote.outcome)
        if key not in fair:
            continue
        probability = fair[key]
        edge = expected_value(probability, quote.decimal_odds)
        if edge < min_ev or edge <= 0.0:
            continue
        full = kelly_fraction(probability, quote.decimal_odds)
        stake = fractional_kelly_stake(
            bankroll, probability, quote.decimal_odds, kelly_multiplier
        )
        edges.append(
            {
                "event_id": event.id,
                "event": event.label,
                "sport_key": event.sport_key,
                "sport_title": event.sport_title,
                "commence_time": event.commence_time,
                "outcome": display_names.get(key, quote.outcome),
                "book_key": quote.book_key,
                "book": quote.book_title,
                "decimal_odds": quote.decimal_odds,
                "american_odds": decimal_to_american(quote.decimal_odds),
                "fair_probability": probability,
                "fair_source": source,
                "ev": edge,
                "kelly_full": full,
                "stake": stake,
                "last_update": quote.last_update,
            }
        )
    return source, arbitrage, edges


def _arbitrage_row(
    event: Event,
    outcomes: list[str],
    best: dict[str, Quote],
    prices: list[float],
    roi: float,
    bankroll: float,
) -> dict[str, object]:
    stakes = allocate_stakes(bankroll, prices)
    implied_sum = sum(1.0 / price for price in prices)
    legs = []
    for outcome, stake in zip(outcomes, stakes, strict=True):
        quote = best[outcome]
        legs.append(
            {
                "outcome": quote.outcome,
                "book_key": quote.book_key,
                "book": quote.book_title,
                "decimal_odds": quote.decimal_odds,
                "american_odds": decimal_to_american(quote.decimal_odds),
                "stake": stake,
                "last_update": quote.last_update,
            }
        )
    return {
        "event_id": event.id,
        "event": event.label,
        "sport_key": event.sport_key,
        "sport_title": event.sport_title,
        "commence_time": event.commence_time,
        "way": len(outcomes),
        "implied_sum": implied_sum,
        "roi": roi,
        "profit": round(bankroll * roi, 2),
        "bankroll": bankroll,
        "legs": legs,
    }


def _fair_probabilities(
    by_book: dict[str, dict[str, float]],
    sharp_keys: list[str],
) -> tuple[dict[str, float] | None, str | None]:
    """Return ``(fair_by_norm_name, source)``."""
    if not by_book:
        return None, None
    outcome_set = _exhaustive_outcomes(by_book)
    if len(outcome_set) < 2:
        return None, None
    ordered = sorted(outcome_set)

    for key in sharp_keys:
        book = by_book.get(key)
        if book and outcome_set <= set(book):
            prices = {name: book[name] for name in ordered}
            return devig_proportional(prices), key

    complete: list[dict[str, float]] = []
    for book in by_book.values():
        if outcome_set <= set(book):
            prices = {name: book[name] for name in ordered}
            complete.append(devig_proportional(prices))
    if not complete:
        return None, None
    averaged = {
        name: sum(fair[name] for fair in complete) / len(complete) for name in ordered
    }
    total = sum(averaged.values())
    return {name: probability / total for name, probability in averaged.items()}, "market_average"


def _exhaustive_outcomes(by_book: dict[str, dict[str, float]]) -> set[str]:
    """Outcomes that at least one book prices as a full market.

    A stray one-sided quote does not add an outcome the other books never
    offered. The fullest book defines the market (2-way or 3-way).
    """
    fullest = max(len(book) for book in by_book.values())
    if fullest < 2:
        return set()
    names: set[str] = set()
    for book in by_book.values():
        if len(book) == fullest:
            names.update(book)
    return names


def _index_quotes(
    quotes: tuple[Quote, ...],
) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    by_book: dict[str, dict[str, float]] = {}
    display: dict[str, str] = {}
    for quote in quotes:
        key = _norm(quote.outcome)
        display.setdefault(key, quote.outcome)
        book = by_book.setdefault(quote.book_key.casefold(), {})
        current = book.get(key)
        if current is None or quote.decimal_odds > current:
            book[key] = quote.decimal_odds
    return by_book, display


def _best_quotes(
    quotes: tuple[Quote, ...],
    outcomes: list[str],
    display_names: dict[str, str],
) -> dict[str, Quote]:
    wanted = set(outcomes)
    best: dict[str, Quote] = {}
    for quote in sorted(quotes, key=lambda item: (item.book_key, item.outcome)):
        key = _norm(quote.outcome)
        if key not in wanted:
            continue
        current = best.get(key)
        if current is None or quote.decimal_odds > current.decimal_odds:
            named = quote
            if quote.outcome != display_names.get(key, quote.outcome):
                named = Quote(
                    book_key=quote.book_key,
                    book_title=quote.book_title,
                    outcome=display_names[key],
                    decimal_odds=quote.decimal_odds,
                    last_update=quote.last_update,
                )
            best[key] = named
    return best


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()
