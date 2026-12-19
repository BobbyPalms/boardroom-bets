"""Every non-NFL league: the NFL recipe (Elo + scoring form + the market line -> ridge, walk-forward
backtest, quarter-Kelly picks) with each sport's own key factors and scoring distribution.

  python sports.py backtest [league ...]   # walk-forward backtest per league
  python sports.py picks [league ...]      # +EV bets on upcoming games

Data: history/<league>.csv from fetch_history.py (ESPN scores + closing lines, home perspective).
Odds math, staking and the EV bar are shared with model.py so every sport is judged the same way.
"""
import sys
from collections import defaultdict
from functools import cache
from math import lgamma

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from fetch_history import PLACES, place_key
from model import (KELLY_FRACTION, MAX_STAKE, MIN_EV, american_to_decimal, devig, haversine_km, kelly_stake,
                   norm_cdf, utc_offset)

MAX_EV = 0.15      # NFL backtest: bets rated 20%+ EV lost heavily (model overconfidence), so cap official picks
MIN_PICK_BETS = 200

# What matters most per sport, as the model sees it:
#  normal  = points are many and roughly bell-shaped; poisson = low scoring, so goals/runs are counted.
#  k / hfa / carry = Elo step, home edge (Elo points), share of rating kept over the off-season
#  alpha = weight of the latest game in scoring form (fewer games per season -> faster)
#  anchor = which market line the model leans on: a real points spread, or the moneyline when the
#           spread is a fixed puck/run line or a soccer handicap
#  extra = the sport's own factors on top of Elo + scoring form + rest
#  show  = factors shown on the matchup page only: tested in the backtest, they did not make the model more
#          accurate (travel/time zone/altitude: no league; conference game: only NCAAB kept it)
SPORTS = {
    "nba":   dict(dist="normal", k=20, hfa=100, carry=0.75, alpha=0.08, anchor="spread", extra=["b2b", "three_in_four"], show=["geo"],
                  why="Schedule fatigue: back-to-backs and 3 games in 4 nights, plus rest days."),
    "wnba":  dict(dist="normal", k=20, hfa=90, carry=0.7, alpha=0.12, anchor="spread", extra=["b2b"], show=["geo"],
                  why="Short season with tight travel: back-to-backs and rest days."),
    "ncaab": dict(dist="normal", k=25, hfa=110, carry=0.5, alpha=0.12, anchor="spread", extra=["neutral", "conf"], show=["geo"],
                  why="Home court is huge and neutral sites remove it; rosters turn over, so ratings reset hard each season."),
    "ncaaf": dict(dist="normal", k=25, hfa=60, carry=0.5, alpha=0.2, anchor="spread", extra=["neutral"], show=["conf", "geo"],
                  why="Talent gaps, home field, bye weeks (rest) and neutral-site bowls; ratings reset hard each season."),
    "nhl":   dict(dist="poisson", k=10, hfa=40, carry=0.7, alpha=0.06, anchor="ml", extra=["b2b", "sp"], show=["geo"],
                  why="The starting goalie (goals allowed in his starts) and back-to-backs; low scoring, so goals are counted (Poisson)."),
    "mlb":   dict(dist="normal", k=4, hfa=24, carry=0.67, alpha=0.03, anchor="ml", extra=["sp", "park"], show=["geo"],
                  why="The starting pitcher and the ballpark drive runs; the team rating moves slowly over 162 games."),
    "epl":   dict(dist="poisson", k=20, hfa=60, carry=0.8, alpha=0.1, anchor="ml", extra=[],
                  why="Goals are counted (Poisson), so draws and 3-way prices are priced directly."),
    "mls":   dict(dist="poisson", k=20, hfa=80, carry=0.7, alpha=0.1, anchor="ml", extra=[], show=["geo"],
                  why="Goals are counted (Poisson); home edge is larger than in Europe (travel, altitude, turf)."),
    "ucl":   dict(dist="poisson", k=20, hfa=60, carry=0.85, alpha=0.15, anchor="ml", extra=["neutral"], show=["geo"],
                  why="Goals are counted (Poisson); clubs from different leagues meet, so the Elo rating carries over seasons."),
}
SOCCER = {"epl", "mls", "ucl"}
HIGH_STATES = {"CO", "Colorado", "UT", "Utah", "WY", "Wyoming", "NM", "New Mexico"}  # nearly all venues there sit above 1,000 m
HIGH_CITIES = {"El Paso", "Reno", "Flagstaff", "Bozeman", "Mexico City", "Ciudad de México", "Toluca", "Bogotá", "Quito"}


def logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def dec_or_nan(a):
    return american_to_decimal(a) if pd.notna(a) and abs(a) >= 100 else np.nan


# ---------- features (one chronological pass, pre-game values only) ----------
@cache
def offset(tz, day):
    return utc_offset(tz, day)


def build_features(df, league):
    c = SPORTS[league]
    df = df.sort_values(["start", "game_id"]).reset_index(drop=True)
    df["result"] = df.home_score - df.away_score
    df["total"] = df.home_score + df.away_score
    first = df[df.season == df.season.min()]
    mean = float(np.nanmean(pd.concat([first.home_score, first.away_score]))) if first.home_score.notna().any() else 1.0
    elo = defaultdict(lambda: 1500.0)
    off, dfn = defaultdict(lambda: mean), defaultdict(lambda: mean)
    sp = defaultdict(lambda: mean)                 # MLB pitcher / NHL goalie: allowed in his starts
    park = defaultdict(lambda: 2 * mean)           # MLB: total runs at a venue
    last, recent, season_of = {}, defaultdict(list), {}
    # Travel: home base = the team's usual home venue that season; trips are measured venue to venue
    home = df[(df.neutral == 0) & df.lat.notna()]
    base = home.groupby(["home_id", "season"]).place.agg(lambda x: x.mode().iloc[0]).to_dict()
    loc = df.dropna(subset=["lat"]).drop_duplicates("place").set_index("place")[["lat", "lon", "tz"]].T.to_dict("list")
    prev = {}
    rows = []
    for g in df.itertuples():
        h, a, day = g.home_id, g.away_id, pd.Timestamp(g.gameday)
        for t in (h, a):
            if season_of.get(t) != g.season:
                elo[t] = elo[t] * c["carry"] + 1500 * (1 - c["carry"])
                off[t], dfn[t] = off[t] * 0.5 + mean * 0.5, dfn[t] * 0.5 + mean * 0.5
                season_of[t] = g.season
                last.pop(t, None)
                recent[t] = []
                prev[t] = loc.get(base.get((t, g.season)))
        here = loc.get(g.place) if isinstance(g.place, str) else None
        geo = {}
        for t, s in ((h, "home"), (a, "away")):
            b, p = loc.get(base.get((t, g.season))), prev.get(t)
            geo[f"{s}_travel_km"] = haversine_km(p[0], p[1], here[0], here[1]) if here and p else np.nan
            geo[f"{s}_tz_shift"] = (offset(here[2], g.gameday) - offset(b[2], g.gameday) + 12) % 24 - 12 \
                if here and b else np.nan
            if here:
                prev[t] = here
        rest = {t: min((day - last[t]).days, 7) if t in last else 7 for t in (h, a)}
        n4 = {t: sum((day - d).days < 4 for d in recent[t]) for t in (h, a)}  # games in the previous 3 days
        hfa = 0 if g.neutral else c["hfa"]
        rows.append(dict(elo_diff=elo[h] - elo[a] + hfa, off_h=off[h], def_h=dfn[h], off_a=off[a], def_a=dfn[a],
                         rest_h=rest[h], rest_a=rest[a], b2b_h=int(rest[h] <= 1), b2b_a=int(rest[a] <= 1),
                         three_in_four_h=int(n4[h] >= 2), three_in_four_a=int(n4[a] >= 2),
                         sp_ra_h=sp[g.home_sp] if pd.notna(g.home_sp) else mean,
                         sp_ra_a=sp[g.away_sp] if pd.notna(g.away_sp) else mean,
                         park_runs=park[g.venue_id] if pd.notna(g.venue_id) else 2 * mean, **geo))
        for t in (h, a):
            last[t] = day
            recent[t] = [d for d in recent[t] if (day - d).days < 3] + [day]
        if pd.notna(g.result):  # update only after the game is played
            mov, diff = g.result, elo[h] - elo[a] + hfa
            exp_h = 1 / (1 + 10 ** (-diff / 400))
            win = 1.0 if mov > 0 else 0.5 if mov == 0 else 0.0
            k = c["k"] * np.log(abs(mov) + 1) * 2.2 / (diff * (1 if win == 1 else -1) * 0.001 + 2.2) if mov else c["k"]
            elo[h] += k * (win - exp_h)
            elo[a] -= k * (win - exp_h)
            al = c["alpha"]
            for t, pf, pa in ((h, g.home_score, g.away_score), (a, g.away_score, g.home_score)):
                off[t] = (1 - al) * off[t] + al * pf
                dfn[t] = (1 - al) * dfn[t] + al * pa
            if pd.notna(g.home_sp):
                sp[g.home_sp] = 0.85 * sp[g.home_sp] + 0.15 * g.away_score
            if pd.notna(g.away_sp):
                sp[g.away_sp] = 0.85 * sp[g.away_sp] + 0.15 * g.home_score
            if pd.notna(g.venue_id):
                park[g.venue_id] = 0.97 * park[g.venue_id] + 0.03 * g.total
    f = pd.concat([df, pd.DataFrame(rows)], axis=1)
    f["off_sum"], f["def_sum"] = f.off_h + f.off_a, f.def_h + f.def_a
    f["rest_diff"] = f.rest_h - f.rest_a
    f["b2b_diff"], f["b2b_sum"] = f.b2b_h - f.b2b_a, f.b2b_h + f.b2b_a
    f["three_in_four_diff"] = f.three_in_four_h - f.three_in_four_a
    f["sp_diff"], f["sp_sum"] = f.sp_ra_a - f.sp_ra_h, f.sp_ra_h + f.sp_ra_a
    # shortcut: altitude = venue in a mile-high state or city (geonames has no elevation); add cities as needed
    f["altitude"] = (f.venue_state.isin(HIGH_STATES) | f.place.str.split("|").str[0].isin(HIGH_CITIES)).astype(int)
    f["travel_diff"] = (f.away_travel_km.fillna(0) - f.home_travel_km.fillna(0)) / 1000
    f["tz_diff"] = f.away_tz_shift.abs().fillna(0) - f.home_tz_shift.abs().fillna(0)
    # Market anchor: no-vig home win chance as log-odds (3-way in soccer: home vs away, draw left out)
    hd, ad = f.home_moneyline.map(dec_or_nan), f.away_moneyline.map(dec_or_nan)
    if league in SOCCER:
        dd = f.draw_moneyline.map(dec_or_nan)
        tot = 1 / hd + 1 / ad + 1 / dd
        f["p_mkt_home"], f["p_mkt_draw"], f["p_mkt_away"] = 1 / hd / tot, 1 / dd / tot, 1 / ad / tot
        f["ml_logit"] = np.log(f.p_mkt_home / f.p_mkt_away)
    else:
        f["p_mkt_home"] = [devig(x, y) if pd.notna(x) and pd.notna(y) else np.nan for x, y in zip(hd, ad)]
        f["ml_logit"] = logit(f.p_mkt_home)
    return f


def columns(league):
    c, ex = SPORTS[league], SPORTS[league]["extra"]
    anchor = ["spread_line"] if c["anchor"] == "spread" else ["ml_logit"]
    sx = anchor + ["elo_diff", "off_h", "def_h", "off_a", "def_a", "rest_diff"]
    tx = ["total_line", "off_sum", "def_sum"]
    if "b2b" in ex:
        sx += ["b2b_diff"]; tx += ["b2b_sum"]
    if "three_in_four" in ex:
        sx += ["three_in_four_diff"]
    if "neutral" in ex:
        sx += ["neutral"]
    if "sp" in ex:
        sx += ["sp_diff"]; tx += ["sp_sum"]
    if "park" in ex:
        tx += ["park_runs"]
    if "geo" in ex:
        sx += ["travel_diff", "tz_diff", "altitude"]
    if "conf" in ex:
        sx += ["conf_game"]
    return sx, tx


# ---------- model ----------
def fit(train, league):
    sx, tx = columns(league)
    ts, tt = train.dropna(subset=sx + ["result"]), train.dropna(subset=tx + ["total"])
    sm, tm = Ridge(alpha=1.0).fit(ts[sx], ts.result), Ridge(alpha=1.0).fit(tt[tx], tt.total)
    m = dict(league=league, sm=sm, tm=tm, sx=sx, tx=tx, draw_k=1.0,
             s_sd=np.std(ts.result - sm.predict(ts[sx])), t_sd=np.std(tt.total - tm.predict(tt[tx])))
    if league in SOCCER:
        # Independent Poisson under-counts draws (soccer's key pricing problem); scale the tie diagonal so
        # predicted draws match the training draw rate (a one-number Dixon-Coles stand-in).
        tr = predict(train.dropna(subset=sx + tx + ["result"]), m)
        pd_ = [score_grid(r.pred_total, r.pred_margin)[1] for r in tr.itertuples()]
        m["draw_k"] = float((tr.result == 0).mean() / np.mean(pd_)) if len(pd_) else 1.0
    return m


def predict(g, m):
    """Adds pred_margin / pred_total. Rows missing a needed line get NaN."""
    g = g.copy()
    ok_s, ok_t = g[m["sx"]].notna().all(axis=1), g[m["tx"]].notna().all(axis=1)
    g["pred_margin"], g["pred_total"] = np.nan, np.nan
    if ok_s.any():
        g.loc[ok_s, "pred_margin"] = m["sm"].predict(g.loc[ok_s, m["sx"]])
    if ok_t.any():
        g.loc[ok_t, "pred_total"] = m["tm"].predict(g.loc[ok_t, m["tx"]])
    return g


GOALS = np.arange(21)
LOG_FACT = np.array([lgamma(k + 1) for k in GOALS])


def pois(lam):
    return np.exp(-lam + GOALS * np.log(lam) - LOG_FACT)


def score_grid(pt, pm, draw_k=1.0):
    """P(home goals, away goals) with home/away means (total +- margin) / 2; returns (grid, P(draw))."""
    grid = np.outer(pois(max((pt + pm) / 2, 0.05)), pois(max((pt - pm) / 2, 0.05)))
    if draw_k != 1.0:
        grid[np.diag_indices_from(grid)] *= draw_k
        grid /= grid.sum()
    return grid, float(np.trace(grid))


def side_probs(r, m):
    """{(market, side): (p_win, p_push)} for one game. Normal sports: bell curve on margin and total
    (as NFL). Poisson sports: home/away goals = (total +- margin) / 2, scored independently."""
    out, pm, pt = {}, r.pred_margin, r.pred_total
    if SPORTS[m["league"]]["dist"] == "normal":
        if pd.notna(pm):
            if pd.notna(r.spread_line):
                p = 1 - norm_cdf((r.spread_line - pm) / m["s_sd"])
                out[("spread", "home")], out[("spread", "away")] = (p, 0), (1 - p, 0)
            p = 1 - norm_cdf(-pm / m["s_sd"])
            out[("moneyline", "home")], out[("moneyline", "away")] = (p, 0), (1 - p, 0)
        if pd.notna(pt) and pd.notna(r.total_line):
            p = 1 - norm_cdf((r.total_line - pt) / m["t_sd"])
            out[("total", "over")], out[("total", "under")] = (p, 0), (1 - p, 0)
        return out
    if pd.isna(pm) or pd.isna(pt):
        # shortcut: without both predictions there is no score grid; skip the game
        return out
    grid = score_grid(pt, pm, m["draw_k"])[0]
    diff = GOALS[:, None] - GOALS[None, :]
    tot = GOALS[:, None] + GOALS[None, :]
    P = lambda mask: float(grid[mask].sum())
    if m["league"] in SOCCER:
        out[("moneyline", "home")], out[("moneyline", "draw")], out[("moneyline", "away")] = \
            (P(diff > 0), 0), (P(diff == 0), 0), (P(diff < 0), 0)
    else:  # hockey: overtime/shootout always produces a winner; split the regulation tie by strength
        ph, pa, pd_ = P(diff > 0), P(diff < 0), P(diff == 0)
        share = ph / (ph + pa) if ph + pa else 0.5
        out[("moneyline", "home")], out[("moneyline", "away")] = (ph + pd_ * share, 0), (pa + pd_ * (1 - share), 0)
    if pd.notna(r.spread_line):
        line = r.spread_line  # home must win by more than this
        if league_frac(line):
            out[("spread", "home")] = (P(diff > line), P(diff == line))
            out[("spread", "away")] = (P(diff < line), P(diff == line))
    if pd.notna(r.total_line) and league_frac(r.total_line):
        out[("total", "over")] = (P(tot > r.total_line), P(tot == r.total_line))
        out[("total", "under")] = (P(tot < r.total_line), P(tot == r.total_line))
    return out


def league_frac(line):
    """Whole and half lines only. shortcut: quarter (Asian split) lines are skipped, grade them as two bets if needed."""
    return abs(line * 2 - round(line * 2)) < 1e-9


def label(r, market, side):
    if market == "spread":
        return f"{r.home_team} {-r.spread_line:+g}" if side == "home" else f"{r.away_team} {r.spread_line:+g}"
    if market == "total":
        return f"{side} {r.total_line:g}"
    return "Draw" if side == "draw" else f"{r.home_team if side == 'home' else r.away_team} ML"


PRICE = {("spread", "home"): "home_spread_odds", ("spread", "away"): "away_spread_odds",
         ("total", "over"): "over_odds", ("total", "under"): "under_odds",
         ("moneyline", "home"): "home_moneyline", ("moneyline", "away"): "away_moneyline",
         ("moneyline", "draw"): "draw_moneyline"}


def candidate_bets(games, m, min_ev=MIN_EV):
    """Every priced side with model EV above min_ev. Unlike NFL there is no -110 fallback: puck and run
    lines are often far from -110, so a side without a real price is skipped."""
    g, out = predict(games, m), []
    for r in g.itertuples():
        for (market, side), (p, push) in side_probs(r, m).items():
            dec = dec_or_nan(getattr(r, PRICE[(market, side)]))
            if np.isnan(dec):
                continue
            ev = p * dec - 1 + push  # a push returns the stake
            if ev > min_ev:
                out.append(dict(game_id=r.game_id, gameday=r.gameday, season=r.season, market=market,
                                bet=label(r, market, side), side=side, p=p, p_push=push, dec=dec, ev=ev,
                                result=r.result, total=r.total, spread_line=r.spread_line, total_line=r.total_line))
    return pd.DataFrame(out)


def grade(b):
    """Profit per 1 unit staked: win = dec-1, loss = -1, push = 0. Soccer moneylines are 3-way (a draw loses)."""
    if b.market == "spread":
        x = b.result - b.spread_line if b.side == "home" else b.spread_line - b.result
    elif b.market == "total":
        x = b.total - b.total_line if b.side == "over" else b.total_line - b.total
    elif b.side == "draw":
        x = 1 if b.result == 0 else -1
    else:
        x = b.result if b.side == "home" else -b.result
        if x == 0 and b.get("three_way", False):
            x = -1
    return 0.0 if x == 0 else (b.dec - 1 if x > 0 else -1.0)


def drop_bad_prices(df, league):
    """A price pair whose bookmaker margin is below 0 or above 10% is not a real pre-game market (ESPN's
    NHL 'moneylines' from DraftKings 2020-24 imply -19% vig and made the backtest look +20%). Blank them."""
    pairs = [(["home_spread_odds", "away_spread_odds"], ["spread_line"]), (["over_odds", "under_odds"], ["total_line"]),
             (["home_moneyline", "away_moneyline"] + (["draw_moneyline"] if league in SOCCER else []), [])]
    for prices, lines in pairs:
        vig = sum(1 / df[c].map(dec_or_nan) for c in prices) - 1
        bad = vig.notna() & ((vig < 0) | (vig > 0.10 if len(prices) == 2 else vig > 0.15))
        df.loc[bad, prices + lines] = np.nan
    if SPORTS[league]["anchor"] == "ml" and league not in SOCCER:
        # Puck/run line: the -1.5 side is the moneyline favourite. ESPN's 2023 MLB rows often flip it
        # (market said 49% cover, 59% did), so a line that disagrees with the moneyline is blanked.
        fav_home = df.home_moneyline.map(dec_or_nan) < df.away_moneyline.map(dec_or_nan)
        flip = df.spread_line.notna() & df.home_moneyline.notna() & ((df.spread_line > 0) != fav_home)
        df.loc[flip, ["spread_line", "home_spread_odds", "away_spread_odds"]] = np.nan
    return df


def load(league):
    df = pd.read_csv(f"history/{league}.csv", dtype={"game_id": str, "home_id": str, "away_id": str,
                                                     "home_sp": str, "away_sp": str, "venue_id": str})
    for col in ("venue_city", "venue_state", "venue_country", "home_sp_name", "away_sp_name"):
        if col not in df:
            df[col] = None
    df["conf_game"] = df.get("conf_game", 0)
    # Game date on the US West Coast clock: ESPN's UTC date puts 7pm ET tip-offs on the next day,
    # which made every team look like it was on a back-to-back. Pacific midnight = 08:00 UTC.
    df["gameday"] = pd.to_datetime(df.start, utc=True).dt.tz_convert("America/Los_Angeles").dt.strftime("%Y-%m-%d")
    df["place"] = ["|".join(place_key(*k)) for k in zip(df.venue_city, df.venue_state, df.venue_country)]
    pl = pd.read_csv(PLACES, keep_default_na=False) if PLACES.exists() else pd.DataFrame(columns=["city", "state", "country", "lat", "lon", "tz"])
    pl["place"] = pl.city + "|" + pl.state + "|" + pl.country
    df = df.merge(pl[["place", "lat", "lon", "tz"]].replace("", np.nan), on="place", how="left")
    df[["lat", "lon"]] = df[["lat", "lon"]].astype(float)
    return build_features(drop_bad_prices(df, league), league)


def walk_forward(f, league, min_ev=MIN_EV):
    """Train on all earlier seasons, test on the next. Needs two seasons of history first."""
    played = f[f.result.notna()]
    seasons = sorted(played.dropna(subset=columns(league)[0]).season.unique())  # seasons with usable lines
    bets, comp = [], []
    for s in seasons[2:]:
        m = fit(played[played.season < s], league)
        test = predict(played[played.season == s], m)
        b = candidate_bets(test, m, min_ev)
        if not b.empty:
            bets.append(b)
        p_model = test.apply(lambda r: side_probs(r, m).get(("moneyline", "home"), (np.nan, 0))[0], axis=1)
        comp.append(pd.DataFrame(dict(home_win=(test.result > 0).astype(float), p_model=p_model, p_market=test.p_mkt_home,
                                      total_model=(test.total - test.pred_total).abs(),
                                      total_market=(test.total - test.total_line).abs(),
                                      margin_model=(test.result - test.pred_margin).abs(),
                                      # a fixed puck/run line or soccer handicap is not a margin forecast
                                      margin_market=(test.result - test.spread_line).abs()
                                      if SPORTS[league]["anchor"] == "spread" else np.nan)))
    bets = pd.concat(bets, ignore_index=True) if bets else pd.DataFrame()
    if not bets.empty:
        bets["three_way"] = league in SOCCER
        bets["profit"] = bets.apply(grade, axis=1)
    comp = pd.concat(comp) if comp else pd.DataFrame()
    return bets, comp


def summary(bets, comp):
    """Per-market stats for the official-pick rule; also drives the site's market list."""
    out = {}
    if not comp.empty:
        ok = comp.dropna(subset=["p_model", "p_market"])
        out["brier_model"] = float(((ok.p_model - ok.home_win) ** 2).mean()) if len(ok) else None
        out["brier_market"] = float(((ok.p_market - ok.home_win) ** 2).mean()) if len(ok) else None
        for k in ("total_model", "total_market", "margin_model", "margin_market"):
            out[k] = float(comp[k].mean()) if comp[k].notna().any() else None
    rng = np.random.default_rng(0)
    out["markets"] = {}
    if bets.empty:
        return out
    sel = bets[(bets.ev > MIN_EV) & (bets.ev <= MAX_EV)]
    for name, grp in sel.groupby("market"):
        boot = [rng.choice(grp.profit.values, len(grp)).mean() for _ in range(1000)]
        lo, hi = np.percentile(boot, [2.5, 97.5])
        out["markets"][name] = dict(bets=len(grp), roi=float(grp.profit.mean()), lo=float(lo), hi=float(hi),
                                    win=float((grp.profit > 0).mean()))
    return out


def pick_markets(stats):
    """A market earns official picks only if its out-of-sample ROI's 95% CI is above zero on enough bets
    (the same bar NFL totals cleared). Testing ~25 league-markets, about one passes by luck: live CLV decides."""
    return sorted(k for k, v in stats.get("markets", {}).items() if v["bets"] >= MIN_PICK_BETS and v["lo"] > 0)


def trial_markets(stats):
    """No proven market yet: trial picks in the sport's best-backtesting market (200+ bets), so live
    results can build up. Labelled 'trial' on the site: its backtest ROI did not clear the bar."""
    ok = {k: v for k, v in stats.get("markets", {}).items() if v["bets"] >= MIN_PICK_BETS}
    return [max(ok, key=lambda k: ok[k]["roi"])] if ok else []


def report(league):
    f = load(league)
    bets, comp = walk_forward(f, league)
    st = summary(bets, comp)
    played = f[f.result.notna()]
    print(f"=== {league.upper()} ({SPORTS[league]['dist']}): {SPORTS[league]['why']}")
    print(f"games {len(played)}, seasons {int(played.season.min())}-{int(played.season.max())}, "
          f"with lines {int(played.home_moneyline.notna().sum())}; features {columns(league)}")
    if st.get("brier_model") is not None:
        print(f"Home-win Brier model {st['brier_model']:.4f} vs market {st['brier_market']:.4f} (lower is better)")
    for k in ("margin", "total"):
        if st.get(f"{k}_model") is not None and st.get(f"{k}_market") is not None:
            print(f"{k.title()} MAE model {st[f'{k}_model']:.3f} vs market {st[f'{k}_market']:.3f}")
    for name, v in st["markets"].items():
        print(f"{name:10s} bets {v['bets']:5d}  win% {v['win']:.3f}  ROI {v['roi']:+.2%}  95% CI [{v['lo']:+.2%}, {v['hi']:+.2%}]")
    if not bets.empty:
        bets["ev_bucket"] = pd.cut(bets.ev, [MIN_EV, 0.06, 0.10, 0.15, 0.20, 10])
        print("ROI by EV bucket:\n" + bets.groupby("ev_bucket", observed=True).profit.agg(["count", "mean"]).round(4).to_string())
    print(f"Official pick markets: {pick_markets(st) or 'none (market-view + model probabilities only)'}\n\n")


def picks(league):
    f = load(league)
    played, up = f[f.result.notna()], f[f.result.isna() & f.home_moneyline.notna()]
    if up.empty:
        print(f"{league}: no upcoming games with lines")
        return
    m = fit(played, league)
    st = summary(*walk_forward(f, league))
    b = candidate_bets(up, m)
    b = b[b.market.isin(pick_markets(st)) & (b.ev <= MAX_EV)] if not b.empty else b
    if b.empty:
        print(f"{league}: no official picks. Passing is a valid result.")
        return
    b["stake_%"] = [round(100 * kelly_stake(r.p, r.dec, 1.0), 2) for r in b.itertuples()]
    print(b[["gameday", "bet", "market", "p", "dec", "ev", "stake_%"]].sort_values("ev", ascending=False).round(3).to_string(index=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "backtest"
    for lg in sys.argv[2:] or SPORTS:
        report(lg) if cmd == "backtest" else picks(lg)
