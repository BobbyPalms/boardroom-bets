# Sports betting model (NFL + 9 more leagues)

Honest starting point: no model beats sportsbooks "day in and day out" on every market. Sharp books
are close to efficient. Winners find a small edge in a few markets, prove it with closing-line value
(CLV), size bets with fractional Kelly, and get limited by soft books once they win. This repo is
built around that.

## Website (free, GitHub Pages)

`site/` is a static site rebuilt every 30 minutes by `.github/workflows/site.yml`:
- **Live board**: every league's games (ESPN scoreboard), odds, no-vig probabilities. Click a game for the
  matchup page. Every league with a model shows the projected score, per-side probability, EV, stake, the
  sport's key factors, and official picks for markets that passed the backtest bar (see below).
- **Lab**: backtest tuner (min EV, markets, seasons, Kelly, max stake, recomputed in the browser) and the
  live bet tracker toward 200 bets with CLV. Tracker data lives in your browser; export the CSV often.
  The CSV uses the same columns as `clv.py`'s `bets.csv`.

Setup once: in the repo's Settings > Pages, set Source to "GitHub Actions". Data contract: `SPEC.md`.

## Files

| File | What it does |
|---|---|
| `model.py` | Features (Elo, scoring form, rest, weather) + market line -> ridge models for margin and total. Walk-forward backtest, weekly picks, quarter-Kelly staking, parlay EV helper |
| `clv.py` | Live ledger: log the price you got and the closing price. Reports avg CLV, beat-close %, ROI |
| `test_model.py` | Self-checks: odds math, grading, and a no-look-ahead leakage test |
| `export_site.py` | Writes `site/data/` (NFL picks, backtest bets, ESPN snapshots) for the website |
| `fetch_history.py` | ESPN scores + closing lines (2017+) for NCAAF, NBA, NCAAB, WNBA, NHL, MLB, EPL, MLS, UCL -> `history/<league>.csv` |
| `sports.py` | The NFL recipe for every other league, tuned per sport (table below). Walk-forward backtest, picks |
| `stadiums.csv` | Venue lat/lon, time zone, elevation for the travel/time-zone/altitude features |
| `games.csv` | nflverse data 1999-2026: scores, closing spread/total/moneyline and prices |

```
pip install pandas numpy scikit-learn
python model.py refresh      # pull latest lines
python model.py backtest
python model.py picks        # totals only by default (see PICK_MARKETS)
python test_model.py
```

## Backtest result (walk-forward, test seasons 2010-2026, 4,572 games, min EV 3%)

| Market | Bets | Win % | ROI | 95% CI |
|---|---|---|---|---|
| Totals | 1,852 | 52.7% | +4.4% | +0.0% to +8.7% |
| Spreads | 1,591 | 47.7% | -1.7% | -6.6% to +3.3% |
| Moneyline | 2,071 | 33.2% | -3.1% | -9.6% to +3.4% |
| All | 5,514 | 43.9% | -0.2% | -3.3% to +3.1% |

- Margin MAE: model 10.06 vs closing spread 10.02. The market is better at sides.
- Total MAE: model 10.46 vs closing total 10.48. A small edge on totals, consistent in both 2010-17 and 2018-26.
- Quarter-Kelly over all bets: bankroll 1.00 -> 1.30 over 17 seasons, with losing seasons like 2020 (-15%).
- Travel distance, time-zone shift, body clock and altitude made both models slightly worse in 2010-17 and
  2018-26, so they are shown on the site but not used for picks (the market already prices them).
- Totals were picked as the live market after looking at three markets, so treat it as a hypothesis.
  Live CLV over 200+ bets decides whether it's real.

## What the last 30 days of research says (Nov 19 - Dec 19, 2026)

- LLMs can't do this alone: KellyBench put 8 frontier models through a Premier League season and none made a profit; a 1990s Dixon-Coles model beat most of them ([Decrypt](https://decrypt.co/364406/ai-beat-sports-betting-market-top-8-models)).
- Pick models by calibration, not accuracy. That gave far higher returns ([Walsh & Joshi 2024, via GitHub](https://github.com/8W9aG/open-familyoffice/issues/71)). Keep the model decorrelated from the bookmaker ([Hubáček et al. 2019](https://github.com/8W9aG/open-familyoffice/issues/528)).
- Independent 2026 NFL backtests on GitHub mostly find no side edge vs the close ([JonJonz7/sports-betting-analytics](https://github.com/JonJonz7/sports-betting-analytics), [nfl-market-efficiency](https://github.com/gouthamperavali4610-web/nfl-market-efficiency)). That matches the spread result above.
- Parlays multiply the hold: about 9% on a 2-leg parlay vs about 4.5% on a single ([DeucesCracked](https://www.deucescracked.com/blog/how-parlay-odds-work-sportsbook-hold-expected-loss-2026)). Only combine legs that are each +EV. `parlay_ev()` assumes independence, so it overstates same-game parlays.
- CLV is the standard skill test ([Sharp Football Analysis](https://www.sharpfootballanalysis.com/sportsbook/clv-betting/)).

## Next steps, in order of expected value

1. Log every pick with `clv.py` at the best available price. Compare against a sharp close (Pinnacle or a prediction-market price).
2. Player props: the softest US market, but there is no free historical prop-odds data. Needs a paid odds feed (e.g. The Odds API historical) and player game logs (nflverse `load_player_stats`).
3. More sports: `build_features` and `candidate_bets` only need home/away, scores and lines. Feed it NBA/NHL/MLB CSVs with the same columns.
4. Add injury/QB-change data. The model has no idea when a starter is out, which is its biggest blind spot on early lines.

Bet only what you can afford to lose. Check that betting is legal where you are.

## Other sports (`sports.py`)

Same recipe as NFL: Elo + scoring form + the closing market line -> ridge regression, walk-forward by season,
min EV 3%, quarter Kelly, 2% cap. What changes per sport:

| League | Scoring model | Market anchor | Sport-specific factors |
|---|---|---|---|
| NBA | normal | spread | back-to-backs, 3 games in 4 nights, rest days |
| WNBA | normal | spread | back-to-backs, rest days |
| NCAAB | normal | spread | big home court, neutral sites, hard off-season reset (roster turnover) |
| NCAAF | normal | spread | home field, neutral sites (bowls), bye weeks, hard off-season reset |
| NHL | Poisson goals | moneyline | starting goalie form, back-to-backs; OT/shootout split by strength |
| MLB | normal | moneyline | starting pitcher form, ballpark run environment, slow team rating |
| EPL / MLS / UCL | Poisson goals | 3-way moneyline | draws priced directly; UCL keeps ratings across seasons |

NCAAB also uses conference games. Shown on matchup pages but kept out of the models (the backtest got no
more accurate with them): travel distance, time-zone shift and altitude for every league but EPL, conference
game for NCAAF, and starter names for NHL/MLB. Venue locations come from `history/places.csv`, built from
ESPN venue cities by `fetch_history.py` when `geonamescache` is installed (a local-only dependency).

Official picks per league: only markets whose out-of-sample ROI stays above zero at 95% confidence on 200+ bets
(the bar NFL totals cleared), and only bets with EV up to 15% (the NFL backtest showed bigger "edges" lose).
About 25 league-markets are tested, so one can pass by luck: live CLV is the real judge.

```
python fetch_history.py          # incremental download (Actions does this every 30 min)
python sports.py backtest nba    # or no league for all
python sports.py picks
```
