"""Events and prices parsed from an Odds API payload."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Quote:
    book_key: str
    book_title: str
    outcome: str
    decimal_odds: float
    last_update: str | None = None


@dataclass(frozen=True)
class Event:
    """One h2h market: two outcomes, or three when a draw is offered."""

    id: str
    sport_key: str
    sport_title: str
    commence_time: str
    home_team: str
    away_team: str
    quotes: tuple[Quote, ...]

    @property
    def label(self) -> str:
        if self.away_team and self.home_team:
            return f"{self.away_team} @ {self.home_team}"
        return self.id
