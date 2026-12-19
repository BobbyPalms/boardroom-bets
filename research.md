# Research notes (2026-12-19)

Caveat: the sandbox proxy blocked site.api.espn.com and api.the-odds-api.com, so nothing below was tested live. Verify with a real browser fetch before relying on it.

## 1. ESPN unofficial scoreboard API

- CORS: probably open. A browser dashboard calls `site.api.espn.com/apis/site/v2/sports/` directly and its header comment says the endpoints send `Access-Control-Allow-Origin: *` ([DaButcherMan/Dashboard sports.js](https://github.com/DaButcherMan/Dashboard/blob/44ec3287d9a5aebdf2a795f6b665d4bedd79d27b/js/sports.js)). That is one repo's comment, not a header I saw. Check it yourself with `curl -I -H "Origin: https://x.github.io"`.
- Stability: the API is unofficial, undocumented and can change without notice, so wrap every parse in defensive code ([Zuplo guide on dev.to](https://dev.to/zuplo/unlocking-espns-hidden-api-a-developers-guide-1pp7)). That guide says nothing about CORS or rate limits.
- Rate limits and breakage in the last 30 days: nothing found. The GitHub search surfaced no ESPN-specific outage issues. A merged PR on 2026-12-15 still builds on ESPN schedules, closing lines and injuries for NBA ([BrettParke/nba-edge#1](https://github.com/BrettParke/nba-edge/pull/1), per last30days). I could not read the PR body, so I can't say which fields it uses.
- Odds fields: a third-party schema reference shows the scoreboard sample with no odds ([sports-skills response-schemas](https://github.com/machina-sports/sports-skills/blob/1f95bdd0afce22d5942b1ca751fc46255bb95440/skills/espn-api/references/response-schemas.md)). Odds are documented on the separate `/events/{id}/competitions/{id}/odds` endpoint:
  - `details` (e.g. "-3.5"), `overUnder`, `spread`, `overOdds`, `underOdds`
  - `homeTeamOdds` and `awayTeamOdds`, each with `favorite`, `moneyLine` and `spreadOdds`
  - `open.over.value`, `open.spread.home.line`, and `provider` (DraftKings in the sample)
- I could not confirm `competitions[0].odds[0]` on the scoreboard, the `moneyline.home.close.odds` shape, or which leagues carry odds in late 2026. The reference page doesn't say which leagues have odds. Treat the scoreboard odds block as best-effort and null-check every field.

## 2. Free live odds and scores alternatives

- The Odds API free plan: 500 credits a month, no card ([OddsPapi write-up](https://oddspapi.io/blog/the-odds-api-free-tier-limits), a competitor's post).
  - Live odds cost markets x regions credits, so 1 market and 1 region is about 500 calls a month.
  - Historical calls cost 10x. `/sports` and `/events` are free.
  - At the cap you get 401 or 429 until the monthly reset. Quota is in the `x-requests-remaining` and `x-requests-used` headers.
- CORS: The Odds API supports CORS from any origin. It needs an http(s) origin, so `file://` pages fail ([official CORS page](https://the-odds-api.com/manage/cors.html)).
- Key exposure: a static site that calls it directly exposes the key to visitors. A scheduled GitHub Action should fetch and commit JSON instead.
- Budget: 500 credits is about 16 a day. For a scheduled job, poll 1 sport x 1 region x 1 market a few times a day, and save a closing snapshot just before kickoff.
- Other free-tier options appear in the search results but I did not evaluate them: [sportsgameodds guide](https://sportsgameodds.com/your-guide-to-free-sportsbook-apis), [PinnFeed](https://github.com/ngongcm/public-api-list/pull/69) (Pinnacle odds, a pending list PR), and an [MCP server of closing lines](https://github.com/punkpeye/awesome-remote-mcp-servers/pull/5963) for 390k+ games (also a pending PR).

## 3. CLV, sample size and NFL features

- Sample size, rough numbers from [Compare n' Bet](https://comparenbet.pages.dev/guide-sample-size-significance), a calculator page of unknown authorship:
  - At -110, 95% confidence needs about 1,400 bets for a 5% ROI and about 8,700 for 2%.
  - At +5% observed ROI, the interval is about -8% to +18% at 200 bets and about -1% to +11% at 1,000 bets.
  - Under 500 bets is called "basically uninformative".
- So 200 live bets cannot prove an edge. They can only catch a broken model, or show whether CLV points the right way.
- The same page says CLV needs only about 50 to 100 bets for confidence. I did not verify that claim, and it needs a trustworthy closing line.
- Practical rule: log the line taken, the closing line and the result for every bet. Judge CLV first (percent of bets beating close, average no-vig probability gain). Treat win rate and ROI as unproven until the sample is in the thousands.
- Sharp-book closes are the best benchmark. The [Sharpery CLV page](https://www.sharpery.io/research/clv-long-term-profitability) had no sample-size content on the version I read.
- NFL features: there is little recent community evidence on travel, time zones or QB injuries. I found none for QB injuries and none for travel or time zones.
  - [Stick To The Model](https://sticktothemodel.com/blog/nfl-betting-angles-tested-27-seasons) tested 27 seasons of angles against a 52.4% break-even. Only division road dogs cleared it (53.8%, 763-656-44), and that fell to 51.6% since 2016. Rested home teams went 49.3%, cold-weather road dogs 45.2%, and Thursday home dogs 49.5%.
  - Takeaway: simple public angles are mostly already in the price.
  - A merged PR rewrote an NFL skill's situational, weather and public-bias rules to match a closing-line backtest on 7,147 games, 1999 to 2026 Week 13 ([JG-bella-sports#2](https://github.com/JonnyG84/JG-bella-sports/pull/2)). Only the search snippet was visible, so I don't know which rules survived.
  - An open issue references a sports-modeling course covering ratings, rest, home advantage, shrinkage and grading against the closing line ([open-familyoffice#2040](https://github.com/8W9aG/open-familyoffice/issues/2040)). It also names CLV papers for football and NFL.
- Design implication: use the market line as the base prediction. Test each feature (rest, travel, weather, QB status) as a residual on the closing line, and keep only those that survive out-of-sample.

## Sources blocked

reddit.com, hn.algolia.com, site.api.espn.com and api.the-odds-api.com were all denied by the proxy (403). The Polymarket host was not tried. GitHub API comment and timeline enrichment returned 403, and `gh pr view` failed because GraphQL is blocked. The WebFetch service rate-limited some pages, which I retried.

## Tools used

- last30days: engine ran in keyless fallback with no plan and no X, YouTube or Brave. It returned 6 GitHub items from the last 30 days (sources above). Reddit and HN returned 0 because they were blocked.
- agent-reach: the `agent-reach` CLI is not installed here, so the skill's read-only reach was done with `gh api` search (ESPN code hits, mostly not readable because repo access was blocked) plus WebFetch/WebSearch. It surfaced no X or Reddit content.
