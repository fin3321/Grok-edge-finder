import math

import pytest

from grok_edge_finder.odds_math import (
    allocate_stakes,
    american_to_decimal,
    arb_stakes,
    arbitrage_roi,
    decimal_to_american,
    devig_additive,
    devig_proportional,
    expected_value,
    fractional_kelly_stake,
    implied_probability,
    kelly_fraction,
)


@pytest.mark.parametrize(
    ("american", "decimal"),
    [
        (100, 2.0),
        (150, 2.5),
        (250, 3.5),
        (-100, 2.0),
        (-110, 1.0 + 100.0 / 110.0),
        (-150, 1.0 + 100.0 / 150.0),
        (-200, 1.5),
    ],
)
def test_american_to_decimal(american: int, decimal: float) -> None:
    assert american_to_decimal(american) == pytest.approx(decimal)


@pytest.mark.parametrize("american", [-110, -105, 100, 150, 250, -200, -150])
def test_american_roundtrip(american: int) -> None:
    assert decimal_to_american(american_to_decimal(american)) == american


def test_decimal_to_american_signs() -> None:
    assert decimal_to_american(2.0) == 100
    assert decimal_to_american(3.0) == 200
    assert decimal_to_american(1.5) == -200
    assert decimal_to_american(2.15) == 115
    assert decimal_to_american(2.05) == 105


@pytest.mark.parametrize("american", [0, 50, -50, 99, -99])
def test_invalid_american(american: int) -> None:
    with pytest.raises(ValueError):
        american_to_decimal(american)


@pytest.mark.parametrize("decimal", [1.0, 0.5, 0.0, -2.0, math.inf])
def test_invalid_decimal(decimal: float) -> None:
    with pytest.raises(ValueError):
        implied_probability(decimal)


def test_implied_probability() -> None:
    assert implied_probability(2.0) == 0.5
    assert implied_probability(4.0) == 0.25


def test_proportional_devig_even_money_and_known_pair() -> None:
    assert devig_proportional({"a": 2.0, "b": 2.0}) == {"a": 0.5, "b": 0.5}
    fair = devig_proportional({"a": 1.8, "b": 2.2})
    assert fair["a"] == pytest.approx(0.55)
    assert fair["b"] == pytest.approx(0.45)
    assert sum(fair.values()) == pytest.approx(1.0)


def test_proportional_devig_three_way_sums_to_one_and_preserves_order() -> None:
    odds = {"home": 2.5, "draw": 3.4, "away": 3.2}
    raw = {name: 1.0 / price for name, price in odds.items()}
    fair = devig_proportional(odds)
    assert sum(fair.values()) == pytest.approx(1.0)
    assert all(fair[name] < raw[name] for name in odds)
    assert list(fair) == ["home", "draw", "away"]


def test_additive_devig_differs_from_proportional_and_sums_to_one() -> None:
    odds = {"a": 1.8, "b": 2.2}
    additive = devig_additive(odds)
    proportional = devig_proportional(odds)
    assert sum(additive.values()) == pytest.approx(1.0)
    assert additive["a"] != pytest.approx(proportional["a"])
    assert all(probability > 0 for probability in additive.values())


def test_devig_rejects_a_single_outcome() -> None:
    with pytest.raises(ValueError):
        devig_proportional({"only": 1.9})


def test_arbitrage_roi_and_equal_payouts() -> None:
    assert arbitrage_roi([2.1, 2.1]) == pytest.approx(0.05)
    assert arbitrage_roi([1.91, 1.91]) is None
    prices = [2.5, 2.0]
    roi = arbitrage_roi(prices)
    assert roi is not None and roi > 0
    stakes = arb_stakes(1000, prices)
    assert sum(stakes) == pytest.approx(1000)
    payouts = [stake * price for stake, price in zip(stakes, prices, strict=True)]
    assert payouts[0] == pytest.approx(payouts[1])
    assert payouts[0] - 1000 == pytest.approx(1000 * roi)


def test_three_way_arbitrage_stakes() -> None:
    prices = [2.55, 3.55, 3.30]
    roi = arbitrage_roi(prices)
    assert roi is not None and roi > 0
    stakes = arb_stakes(1000, prices)
    payouts = [stake * price for stake, price in zip(stakes, prices, strict=True)]
    assert payouts[0] == pytest.approx(payouts[1])
    assert payouts[1] == pytest.approx(payouts[2])
    cents = allocate_stakes(1000, prices)
    assert sum(cents) == pytest.approx(1000)
    assert all(abs(rounded - raw) < 0.02 for rounded, raw in zip(cents, stakes, strict=True))


def test_allocate_stakes_even_split_is_exact() -> None:
    assert allocate_stakes(1000, [2.1, 2.1]) == [500.0, 500.0]


def test_expected_value_and_kelly() -> None:
    assert expected_value(0.5, 2.2) == pytest.approx(0.1)
    assert expected_value(0.4, 2.5) == pytest.approx(0.0)
    assert kelly_fraction(0.55, 2.0) == pytest.approx(0.1)
    assert kelly_fraction(0.4, 2.0) == pytest.approx(-0.2)
    assert fractional_kelly_stake(1000, 0.55, 2.0, 0.25) == pytest.approx(25)
    assert fractional_kelly_stake(1000, 0.4, 2.0, 0.25) == 0
    assert fractional_kelly_stake(1000, 1.0, 2.0, 1.0) == pytest.approx(1000)


def test_kelly_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        kelly_fraction(0.0, 2.0)
    with pytest.raises(ValueError):
        fractional_kelly_stake(0, 0.5, 2.0, 0.25)
    with pytest.raises(ValueError):
        fractional_kelly_stake(100, 0.5, 2.0, 1.5)
    with pytest.raises(ValueError):
        arbitrage_roi([2.0])
