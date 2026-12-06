#!/usr/bin/env python3
"""Fair Line Line Shopper API.

Public read-only API behind THE FAIR LINE's line-shopping tool. Given a
sport, it returns every upcoming event with the same pick priced on every
sportsbook, so readers can shop the line. A book that does not carry the
pick comes back as null, and the frontend shows "Not available".

Data: The Odds API (https://the-odds-api.com), v4.
Auth: ODDS_API_KEY environment variable. No key is stored in this repo.
No key is ever logged. Only status codes and credit counts are logged.

Endpoints:
  GET /health
      Service status, whether the Odds API key is configured, last known
      Odds API quota (requests remaining/used), and cache stats.
  GET /sports
      Sports available from The Odds API (active only). Costs 0 credits.
      Cached for 24 hours.
  GET /odds?sport=<sport_key>&markets=h2h,spreads,totals&bookmakers=<csv>
      Upcoming events for one sport with per-book prices, normalized.
      markets defaults to h2h,spreads,totals. bookmakers defaults to the
      Fair Line set (see DEFAULT_BOOKMAKERS). Results are cached for
      CACHE_TTL_SECONDS (default 300) to protect Odds API credits.

Run locally:
  ODDS_API_KEY=<key> python3 app.py
  curl "http://localhost:8000/odds?sport=basketball_nba&markets=h2h"

Deploy: Render free web service, start command `python3 app.py`.
Set ODDS_API_KEY in Render -> Environment. PORT is set by Render.
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ODDS_API_BASE = "https://api.the-odds-api.com/v4"
DEFAULT_BOOKMAKERS = "fanduel,draftkings,bet365,betmgm,caesars,fanatics,espnbet,pinnacle"
DEFAULT_MARKETS = "h2h,spreads,totals"
CACHE_TTL_SECONDS = int(os.environ.get("CACHE_TTL_SECONDS", "300"))
SPORTS_CACHE_TTL_SECONDS = 24 * 60 * 60
PORT = int(os.environ.get("PORT", "8000"))

_cache = {}
_cache_lock = threading.Lock()
_quota = {"remaining": None, "used": None, "last": None, "updated_at": None}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise RuntimeError("redirect refused, verify the endpoint")


def _api_key():
    return os.environ.get("ODDS_API_KEY", "").strip()


def _odds_api_get(path, params):
    """Call The Odds API. Returns (status, data, headers). Never logs the key."""
    query = urllib.parse.urlencode(params)
    url = ODDS_API_BASE + path + "?" + query
    request = urllib.request.Request(url)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
            _record_quota(response.headers)
            return response.status, json.loads(response.read().decode("utf-8")), response.headers
    except urllib.error.HTTPError as exc:
        _record_quota(exc.headers)
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"message": exc.reason}
        return exc.code, body, exc.headers


def _record_quota(headers):
    if headers is None:
        return
    remaining = headers.get("x-requests-remaining")
    used = headers.get("x-requests-used")
    last = headers.get("x-requests-last")
    if remaining is not None or used is not None:
        _quota["remaining"] = remaining
        _quota["used"] = used
        _quota["last"] = last
        _quota["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _cache_get(key):
    with _cache_lock:
        entry = _cache.get(key)
        if entry and time.time() < entry["expires_at"]:
            return entry["value"]
        if entry:
            del _cache[key]
        return None


def _cache_set(key, value, ttl):
    with _cache_lock:
        _cache[key] = {"value": value, "expires_at": time.time() + ttl}


def _cache_stats():
    with _cache_lock:
        return {"entries": len(_cache)}


def _normalize_event(event, bookmakers, markets):
    """One event -> per-market, per-book prices. Missing book/market is None."""
    by_book = {}
    for book in event.get("bookmakers", []):
        key = book.get("key")
        if key not in bookmakers:
            continue
        by_book[key] = {}
        for market in book.get("markets", []):
            mkey = market.get("key")
            if mkey not in markets:
                continue
            outcomes = []
            for outcome in market.get("outcomes", []):
                outcomes.append(
                    {
                        "name": outcome.get("name"),
                        "price": outcome.get("price"),
                        "point": outcome.get("point"),
                    }
                )
            by_book[key][mkey] = outcomes

    normalized_markets = {}
    for mkey in markets:
        per_book = {}
        for book_key in bookmakers:
            per_book[book_key] = by_book.get(book_key, {}).get(mkey)
        normalized_markets[mkey] = per_book

    return {
        "id": event.get("id"),
        "sport_key": event.get("sport_key"),
        "sport_title": event.get("sport_title"),
        "commence_time": event.get("commence_time"),
        "home_team": event.get("home_team"),
        "away_team": event.get("away_team"),
        "markets": normalized_markets,
    }


def _best_price(outcomes, side_name):
    """Best (highest) American price for one side, or None."""
    if not outcomes:
        return None
    prices = [o["price"] for o in outcomes if o.get("name") == side_name and o.get("price") is not None]
    return max(prices) if prices else None


def get_sports():
    cached = _cache_get("sports")
    if cached is not None:
        return 200, cached
    if not _api_key():
        return 503, {"error": "odds_api_not_configured"}
    status, data, _headers = _odds_api_get("/sports/", {"apiKey": _api_key()})
    if status != 200:
        return status, data
    active = [s for s in data if s.get("active")]
    result = {
        "sports": [
            {"key": s.get("key"), "group": s.get("group"), "title": s.get("title")}
            for s in active
        ]
    }
    _cache_set("sports", result, SPORTS_CACHE_TTL_SECONDS)
    return 200, result


def get_odds(sport, markets, bookmakers):
    cache_key = "odds:%s:%s:%s" % (sport, ",".join(markets), ",".join(bookmakers))
    cached = _cache_get(cache_key)
    if cached is not None:
        cached = dict(cached)
        cached["cached"] = True
        return 200, cached
    if not _api_key():
        return 503, {"error": "odds_api_not_configured"}
    status, data, _headers = _odds_api_get(
        "/sports/%s/odds/" % urllib.parse.quote(sport),
        {
            "apiKey": _api_key(),
            "regions": "us",
            "markets": ",".join(markets),
            "bookmakers": ",".join(bookmakers),
            "oddsFormat": "american",
            "dateFormat": "iso",
        },
    )
    if status != 200:
        return status, {"error": "odds_api_error", "status": status, "detail": data}
    events = [_normalize_event(e, bookmakers, markets) for e in data]
    result = {
        "sport": sport,
        "markets": markets,
        "bookmakers": bookmakers,
        "events": events,
        "cached": False,
    }
    _cache_set(cache_key, result, CACHE_TTL_SECONDS)
    return 200, result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Keep logs free of query strings (they can carry nothing sensitive,
        # but the habit keeps keys out of logs by construction).
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "odds_api_configured": bool(_api_key()),
                    "quota": _quota,
                    "cache": _cache_stats(),
                    "cache_ttl_seconds": CACHE_TTL_SECONDS,
                },
            )
            return

        if path == "/sports":
            status, payload = get_sports()
            self._send_json(status, payload)
            return

        if path == "/odds":
            sport = (query.get("sport") or [None])[0]
            if not sport:
                self._send_json(400, {"error": "missing_sport"})
                return
            markets = (query.get("markets") or [DEFAULT_MARKETS])[0].split(",")
            markets = [m.strip() for m in markets if m.strip()]
            bookmakers = (query.get("bookmakers") or [DEFAULT_BOOKMAKERS])[0].split(",")
            bookmakers = [b.strip() for b in bookmakers if b.strip()]
            status, payload = get_odds(sport, markets, bookmakers)
            self._send_json(status, payload)
            return

        self._send_json(404, {"error": "not_found"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("fair-line-line-shopper-api listening on port %d" % PORT, flush=True)
    print("odds api configured: %s" % bool(_api_key()), flush=True)
    server.serve_forever()
