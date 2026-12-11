"""Ask Grok, through the xAI API, for a short briefing on screened prices.

The call is a chat completion on the OpenAI-compatible endpoint
``https://api.x.ai/v1/chat/completions``. The reply is constrained with
``response_format: json_schema`` so the CLI can render it without scraping prose.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from grok_edge_finder import __version__

XAI_CHAT_COMPLETIONS_URL = "https://api.x.ai/v1/chat/completions"
DEFAULT_MODEL = "grok-4.7"
USER_AGENT = f"grok-edge-finder/{__version__}"

BRIEFING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["headline", "briefs", "caveats"],
    "properties": {
        "headline": {"type": "string", "minLength": 1, "maxLength": 280},
        "briefs": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["label", "explanation", "main_risk"],
                "properties": {
                    "label": {"type": "string", "minLength": 1, "maxLength": 160},
                    "explanation": {"type": "string", "minLength": 1, "maxLength": 800},
                    "main_risk": {"type": "string", "minLength": 1, "maxLength": 400},
                },
            },
        },
        "caveats": {
            "type": "array",
            "minItems": 3,
            "maxItems": 8,
            "items": {"type": "string", "minLength": 1, "maxLength": 300},
        },
    },
}

SYSTEM_PROMPT = (
    "You write short, plain-English briefings for a sports-betting odds screen. "
    "You are careful and specific. You never promise a profit, never hype a bet, "
    "and never tell the reader to chase losses. Use only numbers and book names "
    "present in the user JSON. Do not invent prices, stakes, or injuries. "
    "Say when a list is empty. The caveats must cover account limits, line moves, "
    "and voided or repriced bets. Return only JSON matching the schema."
)


class GrokError(Exception):
    """The xAI request failed or the reply did not match the briefing schema."""


def build_chat_body(
    facts: dict[str, Any],
    *,
    model: str,
    reasoning_effort: str | None = "low",
) -> dict[str, Any]:
    user = (
        "Explain the screened opportunities in this JSON for a bettor. "
        "Stakes are alternatives sized against one bankroll, not a group of bets "
        "to place together. A no-vig price is a model, not the true probability.\n\n"
        + json.dumps(facts, indent=2, ensure_ascii=False)
    )
    body: dict[str, Any] = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "edge_briefing",
                "strict": True,
                "schema": BRIEFING_SCHEMA,
            },
        },
    }
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort
    return body


def explain_opportunities(
    facts: dict[str, Any],
    *,
    api_key: str,
    model: str = DEFAULT_MODEL,
    timeout: float = 90.0,
    opener: Any = urllib.request.urlopen,
) -> dict[str, Any]:
    """Call Grok and return the parsed briefing plus source metadata."""
    key = api_key.strip()
    if not key:
        raise GrokError("XAI_API_KEY is empty")
    body = build_chat_body(facts, model=model, reasoning_effort="low")
    try:
        payload = _post(body, api_key=key, timeout=timeout, opener=opener)
    except GrokError as exc:
        if body.get("reasoning_effort") and "reasoning_effort" in str(exc):
            body.pop("reasoning_effort", None)
            payload = _post(body, api_key=key, timeout=timeout, opener=opener)
        else:
            raise
    briefing = parse_briefing(payload)
    usage = payload.get("usage") if isinstance(payload, dict) else None
    token_usage = None
    if isinstance(usage, dict):
        token_usage = {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
        }
    return {
        "source": "grok",
        "model": model,
        "headline": briefing["headline"],
        "briefs": briefing["briefs"],
        "caveats": briefing["caveats"],
        "usage": token_usage,
        "error": None,
    }


def parse_briefing(payload: dict[str, Any]) -> dict[str, Any]:
    """Pull the JSON briefing out of a chat-completions payload."""
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise GrokError("xAI response did not include a message") from None
    text = _content_text(content).strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise GrokError("xAI message was not valid JSON") from None
    return _validate_briefing(data)


def _post(body: dict[str, Any], *, api_key: str, timeout: float, opener: Any) -> dict[str, Any]:
    request = urllib.request.Request(
        XAI_CHAT_COMPLETIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()[:500]
        raise GrokError(f"xAI API returned HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise GrokError(f"Could not reach the xAI API: {exc.reason}") from None
    except TimeoutError:
        raise GrokError("The xAI API request timed out") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GrokError("xAI API returned a non-JSON body") from None
    if not isinstance(payload, dict):
        raise GrokError("xAI API returned an unexpected payload")
    if payload.get("error"):
        message = payload["error"]
        if isinstance(message, dict):
            message = message.get("message") or message
        raise GrokError(f"xAI API returned an error: {message}")
    return payload


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                value = part.get("text") or part.get("content") or ""
                parts.append(str(value))
        return "".join(parts)
    raise GrokError("xAI message content was not text")


def _validate_briefing(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise GrokError("briefing JSON was not an object")
    headline = data.get("headline")
    briefs = data.get("briefs")
    caveats = data.get("caveats")
    if not isinstance(headline, str) or not headline.strip():
        raise GrokError("briefing is missing a headline")
    if not isinstance(briefs, list) or not isinstance(caveats, list):
        raise GrokError("briefing is missing briefs or caveats")
    if len(caveats) < 3 or not all(isinstance(item, str) and item.strip() for item in caveats):
        raise GrokError("briefing caveats must be at least three strings")
    clean_briefs: list[dict[str, str]] = []
    for brief in briefs:
        if not isinstance(brief, dict):
            raise GrokError("a briefing entry was not an object")
        label = brief.get("label")
        explanation = brief.get("explanation")
        main_risk = brief.get("main_risk")
        if not all(isinstance(value, str) and value.strip() for value in (label, explanation, main_risk)):
            raise GrokError("a briefing entry is missing label, explanation, or main_risk")
        clean_briefs.append(
            {
                "label": label.strip(),
                "explanation": explanation.strip(),
                "main_risk": main_risk.strip(),
            }
        )
    return {
        "headline": headline.strip(),
        "briefs": clean_briefs,
        "caveats": [item.strip() for item in caveats],
    }
