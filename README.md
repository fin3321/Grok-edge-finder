# grok-edge-finder

A Python 3.11+ CLI that screens moneyline prices for cross-book arbitrage and for plus-EV bets against a no-vig line, then asks Grok to explain the ones worth reading and the ways they fail.

It reads [The Odds API](https://the-odds-api.com) (free tier) and calls Grok through the xAI API at `https://api.x.ai/v1`. Author: [@fin3321](https://x.com/fin3321).

The tool does not place bets. It does not log into a sportsbook. It prints a screen and a short briefing.

## Demo

No keys required. The sample slate is bundled and the briefing is written locally when `XAI_API_KEY` is unset:

```bash
python -m pip install -e .
python -m grok_edge_finder --demo
```

The sample is four constructed events, not a live board: a two-way NFL arbitrage against a Pinnacle line, an NFL game where every price is inside the no-vig number, an NBA price that is plus-EV but not an arbitrage, and a three-way soccer arbitrage with no Pinnacle price. The screen portion of that command:

```text
grok-edge-finder  0.1.0
bundled sample, offline  ·  all sports  ·  h2h  ·  $1,000.00 bankroll
0.25 Kelly  ·  min EV 1%
Screened 4 events across BetMGM, Caesars, DraftKings, FanDuel, Pinnacle.
Fair line: Pinnacle on 3 events, market average on 1 event.
Pinnacle is an eu book. Add it with --books to use it on every event.
No edge cleared the filters on Dallas Cowboys @ Philadelphia Eagles.
1 more price is hidden by --top 5.

Arbitrage  (2)
╭───────────────────── Kansas City Chiefs @ Buffalo Bills ─────────────────────╮
│ ROI 4.940%   profit $49.40   2-way   Dec 13 18:00Z   implied 95.3%           │
│  Buffalo Bills        FanDuel      +115 (2.15)   $488.10                     │
│  Kansas City Chiefs   DraftKings   +105 (2.05)   $511.90                     │
╰──────────────────────────────────────────────────────────────────────────────╯
╭───────────────────────────── Arsenal @ Chelsea ──────────────────────────────╮
│ ROI 2.367%   profit $23.67   3-way   Dec 12 15:00Z   implied 97.7%           │
│  Arsenal   DraftKings   +155 (2.55)   $401.44                                │
│  Chelsea   BetMGM       +230 (3.30)   $310.20                                │
│  Draw      FanDuel      +255 (3.55)   $288.36                                │
╰──────────────────────────────────────────────────────────────────────────────╯

+EV vs no-vig line  (5)
+5.28%   $11.49   Buffalo Bills +115 (2.15) at FanDuel
fair 49.0% Pinnacle  ·  Kansas City Chiefs @ Buffalo Bills
+4.65%   $11.06   Los Angeles Lakers +105 (2.05) at FanDuel
fair 51.0% Pinnacle  ·  Los Angeles Lakers @ Boston Celtics
+4.61%   $10.98   Kansas City Chiefs +105 (2.05) at DraftKings
fair 51.0% Pinnacle  ·  Kansas City Chiefs @ Buffalo Bills
+3.75%   $4.08   Chelsea +230 (3.30) at BetMGM
fair 31.4% market avg  ·  Arsenal @ Chelsea
+2.57%   $2.52   Draw +255 (3.55) at FanDuel
fair 28.9% market avg  ·  Arsenal @ Chelsea
```

The full run continues into a briefing panel. Without a Grok key the panel is labeled as a local stand-in and restates each row, including the Chiefs/Bills split ($488.10 at FanDuel, $511.90 at DraftKings, about $49.40 if both are accepted). With `XAI_API_KEY` set, that same panel is Grok's reply. `--json` prints the whole report, including the briefing, as one JSON object.

## What it does

For one sport and the h2h market (two outcomes, or three when a draw is listed):

1. **Arbitrage.** It takes the best decimal price on each outcome across books. If those implied probabilities sum to less than 1, it splits the bankroll so every outcome returns the same amount and reports the ROI.
2. **Plus-EV.** It builds a no-vig probability for each outcome. Pinnacle's proportional no-vig line is the reference when that book posts every outcome. Otherwise the reference is the average of each complete book's no-vig line. A price is plus-EV when `fair probability × decimal odds − 1` clears `--min-ev`. The suggested stake is fractional Kelly.

Each stake is sized on its own against the full bankroll. The figures are alternatives. Adding them double-counts the bankroll, and the single-bet Kelly formula is not a simultaneous stake across several bets.

Default live region is `us`. Pinnacle is an `eu` book on The Odds API. Asking for `us` and `eu` together spends two credits. Up to ten bookmaker keys in `--books` cost one credit, so the usual sharp-line request is one call:

```bash
python -m grok_edge_finder \
  --sport americanfootball_nfl \
  --books draftkings,fanduel,betmgm,caesars,pinnacle
```

Other sport keys follow The Odds API, for example `americanfootball_ncaaf` and `basketball_nba`.

## Quickstart

```bash
git clone https://github.com/fin3321/Grok-edge-finder.git
cd Grok-edge-finder
python -m pip install -e ".[dev]"
python -m grok_edge_finder --demo
python -m pytest
```

Live board, one Odds API request per run:

```bash
cp .env.example .env
# set ODDS_API_KEY and, for the Grok panel, XAI_API_KEY
python -m grok_edge_finder --sport basketball_nba --bankroll 500
```

| Variable | Required | Purpose |
| --- | --- | --- |
| `ODDS_API_KEY` | Live runs | The Odds API key from [the-odds-api.com](https://the-odds-api.com). Sent as the `x-api-key` header, not in the URL. |
| `XAI_API_KEY` | Grok panel | xAI key from [console.x.ai](https://console.x.ai). `--demo` runs without it. |
| `GROK_MODEL` | No | Overrides the default model `grok-4.7`. `--model` wins if both are set. |

`.env.example` has empty values. Existing environment variables are kept. The free Odds API tier is small: each run is one request (one credit per region, or one credit per ten books). Do not poll it in a loop.

A saved response can be replayed with `--odds-file`. A raw list of events is the Odds API shape. Wrap it as `{"odds_format": "american", "events": [...]}` when every price is American. A negative price in a raw list is read as American odds.

## How Grok is used

Grok writes the briefing. The screen does not depend on it, and a failed call still prints the tables.

After the rows are chosen, `grok_edge_finder.grok_client` POSTs them to `https://api.x.ai/v1/chat/completions`. The body sets `response_format` to a strict JSON schema named `edge_briefing`:

- `headline` — one sentence on what cleared the filters
- `briefs[]` — `label`, `explanation`, `main_risk` for each shown row
- `caveats` — at least three, and the prompt requires account limits, line moves, and voided or repriced bets

The system prompt tells the model to use only numbers and book names from that JSON, to treat stakes as alternatives, and to avoid promising a profit. Temperature is 0.2. `reasoning_effort` is `low`; if the model rejects that field the client retries once without it. The default model is `grok-4.7`.

The panel shows the model name, the endpoint, and token counts when the API returns them. With no key, or with `--no-grok`, the panel is a local restatement of the same rows and says Grok was not called.

## Odds math

Conversions, vig removal, arbitrage, and Kelly live in `grok_edge_finder.odds_math` and are covered by `tests/test_odds_math.py`.

- American `a > 0` converts as `1 + a/100`. American `a < 0` converts as `1 + 100/|a|`. Even money (`+100` and `-100`) is decimal 2.0, which converts back to `+100`.
- Vig-included implied probability is `1 / decimal`.
- Proportional no-vig divides each implied probability by the sum. That is the method the screen uses. Additive removal (an equal share of the overround) is implemented and tested; it raises if a longshot would go non-positive.
- Arbitrage ROI is `1 / Σ(1/oᵢ) − 1` on the best price of each mutually exclusive outcome. Stakes are `bankroll × (1/oᵢ) / Σ(1/o)`, then rounded to cents that still sum to the bankroll.
- Expected value per unit stake is `p × o − 1`.
- Full Kelly fraction of bankroll is `(p × o − 1) / (o − 1)`. The CLI multiplies that by `--kelly-fraction` (default `0.25`) and clamps the stake to the bankroll. A minus-EV price gets a stake of 0.

Worked sample, Chiefs at Bills, bankroll $1,000. Best prices are Bills 2.15 (FanDuel) and Chiefs 2.05 (DraftKings):

```text
implied sum = 1/2.15 + 1/2.05 = 0.9529
ROI         = 1/0.9529 − 1 = 4.940%
profit      = $49.40
stakes      = $488.10 on the Bills, $511.90 on the Chiefs
```

Pinnacle's no-vig line on that game is about 49.0% Bills and 51.0% Chiefs. FanDuel's Bills price is +5.28% EV, and a quarter-Kelly stake is $11.49. Those two bets are the same prices as the arbitrage legs. They are not an extra bankroll on top of the $1,000 split.

## CLI

```text
python -m grok_edge_finder --demo
python -m grok_edge_finder --demo --json
python -m grok_edge_finder --sport basketball_nba --bankroll 500
grok-edge-finder --help
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `--sport` | `americanfootball_nfl` on live runs | Odds API sport key. Demo and `--odds-file` default to every event in the file. |
| `--regions` | `us` | Book regions. Not sent when `--books` is set. |
| `--books` | | Comma-separated book keys. Replaces `--regions`. |
| `--bankroll` | `1000` | Budget each stake is sized against. |
| `--kelly-fraction` | `0.25` | Fraction of full Kelly. |
| `--min-ev` | `1` | Minimum plus-EV, in percent. |
| `--min-roi` | `0` | Minimum arbitrage ROI, in percent. |
| `--top` | `5` | Max arbitrage rows and max plus-EV rows. |
| `--sharp` | `pinnacle` | Book key used as the no-vig reference when it is complete. |
| `--model` | `grok-4.7` | xAI model id. |
| `--json` | | Print the report as JSON. |
| `--demo` | | Bundled sample. Does not call The Odds API. |
| `--odds-file` | | Screen a saved JSON payload. |
| `--no-grok` | | Local briefing, even if `XAI_API_KEY` is set. |

`--market` accepts only `h2h` in this version. Exit code 0 means the screen ran. Exit code 1 is a feed or file error. Exit code 2 is a bad flag. A Grok failure keeps exit code 0 and records the error on the briefing.

## Tests

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

GitHub Actions (`.github/workflows/ci.yml`) runs that on Python 3.11 and 3.12.

## Responsible gambling

This is a calculator and a paragraph of commentary. It is not a recommendation to bet, and it is not a prediction of who wins. You must be 21 or older where that is the legal age. If gambling is a problem, call 1-800-GAMBLER in the United States.

Books limit or close accounts that beat the closing line. A price can move or be rejected before every leg of an arbitrage is filled, and what remains is an ordinary bet. Bets are voided or repriced after postponements, bad listings, and obvious errors; a related hedge does not void with them. Pinnacle's price in this feed can lag the book. A no-vig probability is a model. Only use money you can afford to lose, and do not chase losses.

## Roadmap

- Spreads and totals, compared only when the handicap or total is the same number
- Closing-line value against the same no-vig reference
- One run that screens several sports, still with a single explicit request per sport so quota stays visible
- A bankroll split across simultaneous arbs, instead of sizing each one against the full bankroll
- The xAI Responses API if chat completions stops being the right client

## License

MIT. Copyright 2026 [@fin3321](https://x.com/fin3321).
