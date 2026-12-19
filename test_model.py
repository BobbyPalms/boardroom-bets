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
