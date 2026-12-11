"""Load h2h odds from The Odds API or from a saved JSON payload."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from grok_edge_finder import __version__
from grok_edge_finder.models import Event, Quote
from grok_edge_finder.odds_math import american_to_decimal

ODDS_API_HOST = "https://api.the-odds-api.com"
USER_AGENT = f"grok-edge-finder/{__version__}"


class OddsApiError(Exception):
    """The Odds API request failed or the payload could not be used."""


class ApiUsage:
    def __init__(
        self,
        requests_remaining: int | None = None,
        requests_used: int | None = None,
        requests_last: int | None = None,
    ) -> None:
        self.requests_remaining = requests_remaining
        self.requests_used = requests_used
        self.requests_last = requests_last

    def as_dict(self) -> dict[str, int | None]:
        return {
            "requests_remaining": self.requests_remaining,
            "requests_used": self.requests_used,
            "requests_last": self.requests_last,
        }


def bundled_sample_path() -> Path:
    return Path(__file__).resolve().parent / "data" / "sample_odds.json"


def build_odds_url(
    *,
    sport: str,
    market: str,
    regions: str | None,
    books: str | None,
) -> str:
    """URL for one odds request. The API key is sent as a header, not here."""
    sport_key = _token(sport, "sport")
    params: dict[str, str] = {
        "markets": _token(market, "market"),
        "oddsFormat": "decimal",
        "dateFormat": "iso",
    }
    if books:
        params["bookmakers"] = _csv(books, "bookmaker")
    else:
        if not regions:
            raise ValueError("pass --regions or --books")
        params["regions"] = _csv(regions, "region")
    query = urllib.parse.urlencode(params)
    return f"{ODDS_API_HOST}/v4/sports/{urllib.parse.quote(sport_key)}/odds/?{query}"


def fetch_odds(
    *,
    sport: str,
    api_key: str,
    market: str = "h2h",
    regions: str | None = "us",
    books: str | None = None,
    timeout: float = 20.0,
    opener: Any = urllib.request.urlopen,
) -> tuple[list[Any], ApiUsage]:
    """GET the odds feed. ``opener`` matches ``urllib.request.urlopen``."""
    key = api_key.strip()
    if not key:
        raise OddsApiError(
            "ODDS_API_KEY is not set. Copy .env.example to .env, or run with --demo."
        )
    url = build_odds_url(sport=sport, market=market, regions=regions, books=books)
    request = urllib.request.Request(
        url,
        headers={
            "x-api-key": key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read()
            usage = _usage_from_headers(getattr(response, "headers", None))
    except OddsApiError:
        raise
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()
        message = _error_message(detail) or f"HTTP {exc.code}"
        raise OddsApiError(f"The Odds API returned {message}") from None
    except urllib.error.URLError as exc:
        raise OddsApiError(f"Could not reach The Odds API: {exc.reason}") from None
    except TimeoutError:
        raise OddsApiError("The Odds API request timed out") from None

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise OddsApiError("The Odds API returned a non-JSON body") from None
    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("error_code") or "unexpected payload"
        raise OddsApiError(f"The Odds API returned {message}")
    if not isinstance(payload, list):
        raise OddsApiError("The Odds API returned an unexpected payload")
    return payload, usage


def load_odds_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise OddsApiError(f"Could not read odds file: {exc}") from None
    except json.JSONDecodeError as exc:
        raise OddsApiError(f"Odds file is not valid JSON: {exc}") from None


def parse_events(payload: Any, *, market: str = "h2h") -> tuple[list[Event], list[str]]:
    """Parse an Odds API list, or ``{"odds_format", "events"}``.

    Returns events and human-readable warnings for rows that were skipped.
    Decimal prices are the default. A negative price selects American odds
    for the whole payload. Set ``odds_format`` to ``"american"`` when every
    price is a positive American number.
    """
    odds_format, events = _unwrap(payload)
    if odds_format is None:
        odds_format = _detect_format(events)
    if odds_format not in {"decimal", "american"}:
        raise OddsApiError(f"unsupported odds_format: {odds_format}")

    parsed: list[Event] = []
    warnings: list[str] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            warnings.append(f"event {index} was not an object and was skipped")
            continue
        quotes, quote_warnings = _quotes(event, market=market, odds_format=odds_format)
        warnings.extend(quote_warnings)
        if not quotes:
            continue
        event_id = str(event.get("id") or f"event-{index}")
        parsed.append(
            Event(
                id=event_id,
                sport_key=str(event.get("sport_key") or ""),
                sport_title=str(event.get("sport_title") or event.get("sport_key") or ""),
                commence_time=str(event.get("commence_time") or ""),
                home_team=str(event.get("home_team") or ""),
                away_team=str(event.get("away_team") or ""),
                quotes=tuple(quotes),
            )
        )
    return parsed, warnings


def _unwrap(payload: Any) -> tuple[str | None, list[Any]]:
    if isinstance(payload, list):
        return None, payload
    if isinstance(payload, dict):
        events = payload.get("events", payload.get("data"))
        if isinstance(events, list):
            fmt = payload.get("odds_format")
            return (str(fmt) if fmt else None), events
    raise OddsApiError(
        "Odds JSON must be a list of events, or an object with an events list."
    )


def _detect_format(events: list[Any]) -> str:
    for event in events:
        if not isinstance(event, dict):
            continue
        for book in event.get("bookmakers") or []:
            if not isinstance(book, dict):
                continue
            for market in book.get("markets") or []:
                if not isinstance(market, dict):
                    continue
                for outcome in market.get("outcomes") or []:
                    price = outcome.get("price") if isinstance(outcome, dict) else None
                    if isinstance(price, (int, float)) and not isinstance(price, bool) and price < 0:
                        return "american"
    return "decimal"


def _quotes(
    event: dict[str, Any],
    *,
    market: str,
    odds_format: str,
) -> tuple[list[Quote], list[str]]:
    event_id = str(event.get("id") or event.get("home_team") or "event")
    quotes: list[Quote] = []
    warnings: list[str] = []
    best: dict[tuple[str, str], Quote] = {}
    for book in event.get("bookmakers") or []:
        if not isinstance(book, dict):
            continue
        book_key = str(book.get("key") or "").strip()
        book_title = str(book.get("title") or book_key).strip()
        updated = book.get("last_update")
        last_update = str(updated) if updated else None
        if not book_key:
            warnings.append(f"{event_id}: skipped a bookmaker with no key")
            continue
        for market_row in book.get("markets") or []:
            if not isinstance(market_row, dict) or market_row.get("key") != market:
                continue
            market_updated = market_row.get("last_update") or last_update
            for outcome in market_row.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                name = " ".join(str(outcome.get("name") or "").split())
                if not name:
                    continue
                price = outcome.get("price")
                try:
                    decimal = _to_decimal(price, odds_format)
                except (TypeError, ValueError):
                    warnings.append(f"{event_id}: skipped {book_title} {name} price {price!r}")
                    continue
                quote = Quote(
                    book_key=book_key,
                    book_title=book_title or book_key,
                    outcome=name,
                    decimal_odds=decimal,
                    last_update=str(market_updated) if market_updated else None,
                )
                slot = (book_key, _norm(name))
                current = best.get(slot)
                if current is None or quote.decimal_odds > current.decimal_odds:
                    best[slot] = quote
    quotes.extend(best.values())
    return quotes, warnings


def _to_decimal(price: Any, odds_format: str) -> float:
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        raise TypeError("price is not a number")
    if odds_format == "american":
        return american_to_decimal(float(price))
    if price <= 1.0:
        raise ValueError("decimal price must be greater than 1")
    return float(price)


def _usage_from_headers(headers: Any) -> ApiUsage:
    return ApiUsage(
        requests_remaining=_header_int(headers, "x-requests-remaining"),
        requests_used=_header_int(headers, "x-requests-used"),
        requests_last=_header_int(headers, "x-requests-last"),
    )


def _header_int(headers: Any, name: str) -> int | None:
    if headers is None or not hasattr(headers, "get"):
        return None
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _error_message(body: str) -> str:
    if not body:
        return ""
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return body[:300]
    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("error_code")
        if message:
            return str(message)[:300]
    return body[:300]


def _token(value: str, label: str) -> str:
    text = value.strip()
    if not text or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789_" for character in text):
        raise ValueError(f"invalid {label}: {value!r}")
    return text


def _csv(value: str, label: str) -> str:
    parts = [part.strip() for part in value.split(",")]
    if not parts or any(not part for part in parts):
        raise ValueError(f"invalid {label} list: {value!r}")
    return ",".join(_token(part, label) for part in parts)


def _norm(name: str) -> str:
    return " ".join(name.split()).casefold()
