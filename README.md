# Fair Line Line Shopper API

Public read-only API behind THE FAIR LINE's line-shopping tool. A reader
picks a sport and a game, and the tool shows the same pick priced on every
sportsbook, best price highlighted, with "Not available" where a book does
not carry it.

## Data

The Odds API (https://the-odds-api.com), v4. One key, read from the
`ODDS_API_KEY` environment variable. No key is stored in this repo, and no
key is ever logged.

Odds are cached server-side for `CACHE_TTL_SECONDS` (default 300) per
sport/markets/bookmakers, so the tool does not burn Odds API credits on
every page view. The `/sports` list costs 0 credits and is cached 24h.

## Endpoints

- `GET /health` — status, whether the key is configured, last known Odds
  API quota, cache stats.
- `GET /sports` — active sports (key, group, title).
- `GET /odds?sport=basketball_nba&markets=h2h,spreads,totals&bookmakers=fanduel,draftkings,bet365,betmgm,caesars,fanatics,espnbet,pinnacle`
  — upcoming events for one sport. Each event carries `markets`, keyed by
  market (`h2h`, `spreads`, `totals`), each keyed by bookmaker. A
  bookmaker that does not carry the pick returns `null` for that market.

Example response shape (one event, moneyline):

```json
{
  "sport": "basketball_nba",
  "markets": ["h2h", "spreads", "totals"],
  "bookmakers": ["fanduel", "draftkings", "bet365"],
  "events": [
    {
      "id": "...",
      "commence_time": "2026-12-06T19:00:00Z",
      "home_team": "Boston Celtics",
      "away_team": "New York Knicks",
      "markets": {
        "h2h": {
          "fanduel": [{"name": "Boston Celtics", "price": -150, "point": null}],
          "draftkings": null,
          "bet365": [{"name": "Boston Celtics", "price": -145, "point": null}]
        }
      }
    }
  ]
}
```

## Run locally

```text
ODDS_API_KEY=<key> python3 app.py
curl "http://localhost:8000/odds?sport=basketball_nba&markets=h2h"
```

No dependencies. Python 3.11+ standard library only.

## Deploy (Render, free tier)

1. Create a free Web Service from this repo (Python, Oregon region).
2. Start command: `python3 app.py`.
3. In Render -> Environment, add `ODDS_API_KEY` with the key from
   the-odds-api.com. (The key is pasted in Render, never in the repo.)
4. Auto-Deploy off. Deploy manually.
5. Note the service URL, e.g.
   `https://fair-line-line-shopper-api.onrender.com`, and point the
   frontend tool at it.

## Errors

- `503 {"error": "odds_api_not_configured"}` — no `ODDS_API_KEY` set.
- `502 {"error": "odds_api_error", "status": 401}` — the key is invalid.
- `502 {"error": "odds_api_error", "status": 422}` — bad sport, market,
  or bookmaker key in the request.
- `502 {"error": "odds_api_error", "status": 429}` — Odds API rate limit.
