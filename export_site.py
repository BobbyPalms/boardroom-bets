"""Write the static site's data: site/data/<league>.json (model + picks), backtest.json (NFL),
backtest_<league>.json (other sports), models.json (per-sport summary), espn/<league>.json.

  python model.py refresh && python fetch_history.py && python export_site.py
Run by .github/workflows/site.yml on a schedule. The site falls back to a market-only view if a file is missing.
"""
import json
import math
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import model as m
import sports as sp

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


SPORT_FEATURES = ["elo_diff", "off_h", "def_h", "off_a", "def_a", "off_sum", "def_sum", "rest_h", "rest_a"]
EXTRA_FEATURES = {"b2b": ["b2b_h", "b2b_a"], "three_in_four": ["three_in_four_h", "three_in_four_a"],
                  "neutral": ["neutral"], "sp": ["home_sp_name", "sp_ra_h", "away_sp_name", "sp_ra_a"],
                  "park": ["park_runs"], "conf": ["conf_game"],
                  "geo": ["away_travel_km", "home_travel_km", "away_tz_shift", "home_tz_shift", "altitude"]}


def sport_export(lg):
    """Same files and shape as NFL for one other league; returns its summary for models.json."""
    f = sp.load(lg)
    bets, comp = sp.walk_forward(f, lg, min_ev=0.0)
    st = sp.summary(bets, comp)
    picks = sp.pick_markets(st)
    trial = not picks
    picks = picks or sp.trial_markets(st)
    cols = ["season", "gameday", "game_id", "market", "bet", "p", "dec", "ev", "profit"]
    write(f"backtest_{lg}.json", dict(generated=NOW, mae={k: st.get(k) for k in (
        "margin_model", "margin_market", "total_model", "total_market", "brier_model", "brier_market")},
        cols=cols, bets=bets[cols].values.tolist() if not bets.empty else []))
    played = f[f.result.notna()]
    soon = str((pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=1)).date())
    up = f[f.result.isna() & f.home_moneyline.notna() & (f.gameday >= soon)]  # skips postponed games
    c = sp.SPORTS[lg]
    feats = SPORT_FEATURES + [f for e in c["extra"] + c.get("show", []) for f in EXTRA_FEATURES[e]]
    games = []
    if not up.empty:
        mdl = sp.fit(played, lg)
        up = sp.predict(up, mdl)
        cand = sp.candidate_bets(up, mdl, min_ev=-1.0)
        for r in up.itertuples():
            pr = sp.side_probs(r, mdl)
            gb = cand[cand.game_id == r.game_id] if not cand.empty else cand
            games.append(dict(
                game_id=r.game_id, espn=r.game_id, gameday=r.gameday, gametime=r.start, home=r.home_team,
                away=r.away_team, book=r.book, spread_line=r.spread_line, total_line=r.total_line,
                home_ml=r.home_moneyline, away_ml=r.away_moneyline, draw_ml=r.draw_moneyline,
                home_spread_odds=r.home_spread_odds, away_spread_odds=r.away_spread_odds,
                over_odds=r.over_odds, under_odds=r.under_odds, pred_margin=r.pred_margin, pred_total=r.pred_total,
                p_home_cover=pr.get(("spread", "home"), (None,))[0], p_over=pr.get(("total", "over"), (None,))[0],
                p_home_win=pr.get(("moneyline", "home"), (None,))[0], p_draw=pr.get(("moneyline", "draw"), (None,))[0],
                features={c: getattr(r, c) for c in feats},
                bets=[dict(market=b.market, bet=b.bet, side=b.side, p=b.p, dec=b.dec, ev=b.ev,
                           stake_pct=100 * m.kelly_stake(b.p, b.dec, 1.0),
                           pick=bool(m.MIN_EV < b.ev <= sp.MAX_EV and b.market in picks)) for b in gb.itertuples()]))
    settings = dict(min_ev=m.MIN_EV, max_ev=sp.MAX_EV, kelly=m.KELLY_FRACTION, max_stake=m.MAX_STAKE, pick_markets=picks,
                    trial=trial)
    write(f"{lg}.json", dict(generated=NOW, settings=settings, why=sp.SPORTS[lg]["why"], games=games))
    return dict(why=sp.SPORTS[lg]["why"], dist=sp.SPORTS[lg]["dist"], pick_markets=picks, trial=trial,
                markets=st.get("markets", {}),
                seasons=[int(played.season.min()), int(played.season.max())], games=len(played),
                **{k: st.get(k) for k in ("brier_model", "brier_market", "margin_model", "margin_market",
                                          "total_model", "total_market")})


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
    summary = {"nfl": dict(why="Totals: weather (wind, cold, dome) and scoring form; spreads and moneylines lost in the backtest.",
                           dist="normal", pick_markets=sorted(m.PICK_MARKETS))}
    for lg in sp.SPORTS:
        if Path(f"history/{lg}.csv").exists():
            try:
                summary[lg] = sport_export(lg)
            except Exception as e:  # one league's bad data must not block the deploy; the site shows market view
                print(f"{lg}: {e!r}")
    write("models.json", dict(generated=NOW, leagues=summary))
    espn_snapshots()
    print("site data written")
