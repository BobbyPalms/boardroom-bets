import { americanToDecimal as dec, decimalToAmerican, devig, clv, kellyStake } from './odds.js';

const LEAGUES = [
  ['nfl', 'NFL', 'football/nfl'], ['ncaaf', 'NCAAF', 'football/college-football'],
  ['nba', 'NBA', 'basketball/nba'], ['ncaab', 'NCAAB', 'basketball/mens-college-basketball'],
  ['wnba', 'WNBA', 'basketball/wnba'], ['nhl', 'NHL', 'hockey/nhl'], ['mlb', 'MLB', 'baseball/mlb'],
  ['epl', 'EPL', 'soccer/eng.1'], ['mls', 'MLS', 'soccer/usa.1'], ['ucl', 'UCL', 'soccer/uefa.champions'],
].map(([id, label, path]) => ({ id, label, path }));
const FIELDS = ['id', 'date', 'sport', 'event', 'bet', 'market', 'odds_taken', 'stake_units', 'model_p',
  'model_ev', 'close_this', 'close_other', 'result', 'notes'];
const NUM = new Set(['odds_taken', 'stake_units', 'model_p', 'model_ev', 'close_this', 'close_other']);
const MARKETS = ['spread', 'total', 'moneyline'];
const GOAL = 200;
const FEATURE_LABELS = {
  elo_diff: 'Elo edge, home minus away (incl. home field)', off_h: 'Home scoring form: scored per game',
  def_h: 'Home scoring form: allowed per game', off_a: 'Away scoring form: scored per game',
  def_a: 'Away scoring form: allowed per game', off_sum: 'Combined scoring for', def_sum: 'Combined scoring against',
  rest_h: 'Home days of rest', rest_a: 'Away days of rest', b2b_h: 'Home on a back-to-back', b2b_a: 'Away on a back-to-back',
  three_in_four_h: 'Home: 3rd game in 4 nights', three_in_four_a: 'Away: 3rd game in 4 nights', neutral: 'Neutral site',
  sp_ra_h: 'Home starter (pitcher / goalie): allowed in his starts (form)', sp_ra_a: 'Away starter (pitcher / goalie): allowed in his starts (form)',
  park_runs: 'Ballpark: total runs per game (form)',
  rest_diff: 'Rest advantage, home minus away (days)', wind: 'Wind (mph)', cold: 'Cold game (under 35F)',
  dome: 'Dome / closed roof', div_game: 'Division game',
  away_travel_km: 'Away travel distance (km)', home_travel_km: 'Home travel distance (km)',
  away_tz_shift: 'Away time-zone shift (hours)', home_tz_shift: 'Home time-zone shift (hours)',
  away_body_clock: 'Away body-clock disadvantage', home_body_clock: 'Home body-clock disadvantage',
  altitude: 'High altitude (over 1,000 m)', conf_game: 'Conference game',
  home_sp_name: 'Home starter (pitcher / goalie)', away_sp_name: 'Away starter (pitcher / goalie)',
};
const YES_NO = new Set(['cold', 'dome', 'div_game', 'away_body_clock', 'home_body_clock', 'b2b_h', 'b2b_a',
  'three_in_four_h', 'three_in_four_a', 'neutral', 'conf_game', 'altitude']);

// ---------- tiny DOM helpers (textContent only, so ESPN text is never parsed as HTML) ----------
const maker = ns => (tag, props = {}, ...kids) => {
  const e = document.createElementNS(ns, tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, '');
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  e.append(...kids.flat(Infinity).filter(k => k != null && k !== false));
  return e;
};
const h = maker('http://www.w3.org/1999/xhtml');
const s = maker('http://www.w3.org/2000/svg');
const safeUrl = u => (typeof u === 'string' && u.startsWith('https://') ? u : null);

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const isAm = a => isNum(a) && Math.abs(a) >= 100;
const fmtAm = a => (isAm(a) ? (a > 0 ? `+${a}` : `${a}`) : '–');
const pct = (v, d = 1) => (isNum(v) ? `${(v * 100).toFixed(d)}%` : '–');
const signed = (v, d = 1) => (isNum(v) ? `${v > 0 ? '+' : ''}${(v * 100).toFixed(d)}%` : '–');
const sign = v => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
const signedEl = (v, d) => h('span', { class: sign(v) }, signed(v, d));
const localTime = d => { const t = new Date(d); return isNaN(t) ? '' : t.toLocaleString([], { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }); };

// ---------- data ----------
const getJSON = async (url, src) => {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 8000);
  try {
    const res = await fetch(url, { signal: ctl.signal });
    return res.ok ? { json: await res.json(), src, time: res.headers.get('last-modified') } : null;
  } catch { return null; } finally { clearTimeout(t); }
};
// Every league has data/<league>.json (model + picks) and a backtest file; models.json summarises them.
const models = {}, backtests = {};
let summary = null;
const loadModel = async id => (id in models ? models[id] : (models[id] = (await getJSON(`data/${id}.json`))?.json ?? null));
const loadBacktest = async id => (id in backtests ? backtests[id]
  : (backtests[id] = (await getJSON(id === 'nfl' ? 'data/backtest.json' : `data/backtest_${id}.json`))?.json ?? null));
const ready = getJSON('data/models.json').then(r => { summary = r?.json ?? null; });
const modelFor = (league, e) => models[league]?.games?.find(g => String(g.espn) === e.id);

function parseEvent(ev) {
  const c = ev.competitions?.[0] ?? {};
  const side = k => c.competitors?.find(t => t.homeAway === k) ?? {};
  const o = c.odds?.[0] ?? {};
  const team = t => ({ name: t.team?.displayName ?? t.team?.name ?? '?', abbr: t.team?.abbreviation ?? '?',
    logo: safeUrl(t.team?.logo), rec: t.records?.[0]?.summary, score: t.score });
  return { id: String(ev.id), name: ev.name, date: ev.date, home: team(side('home')), away: team(side('away')),
    status: (ev.status ?? c.status)?.type ?? {}, venue: c.venue?.fullName,
    odds: { details: o.details, ou: o.overUnder, hml: o.homeTeamOdds?.moneyLine, aml: o.awayTeamOdds?.moneyLine,
      over: o.overOdds, under: o.underOdds } };
}

const cache = {};
async function loadLeague(id) {
  const l = LEAGUES.find(x => x.id === id);
  loadModel(id);
  const r = (await getJSON(`https://site.api.espn.com/apis/site/v2/sports/${l.path}/scoreboard`, 'live'))
    ?? (await getJSON(`data/espn/${id}.json`, 'snapshot'));
  await loadModel(id);
  return (cache[id] = { league: id, src: r?.src ?? 'none', time: r?.time, events: (r?.json?.events ?? []).map(parseEvent) });
}

// ---------- router ----------
const main = document.getElementById('main');
let timer = null, rid = 0, curLeague = 'nfl', draft = null;
const routes = [[/^#\/game\/([^/]+)\/([^/]+)$/, viewGame], [/^#\/lab$/, viewLab], [/^/, viewLive]];

async function route() {
  clearInterval(timer);
  const my = ++rid, stale = () => my !== rid;
  await ready;
  if (stale()) return;
  main.replaceChildren();
  const hash = location.hash;
  const [, fn] = routes.find(([re]) => re.test(hash));
  document.querySelectorAll('nav a').forEach(a => {
    const on = a.dataset.nav === 'lab' ? hash === '#/lab' : hash !== '#/lab';
    on ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
  });
  window.scrollTo(0, 0);
  fn(...(hash.match(routes.find(([re]) => re.test(hash))[0]) ?? []).slice(1), stale);
}
addEventListener('hashchange', route);

// ---------- Section 1: live board ----------
function viewLive(stale) {
  const badge = h('span', { class: 'badge' }, 'loading');
  const list = h('div', { class: 'cards' });
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'League' }, LEAGUES.map(l =>
    h('button', { type: 'button', class: 'chip', 'data-id': l.id, onclick: () => { curLeague = l.id; mark(); refresh(); } }, l.label)));
  const mark = () => chips.querySelectorAll('.chip').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.id === curLeague)));
  const refresh = async () => {
    const want = curLeague, d = await loadLeague(want);
    if (stale() || want !== curLeague) return;
    badge.textContent = d.src === 'live' ? 'live'
      : d.src === 'snapshot' ? `snapshot ${d.time ? localTime(d.time) : ''}`.trim() : 'data unavailable';
    list.replaceChildren(...(d.events.length ? d.events.map(e => card(e, want))
      : [h('p', { class: 'mute' }, d.src === 'none' ? 'Data unavailable for this league right now.' : 'No games.')]));
  };
  mark();
  main.append(h('h1', {}, 'Live board'), chips, badge, list);
  refresh();
  timer = setInterval(refresh, 60000);
}

const statusText = e => (e.status.state === 'pre' ? localTime(e.date) : e.status.shortDetail ?? '');

function teamRow(t, showScore) {
  return h('div', { class: 'team' }, t.logo ? h('img', { src: t.logo, alt: '', loading: 'lazy' }) : null,
    h('span', { class: 'tn' }, t.name), t.rec ? h('span', { class: 'rec' }, t.rec) : null,
    showScore ? h('span', { class: 'sc' }, t.score ?? '') : null);
}

function projected(g) {
  if (!isNum(g?.pred_total) || !isNum(g?.pred_margin)) return null;
  return { home: (g.pred_total + g.pred_margin) / 2, away: (g.pred_total - g.pred_margin) / 2 };
}

const pickLabel = league => (models[league]?.settings?.trial ? 'MODEL PICK (trial)' : 'MODEL PICK');

function card(e, league) {
  const g = modelFor(league, e), p = projected(g), o = e.odds, started = e.status.state !== 'pre';
  return h('a', { class: 'card', href: `#/game/${league}/${encodeURIComponent(e.id)}` },
    h('div', { class: 'meta' }, h('span', {}, statusText(e)),
      g?.bets?.some(b => b.pick) ? h('span', { class: 'badge pick' }, pickLabel(league)) : null),
    teamRow(e.away, started), teamRow(e.home, started),
    h('div', { class: 'odds' },
      o.details ? h('span', {}, o.details) : null, isNum(o.ou) ? h('span', {}, `O/U ${o.ou}`) : null,
      isAm(o.aml) && isAm(o.hml) ? h('span', {}, `ML ${e.away.abbr} ${fmtAm(o.aml)} / ${e.home.abbr} ${fmtAm(o.hml)}`) : null),
    p ? h('div', { class: 'model' }, `Model: ${g.away} ${p.away.toFixed(1)} – ${g.home} ${p.home.toFixed(1)}`) : null);
}

// ---------- Matchup page ----------
async function viewGame(league, id, stale) {
  id = decodeURIComponent(id);
  main.append(h('p', { class: 'mute' }, 'Loading…'));
  const d = cache[league] ?? await loadLeague(league);
  if (stale()) return;
  const e = d.events.find(x => x.id === id);
  main.replaceChildren(h('p', {}, h('a', { href: '#/live' }, '← Live board')));
  if (!e) return main.append(h('p', {}, 'Game not found in the current data.'));
  const g = modelFor(league, e), p = projected(g), mdl = models[league];
  const started = e.status.state !== 'pre';
  main.append(
    h('h1', {}, `${e.away.name} at ${e.home.name}`),
    h('div', { class: 'panel' }, teamRow(e.away, started), teamRow(e.home, started),
      h('p', { class: 'mute' }, [statusText(e), e.venue].filter(Boolean).join(' · '))));
  if (g && p) main.append(h('p', {}, `Projected score: ${g.away} ${p.away.toFixed(1)} – ${g.home} ${p.home.toFixed(1)} (margin ${g.pred_margin.toFixed(1)}, total ${g.pred_total.toFixed(1)})`));
  main.append(h('h2', {}, 'Markets'), marketTable(e, league, g));
  if (mdl?.why) main.append(h('p', { class: 'mute' }, `What drives this sport's model: ${mdl.why}`));
  const st = mdl?.settings, roi = summary?.leagues?.[league]?.markets?.[st?.pick_markets?.[0]]?.roi;
  if (g) main.append(h('p', { class: st?.trial || !st?.pick_markets?.length ? 'warn' : 'mute' },
    !st?.pick_markets?.length ? 'No picks for this sport yet: not enough backtest bets. Model numbers are for research.'
      : st.trial ? `Trial picks for this sport: ${st.pick_markets.join(', ')}, its best backtest market` +
        (isNum(roi) ? ` (ROI ${(roi * 100).toFixed(1)}%)` : '') + ', which has not yet beaten the closing line. Log them to test it live.'
        : `Official picks for this sport: ${st.pick_markets.join(', ')} (other markets show model numbers only).`),
    h('h2', {}, 'Model features'), featureTable(g.features, league));
  else main.append(h('p', { class: 'warn' }, mdl ? 'The model has no line for this game yet: market-implied view only.'
    : 'No model data for this sport yet: market-implied view only.'));
}

function sideRows(e, g) {
  if (g) return (g.bets ?? []).map(b => ({ market: b.market, bet: b.bet, dec: b.dec, p: b.p, ev: b.ev, stake: b.stake_pct, pick: b.pick }));
  const o = e.odds, rows = [];
  const m = o.details?.match(/^(\S+)\s+([+-]\d+(?:\.\d+)?)$/);
  if (m) {
    const x = +m[2], other = m[1] === e.home.abbr ? e.away.abbr : e.home.abbr;
    rows.push({ market: 'spread', bet: `${m[1]} ${m[2]}` }, { market: 'spread', bet: `${other} ${x < 0 ? '+' : '-'}${Math.abs(x)}` });
  } else if (o.details) rows.push({ market: 'spread', bet: o.details });
  if (isNum(o.ou)) rows.push({ market: 'total', bet: `over ${o.ou}`, dec: isAm(o.over) ? dec(o.over) : null },
    { market: 'total', bet: `under ${o.ou}`, dec: isAm(o.under) ? dec(o.under) : null });
  if (isAm(o.hml) && isAm(o.aml)) rows.push({ market: 'moneyline', bet: `${e.home.abbr} ML`, dec: dec(o.hml) }, { market: 'moneyline', bet: `${e.away.abbr} ML`, dec: dec(o.aml) });
  return rows;
}

function marketTable(e, league, g) {
  const rows = sideRows(e, g);
  if (!rows.length) return h('p', { class: 'mute' }, 'No odds posted.');
  const head = ['Market', 'Side', 'Price', 'No-vig', ...(g ? ['Model', 'EV', 'Stake %', ''] : []), ''];
  return h('div', { class: 'scroll' }, h('table', {},
    h('thead', {}, h('tr', {}, head.map((t, i) => h('th', { class: i > 1 ? 'num' : '' }, t)))),
    h('tbody', {}, rows.map(r => {
      const pair = rows.filter(x => x.market === r.market); // 2 sides, or 3 for a soccer moneyline
      const nv = pair.length >= 2 && pair.every(x => x.dec) ? (1 / r.dec) / pair.reduce((t, x) => t + 1 / x.dec, 0) : null;
      return h('tr', {}, h('td', {}, r.market), h('td', {}, r.bet),
        h('td', { class: 'num' }, r.dec ? fmtAm(decimalToAmerican(r.dec)) : '–'), h('td', { class: 'num' }, pct(nv)),
        ...(g ? [h('td', { class: 'num' }, pct(r.p)), h('td', { class: 'num' }, signedEl(r.ev)),
          h('td', { class: 'num' }, isNum(r.stake) ? r.stake.toFixed(2) : '–'),
          h('td', {}, r.pick ? h('span', { class: 'badge pick' }, pickLabel(league)) : null)] : []),
        h('td', {}, h('button', { type: 'button', 'aria-label': `Log bet: ${r.bet}`, onclick: () => {
          draft = { sport: league, event: `${e.away.abbr} @ ${e.home.abbr}`, bet: r.bet, market: r.market,
            odds_taken: r.dec ? decimalToAmerican(r.dec) : '', model_p: isNum(r.p) ? +r.p.toFixed(4) : '', model_ev: isNum(r.ev) ? +r.ev.toFixed(4) : '' };
          location.hash = '#/lab';
        } }, 'Log this bet')));
    }))));
}

function featureTable(f = {}, league) {
  const fmt = (k, v) => (v == null ? '–' : typeof v === 'string' ? v : YES_NO.has(k) ? (v ? 'Yes' : 'No') : Number.isInteger(v) ? v : (+v).toFixed(2));
  const starter = league === 'nhl' ? 'starting goalie' : 'starting pitcher';
  const label = k => (FEATURE_LABELS[k] ?? k).replace('starter (pitcher / goalie)', starter);
  return h('div', { class: 'scroll' }, h('table', {}, h('tbody', {}, Object.entries(f).map(([k, v]) =>
    h('tr', {}, h('td', {}, label(k)), h('td', { class: 'num' }, fmt(k, v)))))));
}

// ---------- Section 2: Lab ----------
let labLeague = 'nfl';
function viewLab(stale) {
  main.append(h('h1', {}, 'Lab'), h('h2', {}, 'Backtest tuner'));
  const box = h('div');
  const pick = h('select', { 'aria-label': 'Backtest league', onchange: () => { labLeague = pick.value; show(); } },
    LEAGUES.map(l => h('option', { value: l.id }, l.label)));
  pick.value = labLeague;
  const show = async () => {
    box.replaceChildren(h('p', { class: 'mute' }, 'Loading backtest…'));
    const want = labLeague, b = await loadBacktest(want), mdl = await loadModel(want);
    if (stale() || want !== labLeague) return;
    box.replaceChildren();
    tuner(box, b, mdl?.settings, want);
  };
  main.append(h('label', { class: 'row' }, 'League', pick), box, h('h2', {}, 'Live bet tracker'));
  show();
  tracker();
  main.append(h('h2', {}, 'Settings'), settingsPanel());
}

// mulberry32: seeded so the CI does not jitter between slider moves
const prng = seed => () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };

function stats(profits) {
  const n = profits.length, sum = profits.reduce((a, b) => a + b, 0);
  const wins = profits.filter(x => x > 0).length, losses = profits.filter(x => x < 0).length;
  let ci = null;
  if (n) {
    const rnd = prng(12345), means = [];
    for (let i = 0; i < 1000; i++) { let t = 0; for (let j = 0; j < n; j++) t += profits[(rnd() * n) | 0]; means.push(t / n); }
    means.sort((a, b) => a - b);
    ci = [means[24], means[974]];
  }
  return { n, win: wins + losses ? wins / (wins + losses) : null, roi: n ? sum / n : null, ci };
}

function bars(items, label) {
  const W = 360, H = 150, top = 12, bot = 30, zero = top + (H - top - bot) / 2, half = (H - top - bot) / 2;
  const max = Math.max(0.01, ...items.map(i => Math.abs(i.v ?? 0))), bw = W / items.length;
  return s('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': label },
    s('line', { class: 'axis', x1: 0, x2: W, y1: zero, y2: zero }),
    items.map((it, i) => {
      const hh = (Math.abs(it.v ?? 0) / max) * half, x = i * bw + bw * 0.15;
      return [s('rect', { class: `bar ${sign(it.v)}`, x, width: bw * 0.7, y: it.v < 0 ? zero : zero - hh, height: hh },
        s('title', {}, `${it.label}: ${signed(it.v)} (n=${it.n})`)),
        s('text', { x: i * bw + bw / 2, y: H - 18 }, it.label), it.sub ? s('text', { x: i * bw + bw / 2, y: H - 7 }, it.sub) : null];
    }));
}

function curve(vals) {
  const W = 360, H = 140, lo = Math.min(...vals), hi = Math.max(...vals), n = vals.length;
  const y = v => H - 4 - ((v - lo) / (hi - lo || 1)) * (H - 8);
  return s('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Bankroll curve' },
    s('line', { class: 'axis', x1: 0, x2: W, y1: y(100), y2: y(100) }),
    s('polyline', { class: 'line', 'vector-effect': 'non-scaling-stroke', points: vals.map((v, i) => `${(i / (n - 1 || 1)) * W},${y(v)}`).join(' ') }));
}

function tuner(box, bt, st0 = {}, league = 'nfl') {
  if (!bt?.bets?.length) return box.append(h('p', { class: 'mute' }, 'Backtest data unavailable for this league.'));
  const why = league === 'nfl' ? summary?.leagues?.nfl?.why : summary?.leagues?.[league]?.why;
  if (why) box.append(h('p', { class: 'mute' }, `Model focus: ${why}`));
  const rows = bt.bets.map(r => Object.fromEntries(bt.cols.map((c, i) => [c, r[i]]))).sort((a, b) => (a.gameday < b.gameday ? -1 : a.gameday > b.gameday ? 1 : 0));
  const seasons = [...new Set(rows.map(r => r.season))].sort((a, b) => a - b);
  const out = h('div');
  let tm; const upd = () => { clearTimeout(tm); tm = setTimeout(render, 150); }; // debounce: bootstrap over ~9k bets is heavy
  const range = (min, max, step, value, unit) => {
    const input = h('input', { type: 'range', min, max, step, value, oninput: () => { o.textContent = `${input.value}${unit}`; upd(); } });
    const o = h('output', {}, `${value}${unit}`);
    return { input, el: [input, o] };
  };
  st0 = st0 || {}; // defaults come from model.py / sports.py via <league>.json
  const ev = range(0, 20, 0.5, (st0.min_ev ?? 0.03) * 100, '%'), kelly = range(0.1, 1, 0.05, st0.kelly ?? 0.25, ''), cap = range(0.5, 5, 0.5, (st0.max_stake ?? 0.02) * 100, '%');
  const sel = v => { const e = h('select', { onchange: upd }, seasons.map(y => h('option', { value: y }, y))); e.value = v; return e; };
  const from = sel(seasons[0]), to = sel(seasons.at(-1));
  const checks = MARKETS.map(m => h('input', { type: 'checkbox', value: m, checked: true, onchange: upd }));
  box.append(h('div', { class: 'panel grid' },
    h('label', {}, 'Min EV', ev.el), h('label', {}, 'Kelly fraction', kelly.el), h('label', {}, 'Max stake', cap.el),
    h('label', {}, 'From season', from), h('label', {}, 'To season', to),
    h('fieldset', { class: 'checks' }, h('legend', { class: 'mute' }, 'Markets'),
      checks.map(c => h('label', { class: 'row' }, c, c.value)))), out,
    h('p', { class: 'warn' }, 'Tuning on the backtest overfits. Change one thing, then judge it on live CLV.'));

  function render() {
    const mk = new Set(checks.filter(c => c.checked).map(c => c.value));
    const sub = rows.filter(r => r.ev > ev.input.value / 100 && mk.has(r.market) && r.season >= +from.value && r.season <= +to.value);
    const groups = [...MARKETS.filter(m => mk.has(m)).map(m => [m, sub.filter(r => r.market === m)]), ['ALL', sub]];
    let bank = 100;
    const bankroll = sub.map(r => (bank += kellyStake(r.p, r.dec, bank, +kelly.input.value, cap.input.value / 100) * r.profit));
    const bySeason = seasons.filter(y => y >= +from.value && y <= +to.value).map(y => {
      const p = sub.filter(r => r.season === y).map(r => r.profit); const st = stats0(p);
      return { label: `'${String(y).slice(2)}`, v: st.roi, n: p.length };
    });
    const buckets = [['min-6%', -Infinity, 6], ['6-10%', 6, 10], ['10-20%', 10, 20], ['20%+', 20, Infinity]].map(([label, lo, hi]) => {
      const p = sub.filter(r => r.ev * 100 >= lo && r.ev * 100 < hi).map(r => r.profit);
      return { label, v: stats0(p).roi, n: p.length, sub: `n=${p.length}` };
    });
    out.replaceChildren(
      h('div', { class: 'scroll' }, h('table', {},
        h('thead', {}, h('tr', {}, ['Market', 'Bets', 'Win % (no pushes)', 'ROI', '95% CI'].map((t, i) => h('th', { class: i ? 'num' : '' }, t)))),
        h('tbody', {}, groups.map(([name, rs]) => {
          const st = stats(rs.map(r => r.profit));
          return h('tr', {}, h('td', {}, name), h('td', { class: 'num' }, st.n), h('td', { class: 'num' }, pct(st.win)),
            h('td', { class: 'num' }, signedEl(st.roi)), h('td', { class: 'num' }, st.ci ? `${signed(st.ci[0])} to ${signed(st.ci[1])}` : '–'));
        })))),
      h('p', { class: 'mute' }, [
        isNum(bt.mae?.margin_market) ? `Margin MAE: model ${bt.mae.margin_model} vs market ${bt.mae.margin_market}.` : null,
        isNum(bt.mae?.total_market) ? `Total MAE: model ${bt.mae.total_model} vs market ${bt.mae.total_market}.` : null,
        isNum(bt.mae?.brier_market) ? `Home-win Brier (lower is better): model ${bt.mae.brier_model} vs market ${bt.mae.brier_market}.` : null,
      ].filter(Boolean).join(' ')),
      h('div', { class: 'cols' },
        h('div', {}, h('h3', {}, `Bankroll (start 100, end ${bankroll.length ? bankroll.at(-1).toFixed(1) : '100.0'})`), bankroll.length ? curve([100, ...bankroll]) : h('p', { class: 'mute' }, 'No bets selected.')),
        h('div', {}, h('h3', {}, 'ROI by season'), bars(bySeason, 'ROI by season')),
        h('div', {}, h('h3', {}, 'ROI by EV bucket'), bars(buckets, 'ROI by EV bucket'))));
  }
  const stats0 = p => ({ roi: p.length ? p.reduce((a, b) => a + b, 0) / p.length : null });
  render();
}

// ---- tracker ----
let bets = (() => { try { return JSON.parse(localStorage.getItem('bb_bets')) || []; } catch { return []; } })();
const save = () => localStorage.setItem('bb_bets', JSON.stringify(bets));
const clvOf = b => ([b.odds_taken, b.close_this, b.close_other].every(isAm) ? clv(b.odds_taken, b.close_this, b.close_other) : null);
const graded = () => bets.filter(b => b.result && isAm(b.odds_taken) && b.stake_units > 0);
const units = b => (b.result === 'win' ? b.stake_units * (dec(b.odds_taken) - 1) : b.result === 'loss' ? -b.stake_units : 0);
const avg = a => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);

function tracker() {
  const sumBox = h('div'), tbody = h('tbody'), status = h('p', { class: 'mute', role: 'status' });
  const stat = (k, v) => h('div', { class: 'panel' }, h('div', { class: 'mute' }, k), h('strong', {}, v));

  function summary() {
    const g = graded(), staked = g.reduce((a, b) => a + b.stake_units, 0), won = g.reduce((a, b) => a + units(b), 0);
    const cl = bets.map(b => [b, clvOf(b)]).filter(([, c]) => c !== null);
    const by = key => {
      const m = {}; cl.forEach(([b, c]) => (m[b[key] || '(none)'] ??= []).push(c));
      return h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, key), h('th', { class: 'num' }, 'Bets'), h('th', { class: 'num' }, 'Avg CLV'))),
        h('tbody', {}, Object.entries(m).map(([k, v]) => h('tr', {}, h('td', {}, k), h('td', { class: 'num' }, v.length), h('td', { class: 'num' }, signedEl(avg(v)))))));
    };
    sumBox.replaceChildren(
      h('label', {}, `Progress ${bets.length}/${GOAL}`, h('progress', { max: GOAL, value: Math.min(bets.length, GOAL) })),
      h('div', { class: 'grid' }, stat('Avg CLV', signedEl(avg(cl.map(x => x[1])))),
        stat('Beat close', cl.length ? pct(cl.filter(x => x[1] > 0).length / cl.length, 0) : '–'),
        stat('Graded', g.length), stat('Units won', h('span', { class: sign(won) }, `${won > 0 ? '+' : ''}${won.toFixed(2)}`)),
        stat('ROI', staked ? signedEl(won / staked) : '–')),
      h('div', { class: 'cols' }, h('div', { class: 'scroll' }, by('sport')), h('div', { class: 'scroll' }, by('market'))));
  }

  const numIn = (b, k, label) => h('input', { type: 'number', step: 'any', class: 'sm', 'aria-label': `${label} for ${b.bet}`, value: b[k],
    onchange: e => { b[k] = e.target.value === '' ? '' : +e.target.value; save(); upd(b); } });
  const clvCells = new Map();
  function upd(b) {
    const c = clvOf(b), cell = clvCells.get(b.id);
    cell.className = `num ${sign(c)}`; cell.textContent = signed(c);
    summary();
  }

  function row(b) {
    const cell = h('td', { class: 'num' }); clvCells.set(b.id, cell);
    const act = h('td');
    const askDelete = () => act.replaceChildren(
      h('button', { type: 'button', onclick: () => { bets = bets.filter(x => x !== b); save(); list(); } }, 'Confirm delete'),
      h('button', { type: 'button', onclick: () => act.replaceChildren(delBtn()) }, 'Cancel'));
    const delBtn = () => h('button', { type: 'button', 'aria-label': `Delete ${b.bet}`, onclick: askDelete }, 'Delete');
    act.append(delBtn());
    const res = h('select', { 'aria-label': `Result for ${b.bet}`, onchange: () => { b.result = res.value; save(); upd(b); } },
      ['', 'win', 'loss', 'push'].map(v => h('option', { value: v }, v || 'open')));
    res.value = b.result;
    const tr = h('tr', {}, [b.date, b.sport, b.event, b.bet, b.market, fmtAm(b.odds_taken), b.stake_units,
      isNum(b.model_p) ? pct(b.model_p) : '–', isNum(b.model_ev) ? signed(b.model_ev) : '–'].map(v => h('td', {}, v)),
      h('td', {}, numIn(b, 'close_this', 'Closing price, this side')), h('td', {}, numIn(b, 'close_other', 'Closing price, other side')),
      cell, h('td', {}, res), h('td', {}, b.notes), act);
    const c = clvOf(b); cell.className = `num ${sign(c)}`; cell.textContent = signed(c);
    return tr;
  }
  function list() {
    clvCells.clear();
    tbody.replaceChildren(...(bets.length ? bets.map(row) : [h('tr', {}, h('td', { colspan: 15, class: 'mute' }, 'No bets logged yet.'))]));
    summary();
  }

  // ---- add form ----
  const inp = (name, label, props = {}) => h('label', {}, label, h('input', { name, ...props }));
  const sport = h('select', { name: 'sport' }, LEAGUES.map(l => h('option', { value: l.id }, l.label)));
  const market = h('select', { name: 'market' }, [...MARKETS, 'other'].map(m => h('option', { value: m }, m)));
  const form = h('form', { class: 'panel', onsubmit: ev => {
    ev.preventDefault();
    const f = Object.fromEntries(new FormData(form));
    const rec = norm({ ...f, id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), result: '' });
    if (!isAm(rec.odds_taken)) return (status.textContent = 'Odds taken must be American, e.g. -110 or +150.');
    if (!(rec.stake_units > 0)) return (status.textContent = 'Stake must be above 0.');
    bets.push(rec); save(); form.reset(); list(); fill({}); status.textContent = `Logged: ${rec.bet}`;
  } },
    h('div', { class: 'grid' }, inp('date', 'Date', { type: 'date', required: true }), h('label', {}, 'Sport', sport),
      inp('event', 'Event', { required: true }), inp('bet', 'Bet', { required: true }), h('label', {}, 'Market', market),
      inp('odds_taken', 'Odds taken (American)', { type: 'number', step: 'any', required: true }),
      inp('stake_units', 'Stake (units)', { type: 'number', step: 'any', min: 0, required: true }),
      inp('model_p', 'Model p', { type: 'number', step: 'any', min: 0, max: 1 }), inp('model_ev', 'Model EV', { type: 'number', step: 'any' }),
      inp('close_this', 'Close, this side', { type: 'number', step: 'any' }), inp('close_other', 'Close, other side', { type: 'number', step: 'any' }),
      inp('notes', 'Notes')),
    h('div', { class: 'actions' }, h('button', { type: 'submit' }, 'Add bet')));
  const fill = d => {
    d = { date: new Date().toLocaleDateString('en-CA'), ...d };
    for (const el of form.elements) if (el.name && d[el.name] !== undefined) el.value = d[el.name];
  };
  fill(draft ?? {});

  // ---- CSV ----
  const cell = v => {
    v = String(v ?? '');
    if (/^[=+@\t\r]/.test(v) || (/^-/.test(v) && isNaN(v))) v = `'${v}`; // block spreadsheet formulas, keep -110
    return /[",\n\r]/.test(v) ? `"${v.replaceAll('"', '""')}"` : v;
  };
  const exportCsv = () => {
    const csv = [FIELDS, ...bets.map(b => FIELDS.map(k => b[k]))].map(r => r.map(cell).join(',')).join('\n') + '\n';
    const a = h('a', { href: URL.createObjectURL(new Blob([csv], { type: 'text/csv' })), download: 'bb_bets.csv' });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(a.href);
  };
  const importCsv = async e => {
    const [hd, ...rs] = parseCSV(await e.target.files[0].text());
    e.target.value = '';
    let n = 0;
    for (const r of rs.filter(r => r.some(Boolean))) {
      const rec = norm(Object.fromEntries(hd.map((k, i) => [k.trim(), r[i]])));
      if (!rec.id) rec.id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
      const i = bets.findIndex(b => b.id === rec.id);
      i < 0 ? bets.push(rec) : (bets[i] = rec); n++;
    }
    save(); list(); status.textContent = `Imported ${n} rows.`;
  };

  main.append(
    h('p', { class: 'warn' }, 'Bets live in this browser only (localStorage). Export CSV often.'), sumBox, h('h3', {}, 'Add bet'), form,
    h('div', { class: 'actions' }, h('button', { type: 'button', onclick: exportCsv }, 'Export CSV'),
      h('label', { class: 'row' }, 'Import CSV', h('input', { type: 'file', accept: '.csv,text/csv', onchange: importCsv }))), status,
    h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {},
      ['Date', 'Sport', 'Event', 'Bet', 'Market', 'Odds', 'Stake', 'Model p', 'Model EV', 'Close this', 'Close other', 'CLV', 'Result', 'Notes', ''].map(t => h('th', {}, t)))), tbody)));
  list();
  if (draft) { form.scrollIntoView(); form.elements.stake_units.focus(); draft = null; }
}

function norm(r) {
  const o = {};
  for (const k of FIELDS) {
    const v = r[k] ?? '';
    o[k] = NUM.has(k) ? (v === '' || isNaN(+v) ? '' : +v) : String(v).replace(/^'(?=[=+@\t\r-])/, ''); // undo export's formula guard
  }
  if (!['win', 'loss', 'push'].includes(o.result)) o.result = '';
  return o;
}

function parseCSV(t) {
  const rows = []; let r = [], f = '', q = false;
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (q) { if (c === '"') { if (t[i + 1] === '"') { f += '"'; i++; } else q = false; } else f += c; }
    else if (c === '"') q = true;
    else if (c === ',') { r.push(f); f = ''; }
    else if (c === '\n' || c === '\r') { if (c === '\r' && t[i + 1] === '\n') i++; r.push(f); rows.push(r); r = []; f = ''; }
    else f += c;
  }
  if (f || r.length) { r.push(f); rows.push(r); }
  return rows;
}

function settingsPanel() {
  const L = summary?.leagues;
  return h('div', { class: 'panel' }, L
    ? h('div', { class: 'scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, ['League', 'Pick markets', 'What the model weighs'].map(t => h('th', {}, t)))),
      h('tbody', {}, LEAGUES.filter(l => L[l.id]).map(l => h('tr', {}, h('td', {}, l.label),
        h('td', {}, L[l.id].pick_markets?.length ? L[l.id].pick_markets.join(', ') + (L[l.id].trial ? ' (trial)' : '') : 'none yet'),
        h('td', {}, L[l.id].why ?? ''))))))
    : h('p', { class: 'mute' }, 'models.json unavailable.'),
    h('p', { class: 'mute' }, 'A market gets official picks only when its backtest ROI stays above zero at 95% confidence on 200+ bets. ' +
      'Sports without one get trial picks in their best-backtesting market, to test live. ' +
      'Min EV 3%, max EV 15% (bigger "edges" lost in the backtest), quarter Kelly, 2% cap. ' +
      'Settings change in model.py (NFL) and sports.py (other sports); the site rebuilds automatically.'));
}

route();
