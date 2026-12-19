# Site spec (static, GitHub Pages, no build step)

Files: `site/index.html`, `site/app.js`, `site/style.css`, `site/odds.js`, `site/selfcheck.js`.
Vanilla JS ES modules, no frameworks, no CDN deps. Hash routes: `#/live` (default),
`#/game/<league>/<eventId>`, `#/lab`. Mobile-first, dark theme. Accessible: real buttons/labels, keyboard usable.

## Data files (written by `export_site.py` + GitHub Action)

### `data/nfl.json`
```json
{"generated": "ISO time",
 "settings": {"min_ev": 0.03, "kelly": 0.25, "max_stake": 0.02, "pick_markets": ["total"]},
 "games": [{
   "game_id": "2026_16_NE_KC", "espn": "401772900", "gameday": "2026-12-21", "gametime": "13:00",
   "home": "KC", "away": "NE", "spread_line": 3.5, "total_line": 37.5,
   "home_ml": -180, "away_ml": 150, "home_spread_odds": -110, "away_spread_odds": -110,
   "over_odds": -110, "under_odds": -110,
   "pred_margin": 2.1, "pred_total": 40.3,
   "p_home_cover": 0.46, "p_over": 0.58, "p_home_win": 0.57,
   "features": {"elo_diff": 40.1, "off_h": 23.4},
   "bets": [{"market": "total", "bet": "over 37.5", "side": "over", "p": 0.58, "dec": 1.909,
             "ev": 0.107, "stake_pct": 1.4, "pick": true}]
 }]}
```
`spread_line` = expected home margin (positive = home favoured). `bets` = every side (EV may be negative);
`pick: true` = EV >= min_ev AND market in pick_markets (the model's official pick). Any numeric field may be null.
Join NFL ESPN events to these games by `espn` == ESPN event id (string compare).

### `data/<league>.json` (every other league)
Same shape as `nfl.json` plus `why` (what the sport's model weighs), `settings.max_ev`, `draw_ml`, `p_draw`
(soccer), `book`. `espn` = ESPN event id. Bets may include `side: "draw"` (3-way soccer moneyline).

### `data/backtest_<league>.json`
Same shape as `backtest.json`; `mae` may also carry `brier_model` / `brier_market` (home-win Brier score).

### `data/models.json`
`{"generated", "leagues": {"<id>": {"why", "dist", "pick_markets", "markets": {"total": {"bets","roi","lo","hi","win"}}, ...}}}`

### `data/backtest.json`
```json
{"generated": "ISO", "mae": {"margin_model": 10.06, "margin_market": 10.02, "total_model": 10.46, "total_market": 10.48},
 "cols": ["season","gameday","game_id","market","bet","p","dec","ev","profit"],
 "bets": [[2010,"2010-09-09","2010_01_MIN_NO","total","over 45.5",0.55,1.909,0.05,0.909]]}
```
Every walk-forward out-of-sample side with EV > 0. `profit` per 1 unit staked (win dec-1, loss -1, push 0).

### `data/espn/<league>.json`
Raw ESPN scoreboard snapshot, same shape as
`https://site.api.espn.com/apis/site/v2/sports/<sport>/<league>/scoreboard`. May be missing (404).

## Leagues (config array in app.js)
nfl football/nfl, ncaaf football/college-football, nba basketball/nba, ncaab basketball/mens-college-basketball,
wnba basketball/wnba, nhl hockey/nhl, mlb baseball/mlb, epl soccer/eng.1, mls soccer/usa.1, ucl soccer/uefa.champions.

## Section 1: Live board (`#/live`)
- League chips. For the selected league: fetch the ESPN URL live; on failure use `data/espn/<league>.json`;
  show a "live" or "snapshot <time>" badge, or "no games / data unavailable". Auto-refresh every 60 s.
- Game cards: teams (logo, name, record), status/score, start time in the user's local time,
  odds from `competitions[0].odds[0]` (details, overUnder, moneylines when present). Defensive parsing: any field may be missing.
- NFL cards also show model projected score and a "MODEL PICK" badge if any bet has `pick`.
- Click card -> `#/game/<league>/<id>`.

## Matchup page (`#/game/<league>/<id>`)
- Header: teams, records, time/status, venue.
- Market table: spread / total / moneyline with book price and no-vig implied probability.
- NFL with model data: model prob per side, EV, stake %, pick badges, projected score, feature table
  with plain-English labels (Elo edge incl. home field, scoring form for/against, rest diff, wind, cold, dome,
  plus any other keys shown raw).
- Non-NFL: say "No model for this sport yet: market-implied view only". Still show no-vig probs.
- "Log this bet" button on every side -> add-bet form prefilled (sport, event, bet label, odds, model p/ev), then go to tracker.

## Section 2: Lab (`#/lab`)
### Backtest tuner
Controls: min EV slider (0-20%, default 3%), market checkboxes (spread/total/moneyline, all on), season range
(from/to selects), Kelly fraction (0.1-1, default 0.25), max stake % (0.5-5, default 2). Recompute client-side:
table per market + ALL (bets, win %, ROI, 95% bootstrap CI with 1000 resamples, seeded PRNG), bankroll curve
(inline SVG; bets sorted by gameday; stake = bank*min(max(f,0)*kelly, max_stake), f=(p*dec-1)/(dec-1); bank += stake*profit),
season ROI bars (SVG), ROI by EV bucket (min-6%, 6-10, 10-20, 20%+). Show MAE model vs market.
Note text: "Tuning on the backtest overfits. Change one thing, then judge it on live CLV."

### Live bet tracker (goal: 200 bets)
- localStorage key `bb_bets`. Fields: id, date, sport, event, bet, market, odds_taken (American), stake_units,
  model_p, model_ev, close_this, close_other, result (win|loss|push|""), notes.
- Progress bar N/200. Summary: avg CLV, beat-close %, graded count, units won, ROI; CLV by sport and by market.
- CLV = american_to_decimal(odds_taken) * devig(dec(close_this), dec(close_other)) - 1.
- Table with inline edit of closing prices + result; delete via in-page confirm (no window.confirm/alert).
- Add-bet form. Export CSV, import CSV (merge by id). Warning text: data lives in this browser; export often.
  CSV header = field list above (in that order).
- Settings panel: `nfl.json` settings read-only plus "Model settings change in model.py; the site rebuilds automatically."

## Odds math (`site/odds.js`, ES module, must match model.py)
american_to_decimal(a) = 1 + (a>0 ? a/100 : 100/-a); devig(da, db) = (1/da)/((1/da)+(1/db));
clv(taken, closeThis, closeOther); kellyStake(p, dec, bank, kelly, maxStake).
`site/selfcheck.js`: `node site/selfcheck.js` asserts american_to_decimal(-110)≈1.9091, (150)=2.5,
devig equal prices = 0.5, clv(+120,-110,-110)>0, clv(-130,-110,-110)<0, kelly no-edge = 0, kelly capped.
(Add `site/package.json` with {"type":"module"} if needed for node.)

Escape all ESPN text before inserting into HTML (textContent or an escape helper). Only link https URLs.
