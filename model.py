"""NFL betting model: Elo + scoring form + the market line, walk-forward backtest, weekly picks.

Usage:
  python model.py backtest          # walk-forward 2010..latest, prints ROI / CI / market comparison
  python model.py picks             # +EV bets for upcoming games in games.csv (refresh it first)
  python model.py refresh           # re-download games.csv from nflverse

Data: nflverse games.csv (scores + closing spread/total/moneyline + prices). Lines are home-perspective:
spread_line = expected home margin, result = home_score - away_score.
"""
import sys
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from math import erf, sqrt
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

DATA_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
CSV = "games.csv"
STADIUMS = "stadiums.csv"  # stadium_id -> lat, lon, IANA tz, elevation_m
MIN_EV = 0.03          # fixed a priori, never tuned on test seasons
KELLY_FRACTION = 0.25
MAX_STAKE = 0.02       # never more than 2% of bankroll on one bet
FIRST_TEST_SEASON = 2010
# Backtest 2010-2026: totals +4.4% ROI (CI just above 0); spreads -1.7%, moneylines -3.1%.
# So live picks default to totals only. Widen only after live CLV says another market beats the close.
PICK_MARKETS = {"total"}

SPREAD_X = ["spread_line", "elo_diff", "off_h", "def_h", "off_a", "def_a", "rest_diff", "div_game"]
TOTAL_X = ["total_line", "off_sum", "def_sum", "dome", "wind", "cold"]
# Travel / body-clock / altitude. Computed for display; not in SPREAD_X/TOTAL_X because they did not
# lower walk-forward MAE in both 2010-17 and 2018-26 (the market already prices them).
GEO_X = ["away_travel_km", "home_travel_km", "away_tz_shift", "home_tz_shift", "away_body_clock",
         "home_body_clock", "altitude"]


# ---------- odds math ----------
def american_to_decimal(a):
    return 1 + (a / 100 if a > 0 else 100 / -a)


def devig(dec_a, dec_b):
    """Fair probability of side A from a two-way market (proportional vig removal)."""
    pa, pb = 1 / dec_a, 1 / dec_b
    return pa / (pa + pb)


def kelly_stake(p, dec, bankroll):
    f = (p * dec - 1) / (dec - 1)
    return bankroll * min(max(f, 0) * KELLY_FRACTION, MAX_STAKE)


def parlay_ev(legs):
    """legs = [(p_win, decimal_odds)]. Assumes independent legs (wrong for same-game parlays:
    books price SGP correlation with extra hold, so treat this as an upper bound)."""
    p, d = np.prod([l[0] for l in legs]), np.prod([l[1] for l in legs])
    return p * d - 1


def norm_cdf(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


# ---------- features (one chronological pass, pre-game values only) ----------
@lru_cache(maxsize=None)
def utc_offset(tz, day):
    """Hours from UTC for an IANA zone on a date (DST-aware; Arizona stays put)."""
    return datetime.fromisoformat(day + " 12:00").replace(tzinfo=ZoneInfo(tz)).utcoffset().total_seconds() / 3600


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * np.arcsin(np.sqrt(a))


def geo_features(f):
    """Per side: km from the team's previous venue this season (home base at season start), signed tz
    shift vs home base (+ = flew east), body clock (kickoff before 11:00 home-base time). Uses only the
    published schedule (venues, dates, kickoff), so nothing here leaks results. Unknown stadium -> 0."""
    st = pd.read_csv(STADIUMS).set_index("stadium_id")
    cols = ["game_id", "season", "gameday", "gametime", "stadium_id"]
    long = pd.concat([f[cols].assign(team=f.home_team, at_home=f.location == "Home"),
                      f[cols].assign(team=f.away_team, at_home=False)], keys=["home", "away"])
    # home base = venue of most of a team's home games that season (handles moves and relocations)
    base = long[long.at_home].groupby(["team", "season"]).stadium_id.agg(lambda v: v.mode()[0])
    long["base"] = base.reindex(pd.MultiIndex.from_arrays([long.team, long.season])).values
    long = long.sort_values(["gameday", "game_id"])
    long["prev"] = long.groupby(["team", "season"]).stadium_id.shift().fillna(long.base)
    ll = lambda c, k: long[c].map(st[k])
    long["travel_km"] = haversine_km(ll("prev", "lat"), ll("prev", "lon"), ll("stadium_id", "lat"),
                                     ll("stadium_id", "lon")).fillna(0)
    off = lambda c: [utc_offset(t, d) if isinstance(t, str) else np.nan for t, d in zip(ll(c, "tz"), long.gameday)]
    venue_off, base_off = np.array(off("stadium_id")), np.array(off("base"))
    et_off = np.array([utc_offset("America/New_York", d) for d in long.gameday])
    long["tz_shift"] = np.nan_to_num((venue_off - base_off + 12) % 24 - 12)  # Melbourne from LA = -7, not +17
    kick_et = pd.to_numeric(long.gametime.str[:2], errors="coerce") + pd.to_numeric(long.gametime.str[3:5], errors="coerce") / 60
    long["body_clock"] = (kick_et + base_off - et_off < 11).astype(int)  # gametime is US/Eastern
    for side in ("home", "away"):
        g = long.xs(side).reindex(f.index)
        f[f"{side}_travel_km"], f[f"{side}_tz_shift"] = g.travel_km, g.tz_shift
        f[f"{side}_body_clock"] = g.body_clock
    f["altitude"] = (f.stadium_id.map(st.elevation_m).fillna(0) > 1000).astype(int)
    return f


def build_features(df):
    df = df.sort_values(["gameday", "game_id"]).reset_index(drop=True)
    elo = defaultdict(lambda: 1500.0)
    off = defaultdict(lambda: 22.0)    # EWMA points scored
    dfn = defaultdict(lambda: 22.0)    # EWMA points allowed
    season_of = {}
    rows = []
    for g in df.itertuples():
        h, a = g.home_team, g.away_team
        for t in (h, a):               # regress to the mean at each new season
            if season_of.get(t) != g.season:
                elo[t] = elo[t] * 2 / 3 + 500
                off[t], dfn[t] = off[t] * 0.5 + 11, dfn[t] * 0.5 + 11
                season_of[t] = g.season
        hfa = 0 if g.location == "Neutral" else 48
        rows.append(dict(elo_diff=elo[h] - elo[a] + hfa, off_h=off[h], def_h=dfn[h], off_a=off[a], def_a=dfn[a]))
        if pd.notna(g.result):         # update only after the game is played
            mov = g.result
            diff = elo[h] - elo[a] + hfa
            exp_h = 1 / (1 + 10 ** (-diff / 400))
            win = 1.0 if mov > 0 else 0.5 if mov == 0 else 0.0
            # 538-style margin-of-victory multiplier, damped when the favourite wins
            k = 20 * np.log(abs(mov) + 1) * 2.2 / (diff * (1 if win == 1 else -1) * 0.001 + 2.2)
            elo[h] += k * (win - exp_h)
            elo[a] -= k * (win - exp_h)
            for t, pf, pa in ((h, g.home_score, g.away_score), (a, g.away_score, g.home_score)):
                off[t] = 0.85 * off[t] + 0.15 * pf
                dfn[t] = 0.85 * dfn[t] + 0.15 * pa
    f = pd.concat([df, pd.DataFrame(rows)], axis=1)
    f["off_sum"] = f.off_h + f.off_a
    f["def_sum"] = f.def_h + f.def_a
    f["rest_diff"] = (f.home_rest - f.away_rest).clip(-7, 7).fillna(0)
    f["div_game"] = f.div_game.fillna(0)
    f["dome"] = f.roof.isin(["dome", "closed"]).astype(int)
    f["wind"] = f.wind.where(f.dome == 0, 0).fillna(f.wind.median())
    f["cold"] = (f.temp.where(f.dome == 0, 70).fillna(60) < 35).astype(int)
    return geo_features(f)


# ---------- model ----------
def fit(train):
    sm = Ridge(alpha=1.0).fit(train[SPREAD_X], train.result)
    tm = Ridge(alpha=1.0).fit(train[TOTAL_X], train.total)
    s_sd = np.std(train.result - sm.predict(train[SPREAD_X]))
    t_sd = np.std(train.total - tm.predict(train[TOTAL_X]))
    return sm, tm, s_sd, t_sd


def candidate_bets(games, sm, tm, s_sd, t_sd, min_ev=None):
    """Every side with model EV above MIN_EV. Fallback: a missing price defaults to -110
    on spreads/totals; moneylines without prices are skipped."""
    g = games.copy()
    g["pred_margin"] = sm.predict(g[SPREAD_X])
    g["pred_total"] = tm.predict(g[TOTAL_X])
    out = []
    for r in g.itertuples():
        hs = american_to_decimal(r.home_spread_odds) if pd.notna(r.home_spread_odds) else 1.909
        as_ = american_to_decimal(r.away_spread_odds) if pd.notna(r.away_spread_odds) else 1.909
        ov = american_to_decimal(r.over_odds) if pd.notna(r.over_odds) else 1.909
        un = american_to_decimal(r.under_odds) if pd.notna(r.under_odds) else 1.909
        p_hc = 1 - norm_cdf((r.spread_line - r.pred_margin) / s_sd)
        p_ov = 1 - norm_cdf((r.total_line - r.pred_total) / t_sd)
        sides = [("spread", f"{r.home_team} {-r.spread_line:+g}", "home", p_hc, hs),
                 ("spread", f"{r.away_team} {r.spread_line:+g}", "away", 1 - p_hc, as_),
                 ("total", f"over {r.total_line:g}", "over", p_ov, ov),
                 ("total", f"under {r.total_line:g}", "under", 1 - p_ov, un)]
        if pd.notna(r.home_moneyline) and pd.notna(r.away_moneyline):
            p_hw = 1 - norm_cdf(-r.pred_margin / s_sd)
            hm, am = american_to_decimal(r.home_moneyline), american_to_decimal(r.away_moneyline)
            sides += [("moneyline", f"{r.home_team} ML", "home", p_hw, hm),
                      ("moneyline", f"{r.away_team} ML", "away", 1 - p_hw, am)]
        for market, label, side, p, dec in sides:
            ev = p * dec - 1
            if ev > (MIN_EV if min_ev is None else min_ev):
                out.append(dict(game_id=r.game_id, gameday=r.gameday, season=r.season, market=market,
                                bet=label, side=side, p=p, dec=dec, ev=ev,
                                result=r.result, total=r.total, spread_line=r.spread_line,
                                total_line=r.total_line))
    return pd.DataFrame(out)


def grade(b):
    """Profit per 1 unit staked: win = dec-1, loss = -1, push = 0."""
    if b.market == "spread":
        m = b.result - b.spread_line if b.side == "home" else b.spread_line - b.result
    elif b.market == "total":
        m = b.total - b.total_line if b.side == "over" else b.total_line - b.total
    else:
        m = b.result if b.side == "home" else -b.result
    return 0.0 if m == 0 else (b.dec - 1 if m > 0 else -1.0)


def backtest(f):
    played = f[f.result.notna()]
    bets, comp = [], []
    for s in range(FIRST_TEST_SEASON, int(played.season.max()) + 1):
        train, test = played[played.season < s], played[played.season == s]
        sm, tm, s_sd, t_sd = fit(train)
        bets.append(candidate_bets(test, sm, tm, s_sd, t_sd))
        comp.append(pd.DataFrame(dict(model=np.abs(test.result - sm.predict(test[SPREAD_X])),
                                      market=np.abs(test.result - test.spread_line),
                                      model_t=np.abs(test.total - tm.predict(test[TOTAL_X])),
                                      market_t=np.abs(test.total - test.total_line))))
    bets = pd.concat(bets, ignore_index=True)
    bets["profit"] = bets.apply(grade, axis=1)
    comp = pd.concat(comp)

    print(f"Walk-forward test seasons {FIRST_TEST_SEASON}-{int(played.season.max())}, "
          f"{len(comp)} games, min EV {MIN_EV:.0%}")
    print(f"Margin MAE  model {comp.model.mean():.3f}  vs closing spread {comp.market.mean():.3f}")
    print(f"Total  MAE  model {comp.model_t.mean():.3f}  vs closing total  {comp.market_t.mean():.3f}\n")
    rng = np.random.default_rng(0)
    for name, grp in [("ALL", bets)] + list(bets.groupby("market")):
        boot = [rng.choice(grp.profit.values, len(grp)).mean() for _ in range(2000)]
        lo, hi = np.percentile(boot, [2.5, 97.5])
        print(f"{name:10s} bets {len(grp):5d}  win% {(grp.profit > 0).mean():.3f}  "
              f"ROI {grp.profit.mean():+.2%}  95% CI [{lo:+.2%}, {hi:+.2%}]")
    print("\nROI by model-EV bucket (a real edge grows with EV; noise doesn't):")
    bets["ev_bucket"] = pd.cut(bets.ev, [MIN_EV, 0.06, 0.10, 0.20, 10])
    print(bets.groupby("ev_bucket", observed=True).profit.agg(["count", "mean"]).round(4).to_string())

    bank = 1.0
    for b in bets.sort_values("gameday").itertuples():
        bank += kelly_stake(b.p, b.dec, bank) * b.profit
    print(f"\nQuarter-Kelly bankroll (2% cap), start 1.00 -> {bank:.3f}")
    print(f"Season ROI:\n{bets.groupby('season').profit.mean().map('{:+.1%}'.format).to_string()}")
    return bets


def picks(f):
    played, upcoming = f[f.result.notna()], f[f.result.isna() & f.spread_line.notna()]
    if upcoming.empty:
        print("No upcoming games with lines. Run: python model.py refresh")
        return
    sm, tm, s_sd, t_sd = fit(played)
    b = candidate_bets(upcoming, sm, tm, s_sd, t_sd)
    b = b[b.market.isin(PICK_MARKETS)] if not b.empty else b
    if b.empty:
        print("No bets clear the EV bar this week. Passing is a valid result.")
        return
    b["stake_%"] = [round(100 * kelly_stake(r.p, r.dec, 1.0), 2) for r in b.itertuples()]
    print(b[["gameday", "game_id", "bet", "market", "p", "dec", "ev", "stake_%"]]
          .sort_values("ev", ascending=False).round(3).to_string(index=False))
    print("\nPrices are nflverse's snapshot. Re-check your book, take the best price, log the bet "
          "with clv.py, and record the closing price at kickoff.")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backtest"
    if cmd == "refresh":
        pd.read_csv(DATA_URL).to_csv(CSV, index=False)
        print("games.csv refreshed")
    else:
        feats = build_features(pd.read_csv(CSV))
        backtest(feats) if cmd == "backtest" else picks(feats)
