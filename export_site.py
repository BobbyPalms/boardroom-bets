"""Write the static site's data: site/data/nfl.json, backtest.json, espn/<league>.json.

  python model.py refresh && python export_site.py
Run by .github/workflows/site.yml on a schedule. The site falls back to a market-only view if a file is missing.
"""
import json
import math
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import model as m

OUT = Path("site/data")
LEAGUES = {"nfl": "football/nfl", "ncaaf": "football/college-football", "nba": "basketball/nba",
           "ncaab": "basketball/mens-college-basketball", "wnba": "basketball/wnba", "nhl": "hockey/nhl",
           "mlb": "baseball/mlb", "epl": "soccer/eng.1", "mls": "soccer/usa.1", "ucl": "soccer/uefa.champions"}
NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(x):
    """NaN/inf -> None, numpy scalars -> Python, floats rounded for smaller files."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if hasattr(x, "item"):
        x = x.item()
    if isinstance(x, float):
        return None if not math.isfinite(x) else round(x, 4)
    return x


def write(name, obj):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(clean(obj), separators=(",", ":"), allow_nan=False))


def backtest_bets(f):
    played = f[f.result.notna()]
    bets, mae = [], []
    for s in range(m.FIRST_TEST_SEASON, int(played.season.max()) + 1):
        train, test = played[played.season < s], played[played.season == s]
        sm, tm, s_sd, t_sd = m.fit(train)
        bets.append(m.candidate_bets(test, sm, tm, s_sd, t_sd, min_ev=0.0))
        mae.append(pd.DataFrame(dict(margin_model=(test.result - sm.predict(test[m.SPREAD_X])).abs(),
                                     margin_market=(test.result - test.spread_line).abs(),
                                     total_model=(test.total - tm.predict(test[m.TOTAL_X])).abs(),
                                     total_market=(test.total - test.total_line).abs())))
    b = pd.concat(bets, ignore_index=True)
    b["profit"] = b.apply(m.grade, axis=1)
    cols = ["season", "gameday", "game_id", "market", "bet", "p", "dec", "ev", "profit"]
    return dict(generated=NOW, mae=pd.concat(mae).mean().to_dict(), cols=cols, bets=b[cols].values.tolist())


def nfl_games(f):
    played, up = f[f.result.notna()], f[f.result.isna() & f.spread_line.notna()]
    sm, tm, s_sd, t_sd = m.fit(played)
    feats = [c for c in dict.fromkeys(m.SPREAD_X + m.TOTAL_X + m.GEO_X) if c not in ("spread_line", "total_line")]
    bets = m.candidate_bets(up, sm, tm, s_sd, t_sd, min_ev=-1.0)
    games = []
    for r in up.itertuples():
        x = up.loc[[r.Index]]
        pm, pt = sm.predict(x[m.SPREAD_X])[0], tm.predict(x[m.TOTAL_X])[0]
        gb = bets[bets.game_id == r.game_id] if not bets.empty else bets
        games.append(dict(
            game_id=r.game_id, espn=str(int(r.espn)) if pd.notna(r.espn) else None, gameday=r.gameday,
            gametime=r.gametime, home=r.home_team, away=r.away_team, spread_line=r.spread_line,
            total_line=r.total_line, home_ml=r.home_moneyline, away_ml=r.away_moneyline,
            home_spread_odds=r.home_spread_odds, away_spread_odds=r.away_spread_odds,
            over_odds=r.over_odds, under_odds=r.under_odds, pred_margin=pm, pred_total=pt,
            p_home_cover=1 - m.norm_cdf((r.spread_line - pm) / s_sd),
            p_over=1 - m.norm_cdf((r.total_line - pt) / t_sd) if pd.notna(r.total_line) else None,
            p_home_win=1 - m.norm_cdf(-pm / s_sd),
            features={c: getattr(r, c) for c in feats},
            bets=[dict(market=b.market, bet=b.bet, side=b.side, p=b.p, dec=b.dec, ev=b.ev,
                       stake_pct=100 * m.kelly_stake(b.p, b.dec, 1.0),
                       pick=bool(b.ev > m.MIN_EV and b.market in m.PICK_MARKETS)) for b in gb.itertuples()]))
    return dict(generated=NOW, settings=dict(min_ev=m.MIN_EV, kelly=m.KELLY_FRACTION, max_stake=m.MAX_STAKE,
                                             pick_markets=sorted(m.PICK_MARKETS)), games=games)


def espn_snapshots():
    for key, path in LEAGUES.items():
        url = f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
                data = json.load(r)
        except Exception as e:  # one league down must not block the rest; the site shows "unavailable"
            print(f"espn {key}: {e}")
            continue
        write(f"espn/{key}.json", data)


if __name__ == "__main__":
    feats = m.build_features(pd.read_csv(m.CSV))
    write("backtest.json", backtest_bets(feats))
    write("nfl.json", nfl_games(feats))
    espn_snapshots()
    print("site data written")
