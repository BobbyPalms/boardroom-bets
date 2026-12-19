"""Self-checks: odds math, grading, and no look-ahead leakage in features. Run: python test_model.py"""
import pandas as pd

import model as m
from clv import clv

assert abs(m.american_to_decimal(-110) - 1.9091) < 1e-3
assert m.american_to_decimal(150) == 2.5
assert abs(m.devig(1.9091, 1.9091) - 0.5) < 1e-9
assert m.kelly_stake(0.5, 1.9091, 100) == 0                       # no edge, no bet
assert m.kelly_stake(0.9, 2.0, 100) == 2.0                        # capped at 2%
assert abs(m.parlay_ev([(0.5, 2.0), (0.5, 2.0)])) < 1e-9          # fair legs -> fair parlay
assert clv(+120, -110, -110) > 0                                   # got +120 on a coin-flip close
assert clv(-130, -110, -110) < 0

assert m.grade(pd.Series(dict(market="spread", side="home", result=7, spread_line=7, dec=1.9))) == 0
assert abs(m.grade(pd.Series(dict(market="spread", side="away", result=3, spread_line=7, dec=1.9))) - 0.9) < 1e-9
assert abs(m.grade(pd.Series(dict(market="total", side="under", total=40, total_line=44.5, dec=1.9))) - 0.9) < 1e-9
assert m.grade(pd.Series(dict(market="moneyline", side="home", result=-3, dec=1.5))) == -1

# Leakage: changing results from a cutoff on must not change features of games before it,
# nor the pre-game features of the first game after it.
games = pd.read_csv(m.CSV)
cut = "2020-01-01"
a = m.build_features(games)
g2 = games.copy()
future = g2.gameday >= cut
g2.loc[future, ["home_score", "away_score"]] = g2.loc[future, ["away_score", "home_score"]].values
g2.loc[future, "result"] = -g2.loc[future, "result"]
b = m.build_features(g2)
cols = ["elo_diff", "off_h", "def_h", "off_a", "def_a"]
assert (a.loc[a.gameday < cut, cols].values == b.loc[b.gameday < cut, cols].values).all(), "future leaked"
first = a[a.gameday >= cut].index[0]
assert (a.loc[first, cols] == b.loc[first, cols]).all(), "a game's own result leaked into its features"
# Geo: Denver is at altitude, London trips are long, unknown stadium_id falls back to 0 (no NaN).
assert a.loc[a.stadium_id == "DEN00", "altitude"].eq(1).all()
assert (a.loc[a.stadium_id == "LON00", "away_travel_km"] > 5000).all()
odd = m.build_features(games.assign(stadium_id="XXX00").head(50))
assert odd[m.GEO_X].notna().all().all() and odd[m.GEO_X].abs().sum().sum() == 0
print("all checks passed")

# ---------- other sports (sports.py), on synthetic games so the check needs no download ----------
import numpy as np
import sports as sp

rng = np.random.default_rng(1)
rows = []
for i in range(400):
    h, a = rng.choice(["A", "B", "C", "D"], 2, replace=False)
    hs, as_ = rng.poisson(1.5), rng.poisson(1.2)
    rows.append(dict(game_id=str(i), season=2020 + i // 100, start=f"{2020 + i // 100}-01-01T00:00Z{i:04d}",
                     gameday=str(pd.Timestamp(f"{2020 + i // 100}-01-01") + pd.Timedelta(days=(i % 100) // 2))[:10],
                     home_id=h, away_id=a, home_team=h, away_team=a, home_score=hs, away_score=as_, neutral=0,
                     venue_id=h, home_sp=f"p{h}", away_sp=f"p{a}", home_moneyline=-120, away_moneyline=250,
                     draw_moneyline=240, spread_line=0.5, home_spread_odds=-110, away_spread_odds=-110,
                     total_line=2.5, over_odds=-110, under_odds=-110))
syn = pd.DataFrame(rows)
where = {"A": (40.71, -74.01, "America/New_York", "NY"), "B": (34.05, -118.24, "America/Los_Angeles", "CA"),
         "C": (39.74, -104.98, "America/Denver", "CO"), "D": (41.88, -87.63, "America/Chicago", "IL")}
syn["lat"], syn["lon"], syn["tz"], syn["venue_state"] = zip(*syn.home_id.map(where))
syn["place"] = syn.home_id
cols = ["elo_diff", "off_h", "def_h", "off_a", "def_a", "rest_h", "sp_ra_h", "park_runs"]
for lg in ("epl", "nhl", "mlb", "nba"):
    a = sp.build_features(syn, lg)
    g2 = syn.copy()
    fut = g2.season >= 2022
    g2.loc[fut, ["home_score", "away_score"]] = g2.loc[fut, ["away_score", "home_score"]].values
    b = sp.build_features(g2, lg)
    before = a.season < 2022
    assert np.allclose(a.loc[before, cols].values, b.loc[before, cols].values), f"{lg}: future leaked"
    first = a[~before].index[0]
    assert np.allclose(a.loc[first, cols].values.astype(float), b.loc[first, cols].values.astype(float)), f"{lg}: own result leaked"
    m = sp.fit(a[a.season < 2023], lg)
    r = next(sp.predict(a[a.season == 2023], m).itertuples())
    pr = sp.side_probs(r, m)
    ml = [v[0] for k, v in pr.items() if k[0] == "moneyline"]
    assert abs(sum(ml) - 1) < 1e-6, f"{lg}: moneyline probabilities must sum to 1"
    if ("total", "over") in pr:
        assert abs(pr[("total", "over")][0] + pr[("total", "under")][0] + pr[("total", "over")][1] - 1) < 1e-6
g = sp.build_features(syn, "nba")
trip = g[(g.home_id == "A") & (g.away_id == "B")]            # LA team's games in New York
assert (trip.away_tz_shift == 3).all() and (trip.home_tz_shift == 0).all()
assert trip.away_travel_km.between(3900, 3970).any()          # straight from LA: ~3,940 km
assert (g.altitude == (g.home_id == "C")).all()              # Denver is the only mile-high venue
assert sp.grade(pd.Series(dict(market="moneyline", side="home", result=0, dec=2.0, three_way=True))) == -1  # soccer draw
assert abs(sp.grade(pd.Series(dict(market="moneyline", side="draw", result=0, dec=3.4))) - 2.4) < 1e-9
assert sp.grade(pd.Series(dict(market="moneyline", side="home", result=0, dec=2.0))) == 0                   # 2-way tie push
assert abs(sp.grade(pd.Series(dict(market="spread", side="away", result=1, spread_line=1.5, dec=2.2))) - 1.2) < 1e-9  # puck line
bad = sp.drop_bad_prices(pd.DataFrame(dict(home_moneyline=[120.0, -150.0], away_moneyline=[130.0, 130.0],
    home_spread_odds=[-110.0] * 2, away_spread_odds=[-110.0] * 2, spread_line=[1.5] * 2,
    over_odds=[-110.0] * 2, under_odds=[-110.0] * 2, total_line=[6.5] * 2)), "nhl")
assert bad.home_moneyline.isna().tolist() == [True, False]   # +120/+130 implies negative vig: not a real market
mk = {"markets": {"moneyline": dict(bets=900, roi=-0.05), "spread": dict(bets=300, roi=0.01), "total": dict(bets=50, roi=0.2)}}
assert sp.trial_markets(mk) == ["spread"]                    # best ROI among markets with 200+ bets
print("sports checks passed")
