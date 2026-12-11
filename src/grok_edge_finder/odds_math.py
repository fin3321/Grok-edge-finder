"""Odds conversions, vig removal, arbitrage stakes, and Kelly sizing.

Prices are decimal odds (a winning $1 stake returns this many dollars, stake
included) unless a function says American. Outcomes in one market are treated
as mutually exclusive and exhaustive, which is the h2h moneyline (two-way, or
three-way when the draw is listed).

Formulas
--------
American ``a`` to decimal:
    ``a > 0``  →  ``1 + a / 100``
    ``a < 0``  →  ``1 + 100 / |a|``
Implied probability, vig included: ``q = 1 / decimal``.
Proportional (multiplicative) no-vig: ``p_i = q_i / Σ q``.
Additive no-vig: subtract an equal share of the overround, then renormalize.
Arbitrage when the best decimal price ``o_i`` of each outcome satisfies
``Σ 1/o_i < 1``. Stake on i is ``B * (1/o_i) / Σ(1/o)``. Theoretical ROI is
``1 / Σ(1/o_i) - 1``.
Expected value per unit stake: ``p * o - 1``.
Full Kelly fraction of bankroll: ``(p * o - 1) / (o - 1)``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

__all__ = [
    "american_to_decimal",
    "decimal_to_american",
    "implied_probability",
    "devig_proportional",
    "devig_additive",
    "arbitrage_roi",
    "arb_stakes",
    "allocate_stakes",
    "expected_value",
    "kelly_fraction",
    "fractional_kelly_stake",
]


def american_to_decimal(american: float) -> float:
    """Convert American odds to decimal odds.

    American prices between -100 and 100 (exclusive) are not valid moneylines.
    """
    if isinstance(american, bool) or not isinstance(american, (int, float)):
        raise TypeError("american odds must be a number")
    if american == 0 or -100 < american < 100:
        raise ValueError(f"invalid American odds: {american}")
    if american > 0:
        return 1.0 + american / 100.0
    return 1.0 + 100.0 / abs(american)


def decimal_to_american(decimal_odds: float) -> int:
    """Convert decimal odds to American odds, rounded half away from zero."""
    _require_decimal(decimal_odds)
    if decimal_odds >= 2.0:
        return _round_half_away((decimal_odds - 1.0) * 100.0)
    return _round_half_away(-100.0 / (decimal_odds - 1.0))


def implied_probability(decimal_odds: float) -> float:
    """Vig-included implied probability of a decimal price."""
    _require_decimal(decimal_odds)
    return 1.0 / decimal_odds


def devig_proportional(odds: Mapping[str, float]) -> dict[str, float]:
    """Remove the overround by scaling implied probabilities so they sum to 1.

    This is the multiplicative method. Every outcome keeps the same share of
    the implied pie; favorites and longshots give up vig in proportion to
    their raw implied probability.
    """
    implied = _implied_map(odds)
    total = sum(implied.values())
    return {name: probability / total for name, probability in implied.items()}


def devig_additive(odds: Mapping[str, float]) -> dict[str, float]:
    """Remove the overround by subtracting an equal share from each outcome.

    Raises ``ValueError`` when that share would wipe out a longshot. Callers
    that want a result for every book should prefer :func:`devig_proportional`.
    """
    implied = _implied_map(odds)
    margin = sum(implied.values()) - 1.0
    share = margin / len(implied)
    adjusted = {name: probability - share for name, probability in implied.items()}
    if any(probability <= 0.0 for probability in adjusted.values()):
        raise ValueError("additive devig produced a non-positive probability")
    total = sum(adjusted.values())
    return {name: probability / total for name, probability in adjusted.items()}


def arbitrage_roi(decimal_odds: Sequence[float]) -> float | None:
    """Return profit / total stake when these prices arbitrage, else None.

    ``decimal_odds`` is one price per mutually exclusive outcome (the best
    price available for that outcome). ROI is positive when the implied
    probabilities sum to less than 1.
    """
    total = _implied_sum(decimal_odds)
    if total < 1.0:
        return 1.0 / total - 1.0
    return None


def arb_stakes(bankroll: float, decimal_odds: Sequence[float]) -> list[float]:
    """Split ``bankroll`` so every outcome returns the same amount.

    The split is proportional to each outcome's implied probability and sums
    to ``bankroll`` exactly (before currency rounding).
    """
    _require_bankroll(bankroll)
    implied = [implied_probability(price) for price in decimal_odds]
    total = sum(implied)
    return [bankroll * probability / total for probability in implied]


def allocate_stakes(bankroll: float, decimal_odds: Sequence[float]) -> list[float]:
    """Like :func:`arb_stakes`, rounded to cents that still sum to the bankroll.

    Uses the largest-remainder method so the cents add up to the bankroll
    after it has been rounded to the cent.
    """
    _require_bankroll(bankroll)
    raw = arb_stakes(bankroll, decimal_odds)
    budget = int(round(round(bankroll, 2) * 100))
    exact_cents = [stake * 100.0 for stake in raw]
    floors = [math.floor(cents + 1e-8) for cents in exact_cents]
    leftover = budget - sum(floors)
    order = sorted(
        range(len(raw)),
        key=lambda index: (exact_cents[index] - floors[index], -index),
        reverse=True,
    )
    if leftover < 0:
        raise ValueError("stake rounding exceeded the bankroll")
    for step in range(leftover):
        floors[order[step % len(floors)]] += 1
    return [cents / 100.0 for cents in floors]


def expected_value(probability: float, decimal_odds: float) -> float:
    """Expected profit per unit stake. Positive means the price is plus-EV."""
    _require_probability(probability)
    _require_decimal(decimal_odds)
    return probability * decimal_odds - 1.0


def kelly_fraction(probability: float, decimal_odds: float) -> float:
    """Full Kelly fraction of bankroll for a single bet.

    Negative when the price is minus-EV. This is the one-bet formula, not a
    simultaneous Kelly over a set of overlapping wagers.
    """
    _require_probability(probability)
    _require_decimal(decimal_odds)
    return (probability * decimal_odds - 1.0) / (decimal_odds - 1.0)


def fractional_kelly_stake(
    bankroll: float,
    probability: float,
    decimal_odds: float,
    fraction: float,
) -> float:
    """Stake from a fraction of full Kelly, clamped to ``[0, bankroll]``.

    ``fraction`` is the Kelly multiplier (0.25 is quarter Kelly). Minus-EV
    prices return 0. The result is not rounded.
    """
    _require_bankroll(bankroll)
    if not isinstance(fraction, (int, float)) or isinstance(fraction, bool):
        raise TypeError("kelly fraction must be a number")
    if not 0.0 <= fraction <= 1.0:
        raise ValueError("kelly fraction must be between 0 and 1")
    growth = kelly_fraction(probability, decimal_odds)
    if growth <= 0.0:
        return 0.0
    return min(bankroll, bankroll * fraction * growth)


def _implied_map(odds: Mapping[str, float]) -> dict[str, float]:
    if len(odds) < 2:
        raise ValueError("vig removal needs at least two outcomes")
    return {str(name): implied_probability(price) for name, price in odds.items()}


def _implied_sum(decimal_odds: Sequence[float]) -> float:
    if len(decimal_odds) < 2:
        raise ValueError("arbitrage math needs at least two outcomes")
    return sum(implied_probability(price) for price in decimal_odds)


def _require_decimal(decimal_odds: float) -> None:
    if isinstance(decimal_odds, bool) or not isinstance(decimal_odds, (int, float)):
        raise TypeError("decimal odds must be a number")
    if not math.isfinite(decimal_odds) or decimal_odds <= 1.0:
        raise ValueError(f"decimal odds must be finite and greater than 1: {decimal_odds}")


def _require_probability(probability: float) -> None:
    if isinstance(probability, bool) or not isinstance(probability, (int, float)):
        raise TypeError("probability must be a number")
    if not math.isfinite(probability) or not 0.0 < probability <= 1.0:
        raise ValueError(f"probability must be in (0, 1]: {probability}")


def _require_bankroll(bankroll: float) -> None:
    if isinstance(bankroll, bool) or not isinstance(bankroll, (int, float)):
        raise TypeError("bankroll must be a number")
    if not math.isfinite(bankroll) or bankroll <= 0.0:
        raise ValueError("bankroll must be a positive finite number")


def _round_half_away(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return -int(math.floor(-value + 0.5))
