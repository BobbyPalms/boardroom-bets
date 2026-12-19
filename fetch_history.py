"""Download game results + closing lines for every non-NFL league from ESPN's public scoreboard.

  python fetch_history.py                # all leagues, incremental (only recent dates if history exists)
  python fetch_history.py nba nhl        # some leagues
  python fetch_history.py --full nba     # refetch everything since START

Writes history/<league>.csv, one row per game, home perspective (same convention as nflverse):
spread_line = expected home margin (positive = home favoured), result = home_score - away_score.
Upcoming games are included with empty scores so the model can price them.
Sources: site.api.espn.com (schedule, scores, MLB probable pitchers) + sports.core.api.espn.com (lines).
"""
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

LEAGUES = {"ncaaf": "football/college-football", "nba": "basketball/nba",
           "ncaab": "basketball/mens-college-basketball", "wnba": "basketball/wnba", "nhl": "hockey/nhl",
           "mlb": "baseball/mlb", "epl": "soccer/eng.1", "mls": "soccer/usa.1", "ucl": "soccer/uefa.champions"}
GROUPS = {"ncaaf": "80", "ncaab": "50"}  # FBS / all of Division I (default scoreboard shows only top games)
START = date(2017, 8, 1)  # ESPN's odds feed is thin before the 2017-18 seasons
THREADS = 24
OUT = Path("history")
ODDS_COLS = ["book", "home_moneyline", "away_moneyline", "draw_moneyline", "spread_line", "home_spread_odds",
             "away_spread_odds", "total_line", "over_odds", "under_odds"]


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            if i == tries - 1:
                print(f"  failed {url}: {e}")
                return {}
            time.sleep(2 * (i + 1))


def american(v):
    """'+150' / '-110' / 'EVEN' / 150 -> float American odds, else None."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if abs(v) >= 100 else None
    s = str(v).strip().upper()
    if s in ("EVEN", "EV"):
        return 100.0
    try:
        x = float(s.replace("+", ""))
        return x if abs(x) >= 100 else None
    except ValueError:
        return None


def num(v):
    """'o220.5' / 'u6.5' / '-7.5' / 220.5 -> float, else None."""
    if v is None:
        return None
    try:
        return float(str(v).strip().lstrip("ouOU").replace("+", ""))
    except ValueError:
        return None


BAD_PROVIDERS = ("live", "accuscore", "numberfire", "teamrankings")  # in-play prices and projection sites
PREFER = ("ESPN BET", "DraftKings", "consensus", "Caesars Sportsbook", "Bet365")


def parse_odds(items):
    """Pick one sportsbook from ESPN's odds list and return home-perspective lines (closing for finished games)."""
    items = [i for i in items if i.get("details") and not any(
        b in (i.get("provider") or {}).get("name", "").lower() for b in BAD_PROVIDERS)]
    if not items:
        return {}
    o = min(items, key=lambda i: PREFER.index(i["provider"]["name"]) if i["provider"]["name"] in PREFER else 99)
    hto, ato = o.get("homeTeamOdds") or {}, o.get("awayTeamOdds") or {}
    spread = num(o.get("spread"))
    nested = lambda t, k: american(((t.get("close") or {}).get(k) or {}).get("american")) or \
        american(((t.get("current") or {}).get(k) or {}).get("american"))  # MLB run-line prices since 2024
    return dict(book=o["provider"]["name"],
                home_moneyline=american(hto.get("moneyLine")), away_moneyline=american(ato.get("moneyLine")),
                draw_moneyline=american((o.get("drawOdds") or {}).get("moneyLine")),
                spread_line=None if spread is None else -spread,  # ESPN `spread` is the home line (negative = home favoured)
                home_spread_odds=american(hto.get("spreadOdds")) or nested(hto, "spread"),
                away_spread_odds=american(ato.get("spreadOdds")) or nested(ato, "spread"),
                total_line=num(o.get("overUnder")), over_odds=american(o.get("overOdds")),
                under_odds=american(o.get("underOdds")))


def rows_from(data):
    out = []
    for ev in data.get("events", []):
        season = ev.get("season") or {}
        if season.get("slug") == "preseason" or season.get("type") == 1:
            continue
        comp = (ev.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        if set(teams) != {"home", "away"}:
            continue
        h, a = teams["home"], teams["away"]
        done = ((comp.get("status") or ev.get("status") or {}).get("type") or {}).get("completed", False)
        sp = lambda c: ((c.get("probables") or [{}])[0].get("athlete") or {})
        row = dict(game_id=ev["id"], season=season.get("year"), season_type=season.get("type"),
                   start=ev.get("date"), gameday=(ev.get("date") or "")[:10],
                   home_id=h["team"].get("id"), away_id=a["team"].get("id"),
                   home_team=h["team"].get("abbreviation"), away_team=a["team"].get("abbreviation"),
                   home_score=num(h.get("score")) if done else None, away_score=num(a.get("score")) if done else None,
                   neutral=int(bool(comp.get("neutralSite"))), venue_id=(comp.get("venue") or {}).get("id"),
                   home_sp=sp(h).get("id"), away_sp=sp(a).get("id"))
        out.append(row)
    return out


def fetch(league, full=False):
    path = OUT / f"{league}.csv"
    old = pd.read_csv(path, dtype={"game_id": str, "home_id": str, "away_id": str, "home_sp": str, "away_sp": str}) \
        if path.exists() and not full else None
    start = START
    if old is not None and old.home_score.notna().any():
        start = date.fromisoformat(old.loc[old.home_score.notna(), "gameday"].max()) - timedelta(days=3)
    end = date.today() + timedelta(days=7)
    sport = LEAGUES[league]
    base = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/scoreboard?limit=1000"
    if league in GROUPS:
        base += f"&groups={GROUPS[league]}"
    # ESPN no longer accepts date ranges here: one request per day
    urls = [f"{base}&dates={start + timedelta(d):%Y%m%d}" for d in range((end - start).days + 1)]
    with ThreadPoolExecutor(THREADS) as pool:
        new = pd.DataFrame([r for d in pool.map(get, urls) for r in rows_from(d)])
    if new.empty and old is None:
        print(f"{league}: no games")
        return
    # Odds live on ESPN's core API, one request per game. Finished games keep their closing line,
    # so only games without a line or not yet final are (re)fetched.
    new = new.merge(old[["game_id"] + ODDS_COLS], on="game_id", how="left") if old is not None and not new.empty \
        else new.reindex(columns=list(new.columns) + ODDS_COLS)
    need = new.index[new.book.isna() | new.home_score.isna()] if not new.empty else []
    core = sport.replace("/", "/leagues/")
    odds_urls = [f"https://sports.core.api.espn.com/v2/sports/{core}/events/{g}/competitions/{g}/odds"
                 for g in new.loc[need, "game_id"]]
    with ThreadPoolExecutor(THREADS) as pool:
        odds = pd.DataFrame([parse_odds(d.get("items", [])) for d in pool.map(get, odds_urls)],
                            index=need, columns=ODDS_COLS)
    new = new.astype(dict.fromkeys(ODDS_COLS, object))  # pandas 3.1 refuses None into float columns
    new.loc[need, ODDS_COLS] = odds
    df = pd.concat([old, new]) if old is not None else new
    df = df.drop_duplicates("game_id", keep="last").sort_values(["gameday", "game_id"])
    OUT.mkdir(exist_ok=True)
    df.to_csv(path, index=False)
    played = df[df.home_score.notna()]
    cov = played.groupby("season").agg(games=("game_id", "size"), ml=("home_moneyline", "count"),
                                       spread=("spread_line", "count"), total=("total_line", "count"),
                                       sp=("home_sp", "count"))
    print(f"{league}: {len(df)} rows, {len(urls)} days, {len(odds_urls)} odds requests; per season:\n{cov.to_string()}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--full"]
    for lg in args or LEAGUES:
        fetch(lg, full="--full" in sys.argv)
