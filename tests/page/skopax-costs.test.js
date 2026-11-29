const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const TODAY = '2026-10-24';
const KEY = 'log|checkout-service|ERROR|boom';
const KEY2 = 'cf-status|cloudflare/CDN/Cache';
const PARTS = ['cacheRead', 'input', 'cacheWrite5m', 'cacheWrite1h', 'output', 'webSearch'];
const SOURCES = ['pod', 'page', 'slack', 'assess', 'gate', 'smalltalk'];
const cells = (tr) => [...tr.querySelectorAll('td')].map((td) => td.textContent);
const USAGE = {since: iso(7 * 1440), runs: 4, usd: 2, turns: 30, usage: {input_tokens: 12000, output_tokens: 11800, cache_read_input_tokens: 150000, cache_creation_input_tokens: 28000}, cacheShare: 0.789,
  models: {'claude-opus-5-5': 30}, outcomes: {done: 4}, tools: [], keys: [], slowest: []};

function money(parts) { const m = Object.assign({cacheRead: 0, input: 0, cacheWrite5m: 0, cacheWrite1h: 0, output: 0, webSearch: 0}, parts); m.total = PARTS.reduce((a, p) => a + m[p], 0); return m; }
function plus(a, b) { const m = {}; PARTS.forEach((k) => { m[k] = a[k] + b[k]; }); m.total = PARTS.reduce((x, k) => x + m[k], 0); return m; }
const ADVISOR = money({input: 0.15, output: 0.05});
const SHARED = JSON.parse(fs.readFileSync(require('path').join(__dirname, 'skopax-costs-advisor.json'), 'utf8'));
const EXECUTOR = money({cacheRead: 0.6, input: 0.05, cacheWrite5m: 0.3, output: 0.35});
function zero() { return {pod: 0, page: 0, slack: 0, chat: 0, assess: 0, gate: 0, smalltalk: 0, pagescan: 0, selfreview: 0, threadsummary: 0, mcp: 0, guard: 0}; }
function keysFor(days) {
  if (days === 1) return [...Array(24).keys()].map((h) => TODAY + 'T' + String(h).padStart(2, '0'));
  return [...Array(days).keys()].reverse().map((n) => new Date(Date.UTC(2026, 9, 24 - n)).toISOString().slice(0, 10));
}

function costsBody(days, guard) {
  const keys = keysFor(days), last = keys.length - 1;
  const perBucket = keys.map((t) => Object.assign({t}, zero(), {total: 0}));
  const cache = keys.map((t) => ({t, hit: {pod: null, page: null, slack: null, assess: null, gate: null, smalltalk: null}, writeUsd: zero()}));
  Object.assign(perBucket[last], {pod: 1.5, assess: 0.6, total: 2.1});
  Object.assign(perBucket[last - 1], {slack: 0.25, gate: 0.0003, total: 0.2503});
  cache[last - 3].hit.pod = 0.4;
  cache[last - 2].hit.pod = 0.5;
  cache[last].hit.pod = 0.95;
  cache[last].writeUsd.pod = 0.3;
  cache[last - 1].hit.slack = 0;
  cache[last - 1].writeUsd.slack = 0.2;
  if (guard) Object.assign(perBucket[last], {guard: 0.06, total: 2.16});
  return {days, from: keys[0].slice(0, 10), to: TODAY, bucket: days === 1 ? 'hour' : 'day', guardOn: !!guard,
    today: {day: TODAY, spent: 3.4, cap: 20}, total: {usd: 2.7503, advisorUsd: SHARED.total.advisorUsd, calls: 6, runs: 4, cacheHit: 0.93}, avg: {slackAsk: 0.25, podRun: 1.5}, perBucket, cache,
    sources: [
      {source: 'pod', calls: 2, runs: 1, usd: plus(EXECUTOR, ADVISOR), cacheHit: 0.95, avgRun: 1.5, models: {'claude-opus-5-5': 2},
       advisor: SHARED.source},
      {source: 'page', calls: 1, runs: 1, usd: money({input: 0.4}), cacheHit: 0, avgRun: 0.4, models: {'claude-opus-5-5': 1}},
      {source: 'slack', calls: 1, runs: 1, usd: money({input: 0.05, cacheWrite1h: 0.2}), cacheHit: 0, avgRun: 0.25, models: {'claude-sonnet-5-5': 1}},
      {source: 'assess', calls: 1, runs: 1, usd: money({output: 0.6}), cacheHit: null, avgRun: 0.6, models: {'claude-opus-5-5': 1}},
      {source: 'gate', calls: 1, runs: 0, usd: money({input: 0.0002, output: 0.0001}), cacheHit: 0, avgRun: null, models: {'claude-haiku-5-5': 1}},
      {source: 'smalltalk', calls: 0, runs: 0, usd: money({}), cacheHit: null, avgRun: null, models: {}}].concat(guard ? [
      {source: 'guard', calls: 3, runs: 2, usd: money({input: 0.05, output: 0.01}), cacheHit: 0, avgRun: 0.03, models: {'gpt-6.2-sol': 3}, advisor: null,
       categories: guard === 'noted' ? {contradicted: 2, injection: 1, '<b>bad</b>': 4} : guard === 'declined' ? {other: 1, declined: 2} : guard === 'second' ? {contradicted: 1} : {},
       ...(guard === 'second' ? {secondOpinions: 3} : guard === 'second-only' ? {secondOpinions: 2} : guard === 'zero' ? {secondOpinions: 0} : {})}] : []),
    models: [{model: 'claude-opus-5-5', calls: 4, usd: 2.5}, {model: 'claude-sonnet-5-5', calls: 1, usd: 0.25}, {model: 'claude-haiku-5-5', calls: 1, usd: 0.0003}],
    topCards: [{key: KEY, runs: 3, usd: 1.9503}, {key: KEY2, runs: 1, usd: 0.2}],
    topAskers: [{by: 'dora.lane', runs: 1, calls: 1, usd: 0.4}, {by: 'adam.baker@example.com', runs: 1, calls: 2, usd: 0.2503}, {by: 'token', runs: 1, calls: 1, usd: 0.33}],
    runs: [
      {id: 'r1', at: iso(30), source: 'pod', by: 'pod', trigger: 'cards', outcome: 'done', what: KEY, keys: [KEY], model: 'claude-opus-5-5', effort: 'medium', calls: 2, toolCalls: 2, advisorCalls: SHARED.run.advisorCalls, advisorUsd: SHARED.run.advisorUsd, advisorModel: SHARED.run.advisorModel, seconds: 95,
       usd: plus(EXECUTOR, ADVISOR), cacheHit: 0.95},
      {id: 'r4', at: iso(60), source: 'assess', by: 'server', trigger: 'assess', outcome: 'failed', what: '2 deploys, 1 flagged', keys: [], model: 'claude-opus-5-5', effort: 'medium', calls: 1, toolCalls: 1, seconds: 180,
       usd: money({output: 0.6}), cacheHit: null},
      {id: 'r2', at: iso(90), source: 'slack', by: 'adam.baker@example.com', trigger: null, outcome: null, what: KEY, keys: [KEY], model: 'claude-sonnet-5-5', effort: 'low', calls: 1, toolCalls: null, seconds: null,
       usd: money({input: 0.05, cacheWrite1h: 0.2}), cacheHit: 0}]};
}

function stateWith() {
  return {rev: 5, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(120), sweptAt: '21:04', nextRun: '22:04', serverPasses: {prom: {at: iso(7)}},
    sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'h', points: [], at: iso(1)},
    anomalies: [{key: KEY, svc: 'checkout-service', label: 'ERROR pattern', sev: 'warn', status: 'open', now: 40, d1: 5, d7: 4, firstSeen: iso(30), lastSeen: iso(1), ns: '-', src: 'logs'}],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, deploys: []};
}

async function boot(opts) {
  const o = opts || {};
  const errors = [], gets = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = stateWith();
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state).replace(/<\//g, '<\\/'));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/' + (o.hash || ''), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.localStorage.setItem('skopax-live', '1');
      if (o.i18n) { w.SKOPAX_I18N = o.i18n; w.document.cookie = 'skopax_lang=' + Object.keys(o.i18n)[0] + '; path=/'; }
      else if (o.lang) { w.SKOPAX_I18N = {[o.lang]: JSON.parse(fs.readFileSync(require('path').join(__dirname, '..', '..', 'skopax', 'locale', o.lang, 'page.json'), 'utf8')).page}; w.document.cookie = 'skopax_lang=' + o.lang + '; path=/'; }
      if (o.days) w.localStorage.setItem('skopax-costs-days', o.days);
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        const path = String(p);
        gets.push(path);
        const rec = path.match(/^\/api\/investigations\/([^?]+)$/);
        if (rec && o.records) return o.records[decodeURIComponent(rec[1])] ? {ok: true, status: 200, json: async () => o.records[decodeURIComponent(rec[1])]} : {ok: false, status: 404, json: async () => ({detail: 'no such run'})};
        if (path.startsWith('/api/costs')) {
          if (o.costs) return {ok: false, status: o.costs, json: async () => ({detail: 'no'})};
          const body = costsBody(Number(new URL(path, 'https://skopax.example.com').searchParams.get('days')), o.guard);
          const guardSource = body.sources.find((x) => x.source === 'guard');
          if (guardSource && !o.objections) delete guardSource.categories;
          if (o.objections) {
            body.objectionRuns = o.objections;
            body.guardPerBucket = body.perBucket.map((b) => Object.assign({t: b.t, injection: 0, harmful: 0, leak: 0, contradicted: 0, other: 0, declined: 0}, (o.guardOver || {})[body.perBucket.indexOf(b) - body.perBucket.length]));
          }
          if (path.includes('runs=all')) {
            if (!o.allRuns) return {ok: false, status: 500, json: async () => ({detail: 'no'})};
            body.runs = o.allRuns;
          }
          return {ok: true, status: 200, json: async () => body};
        }
        if (o.hold && path.startsWith('/api/investigations')) await o.hold;
        if (o.noUsage && path.startsWith('/api/investigator/usage')) return {ok: false, status: 404, json: async () => ({})};
        const me = o.guest ? {loginEnabled: true, user: null, operator: false, jira: false}
          : {loginEnabled: true, user: 'dora.lane@example.com', operator: true, jira: true, task: {project: 'OPS', parent: 'OPS-103', points: 1}};
        const body = path.startsWith('/api/me') ? me
          : path.startsWith('/api/rev') ? {rev: state.rev} : path.startsWith('/api/server') ? {investigate: {mode: 'live', enabled: true, stopped: null, spentToday: 3.4, cap: 20}}
          : path.startsWith('/api/investigator/usage') ? USAGE : [];
        return {ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body)};
      };
    },
  });
  await wait(300);
  return {dom, w: dom.window, doc: dom.window.document, errors, gets};
}

const costGets = (gets) => gets.filter((p) => p.startsWith('/api/costs'));

async function theCostsTabSitsNextToHistoryAndLoadsWhenOpened() {
  //given
  const {dom, doc, gets, errors} = await boot();
  const delivery = [...doc.querySelectorAll('#snav a.tab[data-tab]')].map((t) => t.dataset.tab);
  const before = costGets(gets).length;
  const early = doc.getElementById('count-costs').textContent;
  //when
  doc.getElementById('tab-costs').click();
  await wait(100);
  //then
  assert.deepStrictEqual(delivery.slice(delivery.indexOf('acts'), delivery.indexOf('acts') + 3), ['acts', 'costs', 'tools'], 'Costs sits right after History, the Connect group after Costs');
  assert.strictEqual(before, 0, 'nothing is fetched before the tab opens');
  assert.strictEqual(early, '$3.40', 'the count already shows the cap counter from the investigator info before the tab opens');
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=7'], 'seven days by default');
  assert.ok(!doc.getElementById('panel-costs').hidden && doc.getElementById('panel-acts').hidden);
  assert.strictEqual(doc.getElementById('count-costs').textContent, '$3.40', 'the tab count is today\'s spend');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-range button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')]), [['1 d', 'false'], ['7 d', 'true'], ['30 d', 'false']]);
  assert.ok(!doc.getElementById('costs').classList.contains('loading'));
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the Costs tab sits next to History, loads 7 days only when opened and shows today\'s spend on its count');
}

async function theRangeSwitchRefetchesAndRemembersTheChoice() {
  //given
  const {dom, w, doc, gets} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(50);
  //when
  doc.querySelector('#costs-range button[data-days="30"]').click();
  await wait(100);
  const thirty = [w.localStorage.getItem('skopax-costs-days'), doc.querySelectorAll('#costs .ctile .cl')[1].textContent];
  doc.querySelector('#costs-range button[data-days="1"]').click();
  await wait(100);
  //then
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=7', '/api/costs?days=30', '/api/costs?days=1']);
  assert.deepStrictEqual(thirty, ['30', 'Last 30 days']);
  assert.strictEqual(doc.querySelectorAll('#costs .ctile .cl')[1].textContent, 'Today, all sources');
  assert.strictEqual(doc.querySelector('#costs-range button[aria-pressed="true"]').dataset.days, '1');
  dom.window.close();
  //given
  const again = await boot({days: '30', hash: '#t=costs'});
  //then
  assert.deepStrictEqual(costGets(again.gets), ['/api/costs?days=30'], 'the range is remembered in this browser');
  assert.strictEqual(again.doc.querySelector('#costs-range button[aria-pressed="true"]').dataset.days, '30');
  again.dom.window.close();
  console.log('PASS the 1 d / 7 d / 30 d switch refetches and the choice is remembered in this browser');
}

async function aGuestGetsTheReasonAndNoNumbers() {
  //given
  const guest = await boot({costs: 401});
  const other = await boot({costs: 403});
  //when
  guest.doc.getElementById('tab-costs').click();
  other.doc.getElementById('tab-costs').click();
  await wait(100);
  //then
  assert.strictEqual(guest.doc.getElementById('costs').textContent, 'Log in to see costs.');
  assert.strictEqual(other.doc.getElementById('costs').textContent, 'Costs are not open to this account.');
  assert.ok(!guest.doc.querySelector('#costs .ctile') && guest.doc.getElementById('count-costs').textContent === '\u2013', 'no numbers and no count');
  assert.deepStrictEqual(guest.errors.concat(other.errors), []);
  guest.dom.window.close();
  other.dom.window.close();
  console.log('PASS a guest or a non-operator gets the reason instead of numbers');
}

async function aFailedRangeSwitchShowsTheUnavailableNoteInsteadOfTheOldNumbers() {
  //given
  const opts = {};
  const {dom, doc, errors} = await boot(opts);
  doc.getElementById('tab-costs').click();
  await wait(100);
  const before = doc.querySelectorAll('#costs .ctile').length;
  //when
  opts.costs = 500;
  doc.querySelector('#costs-range button[data-days="30"]').click();
  await wait(100);
  //then
  assert.ok(before > 0);
  assert.strictEqual(doc.getElementById('costs').textContent, 'Costs are not available right now.');
  assert.ok(!doc.querySelector('#costs .ctile') && !doc.getElementById('costs').classList.contains('loading'));
  assert.strictEqual(doc.querySelector('#costs-range button[aria-pressed="true"]').dataset.days, '30');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a failed range switch replaces the old numbers with the unavailable note');
}

async function aGuestFollowingACostsLinkLandsOnTheDefaultTab() {
  //given
  const {dom, w, doc} = await boot({guest: true});
  //when
  w.location.hash = '#t=costs';
  await wait(100);
  //then
  assert.ok(doc.getElementById('panel-costs').hidden, 'the Costs panel stays closed');
  assert.ok(!doc.getElementById('panel-anoms').hidden, 'the guest lands on the default tab');
  dom.window.close();
  console.log('PASS a guest following a Costs link lands on the default tab');
}

async function costsAreForOperatorsOnlyAndAGuestNeverSeesTheTab() {
  //given
  const guest = await boot({guest: true});
  const guestLink = await boot({guest: true, hash: '#t=costs'});
  const operator = await boot();
  //then
  const gt = guest.doc.getElementById('tab-costs');
  assert.ok(!gt.hidden, 'a guest still sees the Costs tab');
  assert.strictEqual(gt.getAttribute('aria-disabled'), 'true', 'but disabled');
  assert.strictEqual(gt.title, 'Log in to see costs', 'every login sees costs since the operator role went away; a guest is asked to log in');
  assert.strictEqual(guest.doc.getElementById('count-costs').textContent, '\u2013', 'and no count');
  gt.click();
  gt.dispatchEvent(new guest.dom.window.KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true}));
  await wait(100);
  assert.ok(guest.doc.getElementById('panel-costs').hidden && !guest.doc.getElementById('panel-anoms').hidden, 'a click or Space leaves the panel closed');
  assert.deepStrictEqual(costGets(guest.gets), [], 'and no costs request');
  assert.ok(guestLink.doc.getElementById('panel-costs').hidden && !guestLink.doc.getElementById('tab-costs').hidden, 'a Costs link does not open the panel for a guest');
  assert.deepStrictEqual(costGets(guestLink.gets), []);
  const ot = operator.doc.getElementById('tab-costs');
  assert.ok(!ot.hidden && !ot.hasAttribute('aria-disabled') && ot.title === '', 'an operator sees the tab enabled');
  assert.strictEqual(operator.doc.getElementById('count-costs').textContent, '$3.40');
  assert.deepStrictEqual(guest.errors.concat(guestLink.errors, operator.errors), []);
  guest.dom.window.close();
  guestLink.dom.window.close();
  operator.dom.window.close();
  console.log('PASS costs are for operators only: a guest gets no tab, no count and no request');
}

async function theStripShowsTodayAgainstTheCapAndTheRange() {
  //given
  const {dom, w, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const labels = [...doc.querySelectorAll('#costs .ctile .cl')].map((x) => x.textContent);
  const values = [...doc.querySelectorAll('#costs .ctile .cv')].map((x) => x.textContent);
  const notes = [...doc.querySelectorAll('#costs .ctile .cn')].map((x) => x.textContent);
  const meter = doc.querySelector('#costs .cmeter');
  const calm = [meter.className, meter.firstChild.style.width];
  const body = costsBody(7);
  w.renderCosts(Object.assign({}, body, {today: {day: TODAY, spent: 16, cap: 20}}));
  const warn = doc.querySelector('#costs .cmeter').className;
  w.renderCosts(Object.assign({}, body, {today: {day: TODAY, spent: 21, cap: 20}}));
  const over = [doc.querySelector('#costs .cmeter').className, doc.querySelector('#costs .cmeter').firstChild.style.width];
  //then
  assert.deepStrictEqual(labels, ['Today', 'Last 7 days', 'Avg per Slack request', 'Avg per investigator run', 'Cache hit share']);
  assert.deepStrictEqual(values, ['$3.40 of $20.00 cap', '$2.75', '$0.25', '$1.50', '93 %']);
  assert.deepStrictEqual(notes, ['4 runs \u00b7 6 calls', 'cache reads over all prompt tokens']);
  assert.deepStrictEqual(calm, ['cmeter k-info', '17%'], 'the meter fills to the share of the cap');
  assert.strictEqual(warn, 'cmeter k-warn', 'from 75 % of the cap it turns to warning');
  assert.deepStrictEqual(over, ['cmeter k-crit', '100%'], 'at the cap it is critical and full');
  assert.strictEqual(meter.getAttribute('role'), 'meter');
  dom.window.close();
  console.log('PASS the top strip shows today against the cap as a meter, the range total, the two averages and the cache hit share');
}

async function oneDayIsCutIntoHoursAndThirtyDaysLabelEveryFifthDay() {
  //given
  const day = await boot({days: '1'});
  const month = await boot({days: '30'});
  //when
  day.doc.getElementById('tab-costs').click();
  month.doc.getElementById('tab-costs').click();
  await wait(100);
  const hourCols = [...day.doc.querySelectorAll('#costs-spend .ccol')];
  //then
  assert.strictEqual(day.doc.querySelector('#costs-spend h3').textContent, 'Spend per hour, today');
  assert.strictEqual(hourCols.length, 24);
  assert.deepStrictEqual([...day.doc.querySelectorAll('#costs-spend .cx span')].slice(0, 7).map((s) => s.textContent), ['00:00', '', '', '', '', '', '06:00'], 'every sixth hour is labelled');
  assert.strictEqual(hourCols[23].title, '23:00 \u00b7 $2.10 \u00b7 Investigator runs $1.50 \u00b7 Assessments $0.60');
  assert.strictEqual(month.doc.querySelector('#costs-spend h3').textContent, 'Spend per day');
  assert.strictEqual(month.doc.querySelectorAll('#costs-spend .ccol').length, 30);
  assert.deepStrictEqual([...month.doc.querySelectorAll('#costs-spend .cx span')].slice(0, 8).map((s) => s.textContent), ['25 Sep', '', '', '', '', '', '', '2 Oct'], 'every seventh day is labelled, day and English month');
  day.dom.window.close();
  month.dom.window.close();
  console.log('PASS one day is cut into 24 local hours with every sixth hour labelled, thirty days label every seventh day');
}

async function spendPerDayStacksEverySourceWithALegendTooltipsAndATable() {
  //given
  const {dom, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const cols = [...doc.querySelectorAll('#costs-spend .ccol')];
  const last = cols[6];
  //then
  assert.strictEqual(cols.length, 7);
  assert.deepStrictEqual([...last.children].map((b) => b.className), ['s-pod', 's-assess'], 'sources stack in their fixed order, the first on the baseline');
  assert.deepStrictEqual([...last.children].map((b) => b.style.height), ['50%', '20%'], 'heights follow the axis top of $3');
  assert.strictEqual(last.title, '24 Oct \u00b7 $2.10 \u00b7 Investigator runs $1.50 \u00b7 Assessments $0.60');
  assert.strictEqual(cols[5].title, '23 Oct \u00b7 $0.25 \u00b7 Slack requests $0.25 \u00b7 Gate $0.0003', 'a sub-cent gate cost keeps four decimals');
  assert.strictEqual(last.getAttribute('tabindex'), null, 'no tab stops inside the chart: the table view serves keyboard users');
  assert.strictEqual(doc.querySelector('#costs-spend .cchart').getAttribute('aria-label'), 'Spend per day, 7 days by source, $2.75');
  assert.strictEqual(doc.querySelector('#costs-hit .cchart').getAttribute('aria-label'), 'Cache hit share per day, 7 days by source');
  assert.strictEqual(doc.querySelector('#costs-writes .cchart').getAttribute('aria-label'), 'Cache-write spend per day, 7 days by source, $0.50');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-spend .clegend span')].map((s) => [s.textContent, s.querySelector('.sw').className]),
    [['Investigator runs', 'sw s-pod'], ['Page requests', 'sw s-page'], ['Slack requests', 'sw s-slack'], ['Chat', 'sw s-chat'], ['Assessments', 'sw s-assess'], ['Gate', 'sw s-gate'], ['Small talk', 'sw s-smalltalk'], ['Page scan', 'sw s-pagescan'], ['Self-review', 'sw s-selfreview'], ['Thread summary', 'sw s-threadsummary'], ['MCP', 'sw s-mcp'], ['Guard', 'sw s-guard']], 'the legend always lists all twelve sources in slot order');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-spend .cy span')].map((s) => s.textContent), ['$0.00', '$1.00', '$2.00', '$3.00']);
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-spend .cx span')].map((s) => s.textContent), ['18 Oct', '', '20 Oct', '', '22 Oct', '', '24 Oct'], 'seven days label every second one');
  const rows = [...doc.querySelectorAll('#costs-spend .ctable tbody tr')];
  assert.strictEqual(rows.length, 7);
  assert.deepStrictEqual(cells(rows[6]), ['24 Oct', '$1.50', '$0.00', '$0.00', '$0.00', '$0.60', '$0.00', '$0.00', '$0.00', '$0.00', '$0.00', '$0.00', '$0.00'], 'the table view carries every value, Guard last');
  dom.window.close();
  console.log('PASS spend per day stacks the twelve sources in fixed colours with a legend, an axis, per-column tooltips and a table view');
}

async function advisorSpendIsItsOwnLineUnderItsUseAndRunsCountTheCalls() {
  //given
  const {dom, doc, errors} = await boot({hash: '#t=costs'});
  await wait(200);

  //when
  const line = doc.querySelector('.csrc tr.csrc-advisor[data-advisor="pod"]'), pod = doc.querySelector('.csrc tr[data-source="pod"]');
  const lines = [...doc.querySelectorAll('.csrc tr.csrc-advisor')].map((r) => r.dataset.advisor);
  const run = doc.querySelector('.cruns tr[data-run="r1"]'), other = doc.querySelector('.cruns tr[data-run="r2"]');

  //then
  assert.deepStrictEqual(lines, ['pod'], 'only a source with advisor spend gets the line');
  assert.strictEqual(pod.nextElementSibling, line, 'the line sits right under its use');
  assert.deepStrictEqual(cells(line).slice(0, 4), ['advisor', '2', '1', '$0.20 est.'], 'label, calls, runs and spend, with the estimate marked');
  assert.strictEqual(cells(line)[cells(line).length - 1], 'opus-5-5', 'with the advisor model from the served list');
  assert.strictEqual(line.querySelector('.cest').textContent, 'est.', 'estimated advisor spend says so');
  assert.strictEqual(cells(pod)[3], '$1.50', 'the use total is the server total, which already includes the advisor, so it is not added again');
  assert.strictEqual(doc.querySelectorAll('#costs-strip, .cstrip')[0].querySelectorAll('.cv')[1].textContent, '$2.75', 'the range total is the server total, not the total plus the advisor');
  assert.strictEqual(run.querySelector('.csplit').closest('tr').lastElementChild.textContent, '$1.50', 'a run total is the server total');
  assert.strictEqual(run.querySelector('.cmodel .cadv').title, 'opus-5-5', 'the advisor model of the run is in the tooltip');
  assert.ok(run.querySelector('.cmodel').textContent.indexOf('advisor 2') >= 0, 'a run shows how many times it consulted');
  assert.ok(other.querySelector('.cmodel').textContent.indexOf('advisor') < 0, 'a run without advisor calls shows nothing');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS advisor spend is its own line under its use with the advisor model, and a run shows its consultations');
}

async function theBySourceTableShowsSplitHitShareAverageAndModels() {
  //given
  const {dom, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const rows = [...doc.querySelectorAll('#costs-sources tbody tr:not(.csrc-advisor)')];
  //then
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-sources thead th')].map((th) => th.textContent),
    ['Source', 'Calls', 'Runs', 'Total', 'Cache read', 'Input', 'Cache write', 'Cache write, long', 'Output', 'Web search', 'Cache hit', 'Avg / run', 'Models']);
  assert.deepStrictEqual(rows.map((r) => r.dataset.source), SOURCES);
  assert.deepStrictEqual(cells(rows[0]), ['Investigator runs', '2', '1', '$1.50', '$0.60', '$0.20', '$0.30', '$0.00', '$0.40', '$0.00', '95 %', '$1.50', 'opus-5-5 2']);
  assert.deepStrictEqual(cells(rows[2]).slice(7), ['$0.20', '$0.00', '$0.00', '0 %', '$0.25', 'sonnet-5-5 1']);
  assert.deepStrictEqual(cells(rows[3]).slice(10), ['\u2013', '$0.60', 'opus-5-5 1'], 'no prompt tokens, no hit share');
  assert.deepStrictEqual(cells(rows[4]).slice(1, 4).concat(cells(rows[4]).slice(11)), ['1', '0', '$0.0003', '\u2013', 'haiku-5-5 1'], 'the gate has calls but no runs');
  assert.deepStrictEqual(cells(rows[5]).slice(0, 4), ['Small talk', '0', '0', '$0.00'], 'small talk has its own row, with calls but never runs');
  assert.strictEqual(rows[0].querySelector('.sw').className, 'sw s-pod', 'each source keeps its chart colour in the table');
  dom.window.close();
  console.log('PASS the by-source table shows calls, runs, the five-part split, cache hit share, average per run and the model mix');
}

async function cacheEfficiencyIsTwoChartsAHitShareLineAndWriteBars() {
  //given
  const {dom, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const lines = [...doc.querySelectorAll('#costs-hit polyline')];
  const dots = [...doc.querySelectorAll('#costs-hit .cdot')];
  const hits = [...doc.querySelectorAll('#costs-hit .ccol')];
  const writes = [...doc.querySelectorAll('#costs-writes .ccol')];
  //then
  assert.deepStrictEqual(lines.map((l) => l.getAttribute('class')), ['ln s-pod', 'ln s-pod', 'ln s-slack'], 'a day without prompt tokens breaks the line');
  assert.strictEqual(lines[0].getAttribute('points'), '50.00,60.00 64.29,50.00');
  assert.strictEqual(lines[0].getAttribute('vector-effect'), 'non-scaling-stroke', 'the 2 px line stays 2 px at any width');
  assert.deepStrictEqual(dots.map((d) => [d.className, d.style.left, d.style.bottom]), [['cdot s-pod', '50%', '40%'], ['cdot s-pod', '64.29%', '50%'], ['cdot s-pod', '92.86%', '95%'], ['cdot s-slack', '78.57%', '0%']]);
  assert.strictEqual(hits[6].title, '24 Oct \u00b7 Investigator runs 95 % \u00b7 Page requests \u2013 \u00b7 Slack requests \u2013 \u00b7 Chat \u2013 \u00b7 Assessments \u2013 \u00b7 MCP \u2013', 'one tooltip lists every source at that day');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-hit .cy span')].map((s) => s.textContent), ['0 %', '50 %', '100 %']);
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-hit .clegend span')].map((s) => s.textContent), ['Investigator runs', 'Page requests', 'Slack requests', 'Chat', 'Assessments', 'MCP'], 'the gate and small talk are not cached and not drawn');
  assert.deepStrictEqual([writes[5], writes[6]].map((c) => [...c.children].map((b) => b.className)), [['s-slack'], ['s-pod']]);
  assert.ok(!doc.querySelector('#costs-hit .ccol > b') && !doc.querySelector('#costs-writes polyline'), 'one measure per chart: no dual axis');
  assert.match(doc.getElementById('costs').textContent, /The gate and small talk are not cached, so they are left out of the two cache charts\./);
  dom.window.close();
  console.log('PASS cache efficiency is two charts: a hit-share line per source that breaks on empty days, and cache-write spend bars');
}

async function topCardsAndTopAskersSitSideBySide() {
  //given
  const {dom, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const cards = [...doc.querySelectorAll('#costs-cards tbody tr')];
  const people = [...doc.querySelectorAll('#costs-people tbody tr')];
  //then
  assert.ok(doc.querySelector('.cpair #costs-cards') && doc.querySelector('#costs-cards').parentElement === doc.querySelector('#costs-people').parentElement, 'the two tables share one row');
  assert.deepStrictEqual(cards.map(cells), [['checkout-service / ERROR pattern', '3', '$1.95'], ['cloudflare/CDN/Cache', '1', '$0.20']]);
  assert.strictEqual(cards[0].querySelector('a').getAttribute('href'), '#a=log%7Ccheckout-service%7CERROR%7Cboom', 'a card opens on the Anomalies tab');
  assert.deepStrictEqual(people.map(cells), [['dora.lane', '1', '1', '$0.40'], ['adam.baker@example.com', '1', '2', '$0.25'], ['API calls', '1', '1', '$0.33']], 'the service token reads API calls');
  dom.window.close();
  console.log('PASS top cards and top askers sit side by side, and a card links to itself');
}

async function cardsInBothTablesShowTheirReadableNameLinkToTheCardAndMuteTheGoneOnes() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  const GONE = 'log|old-service|WARN|gone';
  body.runs = [
    Object.assign({}, body.runs[0], {id: 'm1', what: KEY + ', ' + GONE, keys: [KEY, GONE]}),
    Object.assign({}, body.runs[2], {id: 'm2', source: 'page', what: 'Why did it go up?', keys: [KEY]}),
    Object.assign({}, body.runs[1], {id: 'm3', what: '2 deploys, 1 flagged', keys: []})];
  body.topCards = [{key: KEY, runs: 1, usd: 1}, {key: GONE, runs: 1, usd: 0.5}];
  //when
  w.renderCosts(body);
  const top = [...doc.querySelectorAll('#costs-cards tbody td.ckey a')];
  const runs = [...doc.querySelectorAll('#costs-runs tbody tr')];
  const pair = [...runs[0].querySelectorAll('.cwhat a')];
  //then
  assert.deepStrictEqual(top.map((a) => [a.textContent, a.title, a.getAttribute('href'), a.classList.contains('muted')]),
    [['checkout-service / ERROR pattern', KEY, '#a=log%7Ccheckout-service%7CERROR%7Cboom', false], ['old-service / WARN', GONE, '#a=log%7Cold-service%7CWARN%7Cgone', true]], 'name from the card or the key, key as tooltip, gone cards muted but linked');
  assert.deepStrictEqual(pair.map((a) => [a.textContent, a.title, a.getAttribute('href'), a.classList.contains('muted')]),
    [['checkout-service / ERROR pattern', KEY, '#a=log%7Ccheckout-service%7CERROR%7Cboom', false], ['old-service / WARN', GONE, '#a=log%7Cold-service%7CWARN%7Cgone', true]], 'a run with two cards lists two links');
  assert.strictEqual(runs[0].querySelector('.cwhat').textContent, 'checkout-service / ERROR pattern, old-service / WARN', 'comma-separated');
  assert.strictEqual(runs[1].querySelector('.cwhat').textContent, 'Why did it go up?', 'an ask keeps its text');
  assert.strictEqual(runs[1].querySelectorAll('.cwhat a').length, 0);
  assert.strictEqual(runs[2].querySelector('.cwhat').textContent, '2 deploys, 1 flagged', 'a report summary keeps its text');
  assert.strictEqual(runs[2].querySelectorAll('.cwhat a').length, 0);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS cards in Top cards and Runs show svc / signal with the key as tooltip, link to the card and mute the gone ones');
}

async function clickingACardLinkInCostsOpensTheAnomaliesTabOnThatCardRinged() {
  //given
  const {dom, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  doc.querySelector('#costs-cards tbody td.ckey a').click();
  await wait(150);
  const card = doc.querySelector('#anoms article.inc[data-key="' + KEY + '"]');
  //then
  assert.ok(doc.getElementById('panel-costs').hidden && !doc.getElementById('panel-anoms').hidden, 'the Anomalies tab is shown');
  assert.ok(card && card.classList.contains('linked'), 'the card is ringed');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  //given
  const second = await boot();
  second.doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  second.doc.querySelector('#costs-runs tbody tr .cwhat a').click();
  await wait(150);
  //then
  assert.ok(!second.doc.getElementById('panel-anoms').hidden && second.doc.querySelector('#anoms article.inc.linked'), 'a run row link does the same');
  second.dom.window.close();
  console.log('PASS clicking a card link in Costs shows the Anomalies tab with that card ringed');
}

async function everyChartColourIsDefinedForLightAndBothDarkScopes() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const all = ['pod', 'page', 'slack', 'chat', 'assess', 'gate', 'smalltalk', 'pagescan', 'selfreview', 'mcp', 'guard'];
  const categories = ['injection', 'harmful', 'leak', 'contradicted', 'other', 'declined'];
  const tokens = all.map((s) => '--s-' + s).concat(PARTS.map((p) => '--p-' + p), categories.map((c) => '--g-' + c));
  //when
  const counts = tokens.map((t) => (css.match(new RegExp(t + ':', 'g')) || []).length);
  const pod = (css.match(/--s-pod: (#[0-9a-f]{6})/g) || []).map((m) => m.slice(-7));
  //then
  assert.deepStrictEqual(counts, tokens.map(() => 3), 'each colour is set in :root, the dark media query and [data-theme="dark"]');
  assert.deepStrictEqual(pod, ['#2a78d6', '#3987e5', '#3987e5'], 'dark mode has its own validated steps');
  assert.deepStrictEqual(all.filter((s) => !css.includes('.s-' + s + ' { --v: var(--s-' + s + '); }')), [], 'every source the server sends has a class that sets its chart colour, Chat and Self-review included');
  assert.deepStrictEqual(categories.filter((c) => !css.includes('.g-' + c + ' { --v: var(--g-' + c + '); }')), [], 'every guard category has a class that sets its chart colour');
  const lum = (h) => { const c = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4))); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
  const light = (s) => css.match(new RegExp('--s-' + s + ': (#[0-9a-f]{6})'))[1];
  assert.ok(['slack', 'assess'].every((s) => 1.05 / (lum(light(s)) + 0.05) >= 3), 'the thin line sources reach 3:1 on the light surface');
  console.log('PASS every chart colour has a light value and the same dark value under the media query and the theme switch');
}

async function theStoredModelAuthorsShowAProviderNeutralName() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  body.topAskers = [{by: 'Claude (self-review)', runs: 1, calls: 1, usd: 0.1}, {by: 'Claude', runs: 1, calls: 1, usd: 0.1}];

  //when
  w.renderCosts(body);
  const shown = [...doc.querySelectorAll('#costs-people tbody tr')].map((r) => r.querySelector('td').textContent);

  //then
  assert.deepStrictEqual(shown, ['AI (self-review)', 'the investigator']);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the stored model authors show a provider-neutral name');
}

async function hostileTextIsRenderedAsTextAndEmptyOrZeroDataNeverProducesNaN() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const evil = '<img src=x onerror="window.pwned=1">&"';
  const body = costsBody(7);
  body.topCards = [{key: evil, runs: 1, usd: 0.1}];
  body.topAskers = [{by: evil, runs: 1, calls: 1, usd: 0.1}];
  body.sources[0].models = {[evil]: 1};
  const bad = () => [...doc.querySelectorAll('#costs [style], #costs svg *')].filter((e) => /NaN|Infinity|undefined/.test((e.getAttribute('style') || '') + (e.getAttribute('points') || '') + e.outerHTML)).length;
  //when
  w.renderCosts(body);
  const injected = doc.querySelectorAll('#costs img').length;
  const cardText = doc.querySelector('#costs-cards .ckey').textContent;
  const askerText = doc.querySelector('#costs-people tbody td').textContent;
  const modelText = doc.querySelector('#costs-sources .cmodels').textContent;
  const empty = Object.assign({}, costsBody(7), {perBucket: [], cache: [], topCards: [], topAskers: []});
  w.renderCosts(empty);
  const emptyBad = bad();
  const emptyCols = doc.querySelectorAll('#costs .ccol').length;
  const zero = Object.assign({}, costsBody(7));
  zero.perBucket = [Object.assign({t: '2026-10-24', total: 0}, {pod: 0, page: 0, slack: 0, assess: 0, gate: 0, smalltalk: 0})];
  zero.cache = [{t: '2026-10-24', hit: {pod: null, page: null, slack: null, assess: null, gate: null, smalltalk: null}, writeUsd: {pod: 0, page: 0, slack: 0, assess: 0, gate: 0, smalltalk: 0}}];
  w.renderCosts(zero);
  const zeroBad = bad();
  const zeroCols = doc.querySelectorAll('#costs-spend .ccol').length;
  //then
  assert.strictEqual(injected, 0, 'no element is injected');
  assert.strictEqual(w.pwned, undefined);
  assert.deepStrictEqual([cardText, askerText, modelText.includes(evil)], [evil, evil, true], 'hostile strings are shown as text');
  assert.strictEqual(emptyBad, 0);
  assert.strictEqual(emptyCols, 0, 'no rows, no columns');
  assert.strictEqual(zeroBad, 0, 'one all-zero bucket draws without NaN or Infinity');
  assert.strictEqual(zeroCols, 1);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS hostile card, asker and model strings render as text, and empty or all-zero data draws no NaN');
}

async function theRunListShowsTheSplitBarAndLinksTheFullRunRecord() {
  //given
  const {dom, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  //when
  const rows = [...doc.querySelectorAll('#costs-runs tbody tr')];
  const link = rows[0].querySelector('a.run-link');
  const split = rows[0].querySelector('.csplit');
  //then
  assert.deepStrictEqual(rows.map((r) => r.dataset.run), ['r1', 'r4', 'r2']);
  assert.deepStrictEqual(cells(rows[0]).slice(1), ['Investigator runs', 'Investigator', 'checkout-service / ERROR pattern', 'opus-5-5 \u00b7 medium \u00b7 advisor 2', '2', '95 s', '', '$1.50']);
  assert.deepStrictEqual([link.getAttribute('href'), link.getAttribute('target'), link.getAttribute('rel')], ['/api/investigations/r1', '_blank', 'noopener'], 'the time opens the full run record');
  assert.deepStrictEqual([...split.children].map((b) => [b.className, b.style.width]), [['p-cacheRead', '40%'], ['p-input', '13.3%'], ['p-cacheWrite5m', '20%'], ['p-output', '26.7%']]);
  assert.strictEqual(split.title, 'Cache read $0.60 \u00b7 Input $0.20 \u00b7 Cache write $0.30 \u00b7 Cache write, long $0.00 \u00b7 Output $0.40 \u00b7 Web search $0.00');
  assert.deepStrictEqual(cells(rows[1]).slice(1, 2), ['Assessments failed'], 'a run that did not finish says so');
  assert.deepStrictEqual(cells(rows[2]).slice(5, 7), ['\u2013', '\u2013'], 'an expired run record leaves tools and duration empty');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-runs .clegend span')].map((s) => [s.textContent, s.querySelector('.sw').className]),
    [['Cache read', 'sw p-cacheRead'], ['Input', 'sw p-input'], ['Cache write', 'sw p-cacheWrite5m'], ['Cache write, long', 'sw p-cacheWrite1h'], ['Output', 'sw p-output'], ['Web search', 'sw p-webSearch']], 'the split legend runs from the cheapest token to the dearest, then the search fee');
  dom.window.close();
  console.log('PASS the run list shows source, who, card or question, model, tools, duration, a $-split bar and the total, and links the full run record');
}

async function aRunLinkOpensTheRecordInTheJsonViewerAndCostsStays() {
  //given
  const RECORD = {id: 'r1', usage: {input_tokens: 10}, calls: []};
  const {dom, w, doc, gets, errors} = await boot({records: {r1: RECORD}});
  doc.getElementById('tab-costs').click();
  await wait(100);
  const link = () => doc.querySelector('#costs-runs tr[data-run="r1"] a.run-link');
  const wrap = doc.getElementById('json-wrap');
  const where = w.location.href;
  //when
  const notPrevented = link().dispatchEvent(new w.MouseEvent('click', {bubbles: true, cancelable: true, button: 0}));
  await wait(50);
  const shown = [!wrap.hidden, doc.getElementById('json-title').textContent, doc.getElementById('json-body').textContent];
  doc.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  //then
  assert.strictEqual(notPrevented, false, 'the click stays in the page');
  assert.deepStrictEqual(shown, [true, 'Run record', JSON.stringify(RECORD, null, 2)]);
  assert.ok(gets.includes('/api/investigations/r1'));
  assert.ok(wrap.hidden && !doc.getElementById('panel-costs').hidden, 'Esc closes the viewer and Costs is still open');
  assert.strictEqual(doc.activeElement, link(), 'focus goes back to the run time');
  assert.strictEqual(w.location.href, where, 'the address stays on #t=costs');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a run link opens its record in the JSON viewer (Close / Esc, Open raw) and the Costs tab stays where it was');
}

async function historyUsageIsOneLineThatOpensCosts() {
  //given
  const {dom, doc, gets} = await boot();
  doc.getElementById('tab-acts').click();
  await wait(50);
  const line = doc.querySelector('#pod-ctl .pod-usage');
  //when
  line.querySelector('a').click();
  await wait(100);
  //then
  assert.strictEqual(line.textContent, 'Usage \u00b7 7 d \u00b7 4 runs \u00b7 $2.00 \u00b7 cache 79 % \u00b7 Open Costs \u203a');
  assert.strictEqual(line.querySelector('a').getAttribute('href'), '#t=costs');
  assert.ok(!doc.getElementById('panel-costs').hidden, 'Open Costs \u203a switches to the Costs tab');
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=7']);
  dom.window.close();
  console.log('PASS History keeps one usage line whose Open Costs \u203a link opens the Costs tab');
}

async function theSplitBarScalesFromThePartsAndAnIdThatNeedsEncodingStillLinks() {
  //given
  const {dom, w, doc} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  body.runs = [
    Object.assign({}, body.runs[0], {id: 'a/b', usd: Object.assign(money({cacheRead: 0.6, output: 0.2}), {total: 1})}),
    Object.assign({}, body.runs[0], {id: 'z', usd: Object.assign(money({}), {total: 0})})];
  //when
  w.renderCosts(body);
  const rows = [...doc.querySelectorAll('#costs-runs tbody tr')];
  const widths = [...rows[0].querySelectorAll('.csplit > b')].map((b) => b.style.width);
  //then
  assert.deepStrictEqual(widths, ['75%', '25%'], 'the bar fills from the parts, not from the stored total');
  assert.strictEqual(rows[0].querySelector('a.run-link').getAttribute('href'), '/api/investigations/a%2Fb', 'the id is encoded');
  assert.strictEqual(rows[0].children[8].textContent, '$1.00', 'the number stays the run total');
  assert.strictEqual(rows[1].querySelectorAll('.csplit > b').length, 0, 'all parts zero draws an empty bar');
  assert.ok(!/NaN|Infinity/.test(rows[1].outerHTML));
  dom.window.close();
  console.log('PASS the split bar scales from the parts, an all-zero run draws an empty bar and a run id is encoded in its link');
}

async function theUsageLineFollowsWhoLooksAndWhetherUsageIsThere() {
  //given
  const guest = await boot({guest: true});
  const signed = await boot({});
  const bare = await boot({noUsage: true});
  const bareGuest = await boot({guest: true, noUsage: true});
  //when
  const lines = [guest, signed, bare, bareGuest].map((b) => b.doc.querySelector('#pod-ctl .pod-usage'));
  //then
  assert.strictEqual(lines[0], null, 'a signed-out reader sees no usage spend and no link to a tab they do not have');
  assert.strictEqual(lines[1].textContent, 'Usage \u00b7 7 d \u00b7 4 runs \u00b7 $2.00 \u00b7 cache 79 % \u00b7 Open Costs \u203a', 'a signed-in reader sees the usage text and the link');
  assert.strictEqual(lines[2].textContent, 'Open Costs \u203a', 'an operator without usage numbers still gets the link');
  assert.strictEqual(lines[3], null, 'a guest without usage numbers gets no line');
  [guest, signed, bare, bareGuest].forEach((b) => b.dom.window.close());
  console.log('PASS the usage line shows the spend and the link to signed-in readers only, and nothing when there is neither');
}

async function accessResolvingBeforeTheInvestigationsDoesNotRenderAnEmptyHistory() {
  //given
  let release;
  const hold = new Promise((r) => { release = r; });
  const {dom, doc} = await boot({hold});
  //when
  const before = [doc.getElementById('pod-ctl').textContent, doc.getElementById('pod-list').textContent, doc.querySelectorAll('#pod-ctl .costs-link').length];
  release();
  await wait(100);
  //then
  assert.deepStrictEqual(before, ['', 'Loading investigations\u2026', 0], 'the loading note stays: no "not set up" and no "No investigations yet." while the data is still on its way');
  assert.strictEqual(doc.querySelectorAll('#pod-ctl .costs-link').length, 1, 'the link appears once the data is in');
  assert.strictEqual(doc.querySelectorAll('#pod-ctl .pod-usage').length, 1);
  dom.window.close();
  console.log('PASS operator access arriving before the investigations never renders an empty History');
}

async function theGuardLineCountsItsObjectionsPerCategory() {
  //given
  const noted = await boot({hash: '#t=costs', guard: 'noted', objections: []});
  const clean = await boot({hash: '#t=costs', guard: true, objections: []});
  await wait(200);

  //when
  const line = (b) => b.doc.querySelector('.csrc tr.csrc-guard');

  //then
  assert.deepStrictEqual(cells(line(noted)), ['objections', 'injection 1 \u00b7 contradicted 2'], 'the Guard line counts its objections per category, in a fixed order, and drops unknown ones');
  assert.strictEqual(line(noted).previousElementSibling.dataset.source, 'guard', 'right under the Guard line');
  assert.strictEqual(line(clean), null, 'no objections, no line');
  assert.deepStrictEqual(noted.errors.concat(clean.errors), []);
  noted.dom.window.close();
  clean.dom.window.close();
  console.log('PASS the Guard line on Costs counts the guard objections per category');
}

async function aNonAdminGetsNoGuardObjectionCountsAtAll() {
  //given
  const {dom, doc, errors} = await boot({hash: '#t=costs', guard: 'noted'});
  await wait(200);

  //then
  assert.ok(doc.querySelector('.csrc tr[data-source="guard"]'), 'the Guard source line is still there');
  assert.strictEqual(doc.querySelector('.csrc tr.csrc-guard'), null, 'but no objections line without the categories');
  assert.strictEqual(doc.getElementById('costs-guard'), null, 'and no chart');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a non-admin gets no guard objection counts on Costs');
}

async function theGuardIsItsOwnSourceAndTheCapNoteSaysAnswersAreHeld() {
  //given
  const on = await boot({hash: '#t=costs', guard: true});
  const off = await boot({hash: '#t=costs'});
  await wait(200);

  //when
  const row = on.doc.querySelector('.csrc tr[data-source="guard"]');
  const legend = (b, sec) => [...b.doc.querySelectorAll('#' + sec + ' .clegend span')].map((x) => x.textContent);
  const note = (b) => b.doc.querySelector('#costs .ccap-note');

  //then
  assert.deepStrictEqual(cells(row).slice(0, 4), ['Guard', '3', '2', '$0.06'], 'the guard is its own source line: calls, guarded runs and spend');
  assert.strictEqual(cells(row)[cells(row).length - 2], '$0.03', 'the average is per guarded run');
  assert.ok(row.querySelector('i.sw.s-guard'), 'with its own colour');
  assert.ok(legend(on, 'costs-spend').indexOf('Guard') >= 0, 'the spend chart lists it');
  assert.ok(legend(on, 'costs-hit').indexOf('Guard') < 0 && legend(on, 'costs-writes').indexOf('Guard') < 0, 'the guard is not cached, so the cache charts leave it out');
  assert.ok(on.doc.querySelector('#costs-spend .ccol:last-child b.s-guard'), 'the guard spend stacks on its day');
  assert.strictEqual(note(on).textContent, 'With the guard on, questions are refused and answers will be held once the cap is reached.');
  assert.ok(note(on).closest('.ctoday'), 'the note sits with today against the cap');
  assert.strictEqual(note(off), null, 'without the guard there is no note');
  assert.deepStrictEqual(on.errors.concat(off.errors), []);
  on.dom.window.close();
  off.dom.window.close();
  console.log('PASS the guard is its own Costs source with guarded runs, out of the cache charts, and the cap note says answers will be held');
}

function objectionRun(id, objections, extra) {
  return Object.assign({id, at: iso(45), source: 'pod', by: 'pod', trigger: 'cards', outcome: 'done', what: KEY, keys: [KEY], model: 'claude-opus-5-5', effort: 'medium', calls: 1, toolCalls: 1, seconds: 20,
    usd: money({input: 0.1}), cacheHit: 0, objections}, extra || {});
}

async function anAdminClicksAnObjectionToSeeOnlyThoseRuns() {
  //given
  const runs = [objectionRun('o1', {contradicted: 2}), objectionRun('o2', {contradicted: 1, injection: 1}, {source: 'chat', trigger: 'chat', what: 'Chat message (private)', keys: []}), objectionRun('o3', {injection: 1})];
  const admin = await boot({hash: '#t=costs', guard: 'noted', objections: runs});
  const other = await boot({hash: '#t=costs', guard: 'noted'});
  await wait(200);
  const doc = admin.doc;
  const ids = () => [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const btn = (c) => doc.querySelector('.csrc-guard .cobj[data-filter="objection"][data-value="' + c + '"]');
  const all = ids();

  //when
  btn('contradicted').click();
  await wait(20);
  const picked = ids(), head = doc.querySelector('#costs-runs h3').textContent, pressed = btn('contradicted').getAttribute('aria-pressed');
  const tags = [...doc.querySelectorAll('#costs-runs .cobj-n')].map((t) => t.textContent), focused = doc.activeElement && doc.activeElement.className;
  btn('injection').click();
  await wait(20);
  const second = ids(), one = doc.querySelector('#costs-runs h3').textContent;
  doc.querySelector('#costs-runs .cobj-all').click();
  await wait(20);

  //then
  assert.deepStrictEqual([...doc.querySelectorAll('.csrc-guard .cobj')].map((b) => b.textContent), ['injection 1', 'contradicted 2'], 'each objection count is a button');
  assert.deepStrictEqual(picked, ['o1', 'o2'], 'only the runs that got this objection');
  assert.strictEqual(head.trim(), '2 runs with this objection: contradicted Show all runs Download CSV', 'the heading counts runs in words, so it is not read as a second objection count');
  assert.strictEqual(pressed, 'true');
  assert.deepStrictEqual(tags, ['contradicted 2', 'contradicted 1'], 'each run says how many times it got it');
  assert.ok(/cobj-all/.test(focused), 'focus moves to the way back');
  assert.deepStrictEqual(second, ['o2', 'o3'], 'another objection switches the list');
  assert.strictEqual(one.trim(), '2 runs with this objection: injection Show all runs Download CSV');
  assert.deepStrictEqual(ids(), all, 'Show all runs brings the normal list back');
  assert.strictEqual(doc.activeElement, btn('injection'), 'and focus returns to the objection');
  assert.strictEqual(other.doc.querySelectorAll('.csrc-guard .cobj').length, 0, 'a non-admin gets no objection buttons');
  assert.strictEqual(other.doc.querySelector('.csrc tr.csrc-guard'), null, 'and no objection counts either');
  assert.deepStrictEqual(admin.errors.concat(other.errors), []);
  admin.dom.window.close();
  other.dom.window.close();
  console.log('PASS an admin clicks an objection on Costs to list only the runs that got it');
}

async function sourceAndPersonCountsFilterTheRunList() {
  //given
  const {dom, w, doc, errors} = await boot({hash: '#t=costs'});
  await wait(200);
  const ids = () => [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const head = () => doc.querySelector('#costs-runs h3').textContent.trim();
  const src = (s) => doc.querySelector('.csrc tr[data-source="' + s + '"] .cobj[data-filter="source"]');
  const who = (b) => doc.querySelector('#costs-people .cobj[data-filter="by"][data-value="' + b + '"]');
  const all = ids();
  const plain = [src('page'), src('gate'), who('dora.lane'), who('token')];

  //when
  src('pod').click();
  await wait(20);
  const pod = [ids(), head(), src('pod').getAttribute('aria-pressed'), doc.activeElement && doc.activeElement.className];
  who('adam.baker@example.com').click();
  await wait(20);
  const adam = [ids(), head(), src('pod').getAttribute('aria-pressed'), who('adam.baker@example.com').getAttribute('aria-pressed')];
  who('adam.baker@example.com').click();
  await wait(20);
  const cleared = ids();
  src('slack').click();
  const body = costsBody(7);
  body.runs = body.runs.filter((r) => r.source !== 'slack');
  w.renderCosts(body);
  const gone = [ids(), head()];
  const many = costsBody(7);
  many.runs = Array.from({length: 100}, (_, n) => Object.assign({}, many.runs[n % 3], {id: 'm' + n}));
  w.renderCosts(many);
  doc.querySelector('.csrc tr[data-source="assess"] .cobj').click();
  await wait(20);
  const capped = doc.querySelector('#costs-runs .ccapped');

  //then
  assert.deepStrictEqual(plain, [null, null, null, null], 'a count with no run in the list stays plain text');
  assert.deepStrictEqual(pod, [['r1'], '1 run from this source: Investigator runs Show all runs Download CSV', 'true', 'btn sec small cobj-all'], 'a source run count lists only that source');
  assert.deepStrictEqual(adam, [['r2'], '1 run by this person: adam.baker@example.com Show all runs Download CSV', 'false', 'true'], 'a person lists only their runs and replaces the source filter');
  assert.deepStrictEqual(cleared, all, 'clicking the active one again shows all runs');
  assert.deepStrictEqual(gone, [['r1', 'r4'], 'Runs 2 Download CSV'], 'a new range without that source drops the filter');
  assert.ok(capped && capped.textContent === 'Only the newest 100 runs are listed. Download CSV has every run in the range.', 'a full list says it is capped');
  assert.strictEqual(head(), '33 runs from this source: Assessments Show all runs Download CSV');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the source run counts and the top askers filter the Costs run list');
}

async function oneRunWithAnObjectionIsCountedInTheSingular() {
  //given
  const {dom, doc, errors} = await boot({hash: '#t=costs', guard: 'noted', objections: [objectionRun('o9', {injection: 1})]});
  await wait(200);

  //when
  doc.querySelector('.csrc-guard .cobj[data-value="injection"]').click();
  await wait(20);

  //then
  assert.strictEqual(doc.querySelector('#costs-runs h3').textContent.trim(), '1 run with this objection: injection Show all runs Download CSV');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS one run with an objection is counted in the singular');
}

async function aFullListDownloadsEveryRunInTheRangeNotJustTheListedOnes() {
  //given
  const base = costsBody(7).runs;
  const every = Array.from({length: 150}, (_, n) => Object.assign({}, base[n % 3], {id: 'e' + n}));
  const ok = await boot({hash: '#t=costs', allRuns: every});
  const down = await boot({hash: '#t=costs'});
  await wait(200);
  const saved = [];
  [ok, down].forEach((b) => {
    b.w.URL.createObjectURL = (blob) => { saved.push({blob, of: b}); return 'blob:costs'; };
    b.w.URL.revokeObjectURL = () => {};
    b.w.HTMLAnchorElement.prototype.click = function () {};
    const listed = costsBody(7);
    listed.runs = every.slice(0, 100);
    b.w.renderCosts(listed);
  });
  const note = ok.doc.querySelector('#costs-runs .ccapped');

  //when
  ok.doc.querySelector('#costs-runs .ccsv').click();
  await wait(50);
  const whole = (await saved[0].blob.text()).split('\r\n').length;
  ok.doc.querySelector('.csrc tr[data-source="assess"] .cobj').click();
  await wait(20);
  ok.doc.querySelector('#costs-runs .ccsv').click();
  await wait(50);
  const filtered = (await saved[1].blob.text()).split('\r\n').length;
  down.doc.querySelector('#costs-runs .ccsv').click();
  await wait(50);
  const failed = down.doc.querySelector('#costs-runs .ccsv');

  //then
  assert.ok(note && /Download CSV has every run in the range\.$/.test(note.textContent), 'the plain list says it is capped too');
  assert.ok(ok.gets.some((g) => g === '/api/costs?days=7&runs=all'), 'a full list asks the server for every run');
  assert.strictEqual(whole, 152, 'a header, all 150 runs and the closing line break');
  assert.strictEqual(filtered, 52, 'the filter applies to every run: 50 assessments');
  assert.strictEqual(saved.length, 2, 'a failed fetch saves nothing rather than a short file');
  assert.deepStrictEqual([failed.textContent, failed.disabled], ['The download failed. Try again.', false]);
  assert.deepStrictEqual(ok.errors.concat(down.errors), []);
  ok.dom.window.close();
  down.dom.window.close();
  console.log('PASS a full run list downloads every run in the range, not just the listed ones');
}

async function losingAdminRemovesTheObjectionCountsButtonsAndChart() {
  //given
  const {dom, w, doc, errors} = await boot({hash: '#t=costs', guard: 'noted', objections: [objectionRun('o1', {contradicted: 2}), objectionRun('o2', {injection: 1})]});
  await wait(200);
  doc.querySelector('.csrc-guard .cobj[data-value="contradicted"]').click();
  await wait(20);
  const before = [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);

  //when
  w.setAdminAccess(false);
  await wait(20);

  //then
  assert.deepStrictEqual(before, ['o1']);
  assert.strictEqual(doc.querySelectorAll('.csrc-guard .cobj').length, 0, 'the buttons are gone');
  assert.strictEqual(doc.querySelector('.csrc tr.csrc-guard'), null, 'and so are the category counts');
  assert.strictEqual(doc.getElementById('costs-guard'), null, 'and the chart');
  assert.strictEqual(w.COSTS.guardPerBucket, undefined);
  assert.strictEqual(w.COSTS.sources.find((x) => x.source === 'guard').categories, undefined);
  assert.ok(!doc.querySelector('#costs-runs').dataset.filter && !doc.querySelector('#costs-runs tr[data-run="o1"]'), 'the filtered runs are gone and the normal list is back');
  assert.strictEqual(w.COSTS.objectionRuns, undefined, 'the run list is dropped from the page');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS losing admin removes the objection counts, buttons and chart');
}

async function theRunListDownloadsAsCsvWithTheFilterAndSafeCells() {
  //given
  const {dom, w, doc, errors} = await boot({hash: '#t=costs'});
  await wait(200);
  const got = [];
  w.URL.createObjectURL = (b) => { got.push({blob: b}); return 'blob:costs'; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function () { got[got.length - 1].name = this.download; got[got.length - 1].href = this.href; };
  const body = costsBody(7);
  body.runs[1] = Object.assign({}, body.runs[1], {what: '=HYPERLINK("http://x")'});
  body.runs[2] = Object.assign({}, body.runs[2], {what: 'say "hi", then go'});
  w.renderCosts(body);

  //when
  doc.querySelector('#costs-runs .ccsv').click();
  doc.querySelector('.csrc tr[data-source="slack"] .cobj').click();
  await wait(20);
  doc.querySelector('#costs-runs .ccsv').click();
  const text = await Promise.all(got.map((g) => g.blob.text()));
  const lines = text[0].split('\r\n');

  //then
  assert.strictEqual(got[0].name, 'skopax-costs-runs-' + body.from + '-' + body.to + '.csv');
  assert.strictEqual(got[0].href, 'blob:costs');
  assert.strictEqual(lines[0], '"Time","Source","Who","Card or question","Model","Effort","Tools","Seconds","Total USD"');
  assert.strictEqual(lines.length, 5, 'a header, three runs and the closing line break');
  assert.ok(lines[1].startsWith('"' + body.runs[0].at + '","Investigator runs",'), lines[1]);
  assert.ok(lines[2].includes(',"\'=HYPERLINK(""http://x"")",'), 'a formula is defused and inner quotes doubled: ' + lines[2]);
  assert.ok(lines[3].includes(',"say ""hi"", then go",'), lines[3]);
  assert.ok(lines[3].endsWith(',"sonnet-5-5","low","","","0.25"'), 'empty tools and seconds stay empty: ' + lines[3]);
  assert.deepStrictEqual(text[1].split('\r\n').length, 3, 'the download follows the filter: a header and the one Slack run');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the run list downloads as CSV, follows the filter and defuses formulas');
}

async function openCostsFromHistoryUsesTheSevenDayRange() {
  //given
  const {dom, w, doc, gets} = await boot({days: '30'});
  doc.getElementById('tab-acts').click();
  await wait(50);

  //when
  doc.querySelector('#pod-ctl .pod-usage a').click();
  await wait(100);

  //then
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=7'], 'the usage line is about this week, so Costs opens on 7 d');
  assert.strictEqual(w.localStorage.getItem('skopax-costs-days'), '7');
  assert.strictEqual(doc.querySelector('#costs-range button[aria-pressed="true"]').textContent, '7 d');
  dom.window.close();
  console.log('PASS Open Costs from History opens the seven-day range');
}

const OVER = {'-1': {leak: 2, injection: 1}, '-2': {contradicted: 3, other: 1}};

async function guardObjectionsOverTimeAreAnAdminChartOfWholeNumbers() {
  //given
  const admin = await boot({hash: '#t=costs', guard: 'noted', objections: [], guardOver: OVER});
  const quiet = await boot({hash: '#t=costs', guard: 'noted', objections: []});
  const plain = await boot({hash: '#t=costs', guard: 'noted'});
  await wait(200);
  const doc = admin.doc, sec = doc.getElementById('costs-guard');

  //when
  const legend = [...sec.querySelectorAll('.clegend span')].map((x) => [x.textContent, x.querySelector('.sw').className]);
  const last = sec.querySelector('.ccol:last-child'), prev = sec.querySelectorAll('.ccol')[5];
  const rows = [...sec.querySelectorAll('.ctable tbody tr')].map(cells);
  const axis = [...sec.querySelectorAll('.cy span')].map((x) => x.textContent);
  const after = sec.previousElementSibling.id, heading = sec.querySelector('h3').textContent, label = sec.querySelector('[role="img"]').getAttribute('aria-label');
  const bare = sec.textContent + [...sec.querySelectorAll('[title]')].map((x) => x.title).join(' ');
  admin.doc.querySelector('#costs-range button[data-days="1"]').click();
  await wait(100);

  //then
  assert.strictEqual(after, 'costs-sources', 'right after the By source section');
  assert.strictEqual(heading, 'Guard objections per day');
  assert.deepStrictEqual(legend, [['injection', 'sw g-injection'], ['harmful', 'sw g-harmful'], ['leak', 'sw g-leak'], ['contradicted', 'sw g-contradicted'], ['other', 'sw g-other'], ['declined to judge', 'sw g-declined']]);
  assert.deepStrictEqual([...last.querySelectorAll('b')].map((b) => b.className), ['g-injection', 'g-leak'], 'the bars stack by category');
  assert.strictEqual(last.title, '24 Oct · 3 · injection 1 · leak 2', 'counts, not dollars');
  assert.strictEqual(prev.title, '23 Oct · 4 · harmful 0'.replace(' · harmful 0', '') + ' · contradicted 3 · other 1');
  assert.ok(!/\$/.test(bare) && !/\$/.test(label), 'no dollar sign anywhere in the chart, its tooltips, tick labels or its label');
  assert.ok(axis.every((a) => /^\d+$/.test(a)), 'whole-number ticks: ' + axis);
  assert.deepStrictEqual(rows.slice(-2), [['23 Oct', '0', '0', '0', '3', '1', '0'], ['24 Oct', '1', '0', '2', '0', '0', '0']]);
  assert.strictEqual(quiet.doc.getElementById('costs-guard'), null, 'all zero draws no section');
  assert.strictEqual(plain.doc.getElementById('costs-guard'), null, 'a non-admin payload draws no section');
  assert.strictEqual(doc.querySelector('#costs-guard h3').textContent, 'Guard objections per hour, today', 'the one-day range says hours');
  assert.deepStrictEqual(admin.errors.concat(quiet.errors, plain.errors), []);
  [admin, quiet, plain].forEach((b) => b.dom.window.close());
  console.log('PASS guard objections over time are an admin-only stacked chart of whole numbers with a table');
}

async function aCardRunCountFiltersTheRunsOnThatCard() {
  //given
  const every = costsBody(7).runs.concat([{id: 'r9', at: iso(120), source: 'page', by: 'oscar.green', trigger: null, outcome: null, what: KEY2, keys: [KEY2], model: 'claude-opus-5-5', effort: 'low', calls: 1, toolCalls: 1, seconds: 5, usd: money({input: 0.4}), cacheHit: 0}]);
  const {dom, w, doc, errors} = await boot({hash: '#t=costs'});
  await wait(200);
  const body = costsBody(7);
  body.runs = every;
  w.renderCosts(body);
  const ids = () => [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const btn = (k) => [...doc.querySelectorAll('#costs-cards .cobj[data-filter="card"]')].filter((b) => b.dataset.value === k)[0];
  const plainBefore = [...doc.querySelectorAll('#costs-cards tbody tr')].map((tr) => tr.querySelector('.cobj') ? 'button' : 'text');

  //when
  btn(KEY).click();
  await wait(20);
  const picked = [ids(), doc.querySelector('#costs-runs h3').textContent.trim(), btn(KEY).getAttribute('aria-pressed'), btn(KEY).title, doc.activeElement.className];
  const link = doc.querySelector('#costs-cards .ckey a');
  btn(KEY2).click();
  await wait(20);
  const second = [ids(), doc.querySelector('#costs-runs h3').textContent.trim()];
  doc.querySelector('#costs-runs .cobj-all').click();
  await wait(20);

  //then
  assert.deepStrictEqual(plainBefore, ['button', 'button']);
  assert.deepStrictEqual(picked, [['r1', 'r2'], '2 runs on this card: ' + w.costCardName(KEY) + ' Show all runs Download CSV', 'true', 'Show the runs on this card', 'btn sec small cobj-all']);
  assert.ok(link.getAttribute('href').startsWith('#a=') && link.textContent === w.costCardName(KEY), 'the card name stays a link to the card');
  assert.deepStrictEqual(second, [['r9'], '1 run on this card: ' + w.costCardName(KEY2) + ' Show all runs Download CSV']);
  assert.deepStrictEqual(ids(), ['r1', 'r4', 'r2', 'r9']);
  assert.strictEqual(doc.activeElement, btn(KEY2), 'focus returns to the count');
  const bare = costsBody(7);
  bare.topCards = [{key: 'log|nowhere|ERROR|x', runs: 2, usd: 0.1}];
  w.renderCosts(bare);
  assert.strictEqual(doc.querySelectorAll('#costs-cards .cobj').length, 0, 'a card with no listed run stays plain text');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a card run count filters the Costs run list to the runs on that card');
}

async function theCsvFollowsTheCardFilterEvenForAFullList() {
  //given
  const base = costsBody(7).runs;
  const every = Array.from({length: 150}, (_, n) => Object.assign({}, base[n % 3], {id: 'e' + n}, n % 5 === 0 ? {keys: [KEY2], what: KEY2} : {}));
  const {dom, w, doc, gets, errors} = await boot({hash: '#t=costs', allRuns: every});
  await wait(200);
  const saved = [];
  w.URL.createObjectURL = (blob) => { saved.push(blob); return 'blob:costs'; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function () {};
  const listed = costsBody(7);
  listed.runs = every.slice(0, 100);
  w.renderCosts(listed);

  //when
  doc.querySelector('#costs-cards .cobj[data-value="' + KEY2 + '"]').click();
  await wait(20);
  doc.querySelector('#costs-runs .ccsv').click();
  await wait(50);
  const lines = (await saved[0].text()).split('\r\n');

  //then
  assert.ok(gets.includes('/api/costs?days=7&runs=all'));
  assert.strictEqual(lines.length, 30 + 2, 'a header, the 30 runs on the card of all 150, and the closing line break');
  assert.ok(lines.slice(1, -1).every((l) => l.includes(KEY2)), 'every row is on the chosen card');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the CSV follows the card filter, also when a full list is fetched');
}

const hashOf = (w) => new URL(w.location.href).hash;

async function aCostsLinkRestoresTheRangeAndTheFilterAndClicksKeepItCurrent() {
  //given
  const {dom, w, doc, gets, errors} = await boot({hash: '#t=costs/30d/source/slack'});
  await wait(200);
  const before = w.history.length;
  const ids = () => [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const opened = [costGets(gets), doc.querySelector('#costs-range button[aria-pressed="true"]').dataset.days, ids(), doc.getElementById('costs-runs').dataset.filter, hashOf(w), w.localStorage.getItem('skopax-costs-days')];

  //when
  doc.querySelector('#costs-range button[data-days="1"]').click();
  const early = hashOf(w);
  await wait(100);
  const ranged = [hashOf(w), ids()];
  doc.querySelector('.csrc tr[data-source="pod"] .cobj').click();
  await wait(20);
  const picked = hashOf(w);
  doc.querySelector('#costs-people .cobj[data-value="adam.baker@example.com"]').click();
  await wait(20);
  const person = hashOf(w);
  doc.querySelector('#costs-runs .cobj-all').click();
  await wait(20);
  const cleared = hashOf(w);
  await wait(100);

  //then
  assert.deepStrictEqual(opened, [['/api/costs?days=30'], '30', ['r2'], 'source', '#t=costs/30d/source/slack', null], 'one load, the range and filter applied, the saved range untouched');
  assert.strictEqual(early, '#t=costs/1d/source/slack', 'a range click updates the address at once');
  assert.deepStrictEqual(ranged, ['#t=costs/1d/source/slack', ['r2']]);
  assert.strictEqual(picked, '#t=costs/1d/source/pod');
  assert.strictEqual(person, '#t=costs/1d/by/adam.baker%40example.com', 'values are encoded');
  assert.strictEqual(cleared, '#t=costs/1d', 'clearing the filter removes it');
  assert.strictEqual(w.history.length, before, 'no history entry per click');
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=30', '/api/costs?days=1'], 'and no second load from the address change');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a Costs link restores the range and the filter and clicks keep the address current without extra loads');
}

async function aPastedCostsLinkOnTheOpenTabLoadsOnceAndAppliesTheFilter() {
  //given
  const {dom, w, doc, gets, errors} = await boot({hash: '#t=costs'});
  await wait(200);

  //when
  w.location.hash = '#t=costs/30d/card/' + encodeURIComponent(KEY2);
  await wait(200);

  //then
  assert.deepStrictEqual(costGets(gets), ['/api/costs?days=7', '/api/costs?days=30']);
  assert.strictEqual(doc.querySelector('#costs-range button[aria-pressed="true"]').dataset.days, '30');
  assert.strictEqual(doc.getElementById('costs-runs').dataset.filter, undefined, 'a card with no listed run is dropped silently');
  assert.strictEqual(hashOf(w), '#t=costs/30d');
  w.location.hash = '#t=costs/7d/card/' + encodeURIComponent(KEY);
  await wait(200);
  assert.strictEqual(doc.getElementById('costs-runs').dataset.filter, 'card');
  assert.deepStrictEqual([...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run), ['r1', 'r2']);
  assert.strictEqual(hashOf(w), '#t=costs/7d/card/' + encodeURIComponent(KEY));
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a pasted Costs link on the open tab loads once and applies the filter');
}

async function badCostsLinksAreDroppedQuietly() {
  //given
  const cases = [
    ['#t=costs/7d/bogus/x', '#t=costs/7d', 'unknown kind'],
    ['#t=costs/7d/constructor/x', '#t=costs/7d', 'a name from the object prototype is not a kind'],
    ['#t=costs/7d/source/nope', '#t=costs/7d', 'value not in the data'],
    ['#t=costs/99d/source/slack', '#t=costs/30d/source/slack', 'a range that is not offered falls back to the saved one'],
    ['#t=costs/abc', '#t=costs/30d', 'a range that is not a number of days'],
    ['#t=costs/7d/by/%E0%A4%A', '#t=costs/7d', 'a malformed encoding'],
    ['#t=costs/7d/source/slack/extra', '#t=costs/7d', 'too many parts'],
    ['#t=costs/7d/objection/contradicted', '#t=costs/7d', 'an objection link for a non-admin'],
    ['#t=costs/7d/source/%3Cimg%20src%3Dx%20onerror%3Dwindow.pwned%3D1%3E', '#t=costs/7d', 'markup in the value']];
  const found = [];

  //when
  for (const [hash, want, why] of cases) {
    const b = await boot({hash, days: '30', guard: 'noted'});
    await wait(150);
    found.push([hash, hashOf(b.w), b.doc.getElementById('costs-runs') && b.doc.getElementById('costs-runs').dataset.filter, b.doc.querySelectorAll('#costs img').length, b.w.pwned, why, want, b.errors, !b.doc.getElementById('panel-costs').hidden]);
    b.dom.window.close();
  }

  //then
  found.forEach(([hash, got, filter, imgs, pwned, why, want, errs, shown]) => {
    const keepsSlack = want.endsWith('/source/slack');
    assert.strictEqual(got, want, why + ': ' + hash);
    assert.strictEqual(filter, keepsSlack ? 'source' : undefined, why);
    assert.deepStrictEqual([imgs, pwned, errs, shown], [0, undefined, [], true], why);
  });
  console.log('PASS bad Costs links drop the filter quietly, fall back to a valid range and rewrite the address');
}

async function anAdminObjectionLinkWorksAndLosingAdminDropsItFromTheAddress() {
  //given
  const runs = [objectionRun('o1', {contradicted: 2}), objectionRun('o2', {injection: 1})];
  const {dom, w, doc, errors} = await boot({hash: '#t=costs/7d/objection/contradicted', guard: 'noted', objections: runs});
  await wait(200);
  const ids = () => [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const opened = [ids(), hashOf(w)];

  //when
  w.setAdminAccess(false);
  await wait(20);

  //then
  assert.deepStrictEqual(opened, [['o1'], '#t=costs/7d/objection/contradicted']);
  assert.strictEqual(hashOf(w), '#t=costs/7d');
  assert.ok(!doc.getElementById('costs-runs').dataset.filter);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS an admin objection link works and losing admin drops it from the address');
}

async function plainCostsLinksAndHistoryKeepTheirOldShape() {
  //given
  const plain = await boot({hash: '#t=costs'});
  const history = await boot({days: '30'});
  history.doc.getElementById('tab-acts').click();
  await wait(50);
  await wait(200);

  //when
  history.doc.querySelector('#pod-ctl .pod-usage a').click();
  await wait(100);

  //then
  assert.strictEqual(hashOf(plain.w), '#t=costs');
  assert.deepStrictEqual(costGets(plain.gets), ['/api/costs?days=7']);
  assert.deepStrictEqual(costGets(history.gets), ['/api/costs?days=7']);
  assert.ok(!history.doc.getElementById('panel-costs').hidden);
  assert.deepStrictEqual(plain.errors.concat(history.errors), []);
  plain.dom.window.close();
  history.dom.window.close();
  console.log('PASS plain #t=costs and the History usage line keep working as before');
}

const TEMPLATES = [['run from this source', 'runs from this source'], ['run by this person', 'runs by this person'], ['run with this objection', 'runs with this objection'], ['run on this card', 'runs on this card']];

async function aFilterHeadingIsOneSentenceThatEachLanguageWordsItself() {
  //given
  const tr = await boot({hash: '#t=costs', lang: 'tr'});
  const de = await boot({hash: '#t=costs', lang: 'de'});
  const plain = await boot({hash: '#t=costs', i18n: {de: {'{n} runs from this source: {label}': 'ohne Platzhalter', '{n} run from this source: {label}': 'nur {n}'}}});
  await wait(200);
  const head = (b) => b.doc.querySelector('#costs-runs h3').textContent;
  const click = async (b, src) => { b.doc.querySelector('.csrc tr[data-source="' + src + '"] .cobj').click(); await wait(20); };
  const turkish = TEMPLATES.map((t) => t.map((k) => tr.w.tx('{n} ' + k + ': {label}')));

  //when
  await click(tr, 'pod');
  const trOne = head(tr);
  await click(de, 'pod');
  const deOne = head(de);
  await click(plain, 'pod');
  const fellBackOne = head(plain);
  const manyBody = costsBody(7);
  manyBody.runs = manyBody.runs.concat([Object.assign({}, manyBody.runs[0], {id: 'r5'})]);
  de.w.renderCosts(manyBody);
  const deMany = head(de);
  plain.w.renderCosts(manyBody);
  const fellBackMany = head(plain);

  //then
  assert.deepStrictEqual(turkish, [
    ['Bu kaynaktan {n} \u00e7al\u0131\u015ft\u0131rma: {label}', 'Bu kaynaktan {n} \u00e7al\u0131\u015ft\u0131rma: {label}'],
    ['Bu ki\u015fiden {n} \u00e7al\u0131\u015ft\u0131rma: {label}', 'Bu ki\u015fiden {n} \u00e7al\u0131\u015ft\u0131rma: {label}'],
    ['Bu itiraz\u0131 alan {n} \u00e7al\u0131\u015ft\u0131rma: {label}', 'Bu itiraz\u0131 alan {n} \u00e7al\u0131\u015ft\u0131rma: {label}'],
    ['Bu kartta {n} \u00e7al\u0131\u015ft\u0131rma: {label}', 'Bu kartta {n} \u00e7al\u0131\u015ft\u0131rma: {label}']]);
  assert.ok(trOne.startsWith('Bu kaynaktan 1 \u00e7al\u0131\u015ft\u0131rma: '), trOne);
  assert.ok(deOne.startsWith('1 Lauf aus dieser Quelle: '), deOne);
  assert.ok(deMany.startsWith('2 L\u00e4ufe aus dieser Quelle: '), deMany);
  assert.ok(fellBackOne.startsWith('1 run from this source: Investigator runs'), 'a template that lost its placeholders falls back to English: ' + fellBackOne);
  assert.ok(fellBackMany.startsWith('2 runs from this source: Investigator runs'), fellBackMany);
  assert.deepStrictEqual(tr.errors.concat(de.errors, plain.errors), []);
  tr.dom.window.close();
  de.dom.window.close();
  plain.dom.window.close();
  console.log('PASS a filter heading is one sentence that each language words itself');
}

async function theModelsCellShowsTheTwoMostUsedAndCountsTheRest() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  body.sources[0].models = {'claude-haiku-5-5': 12, 'claude-sonnet-5-5': 153, 'claude-opus-5-5': 40, 'gpt-6.2-sol': 3};
  body.sources[0].advisor = Object.assign({}, body.sources[0].advisor, {models: ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5']});
  body.sources[1].models = {'claude-opus-5-5': 1, 'claude-sonnet-5-5': 5};

  //when
  w.renderCosts(body);
  const cell = doc.querySelector('.csrc tr[data-source="pod"] .cmodels');
  const advisor = doc.querySelector('.csrc tr.csrc-advisor .cmodels');
  const two = doc.querySelector('.csrc tr[data-source="page"] .cmodels');

  //then
  assert.strictEqual(cell.textContent, 'sonnet-5-5 153 \u00b7 opus-5-5 40 +2');
  assert.strictEqual(cell.title, 'sonnet-5-5 153 \u00b7 opus-5-5 40 \u00b7 haiku-5-5 12 \u00b7 gpt-6.2-sol 3', 'the title lists every model');
  assert.strictEqual(advisor.textContent, 'opus-5-5 \u00b7 sonnet-5-5 +1');
  assert.strictEqual(advisor.title, 'opus-5-5 \u00b7 sonnet-5-5 \u00b7 haiku-5-5');
  assert.strictEqual(two.textContent, 'sonnet-5-5 5 \u00b7 opus-5-5 1', 'two models show whole, with no +N');
  assert.ok(!two.hasAttribute('title') || two.title === 'sonnet-5-5 5 \u00b7 opus-5-5 1');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the models cell shows the two most used models and counts the rest');
}

async function theSourceTableAndTheRunSourceCellNeverWrapAndScrollInsideTheirBox() {
  //given
  const {dom, w, doc, errors} = await boot({hash: '#t=costs', guard: 'noted', objections: [objectionRun('o1', {contradicted: 2})]});
  await wait(200);
  doc.querySelector('.csrc-guard .cobj[data-value="contradicted"]').click();
  await wait(20);
  const style = (el) => w.getComputedStyle(el);
  const row = doc.querySelector('.csrc tr[data-source="pod"]');
  const numeric = [...row.querySelectorAll('td.num')];
  const tag = doc.querySelector('#costs-runs .cobj-n');

  //then
  assert.ok(numeric.length >= 11 && numeric.every((td) => style(td).whiteSpace === 'nowrap'), 'every numeric cell stays on one line');
  assert.strictEqual(style(row.firstElementChild).whiteSpace, 'nowrap', 'so does the source cell');
  assert.strictEqual(style(row.querySelector('.cmodels')).whiteSpace, 'nowrap', 'and the models cell');
  assert.strictEqual(style(doc.querySelector('.csrc-guard .cmodels')).whiteSpace, 'normal', 'the objection line may still wrap');
  assert.strictEqual(style(tag.closest('td')).whiteSpace, 'nowrap', 'the source label and its objection tag stay on one line');
  assert.ok(/^(auto|scroll)$/.test(style(doc.querySelector('#costs-sources .box')).overflowX), 'a wide table scrolls inside its box');
  assert.ok(/^(auto|scroll)$/.test(style(doc.querySelector('#costs-runs .box')).overflowX));
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the source table and the run source cell never wrap and scroll inside their box');
}

async function aSourceThatIsNeverCachedShowsADashNotZeroPercent() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  const never = ['gate', 'smalltalk', 'pagescan', 'selfreview', 'threadsummary', 'guard'];
  const cached = ['pod', 'page', 'slack', 'chat', 'assess', 'mcp'];
  body.sources = never.concat(cached).map((id, n) => Object.assign({}, body.sources[1], {source: id, cacheHit: n < never.length ? 0 : n === 6 ? 0.95 : 0}));

  //when
  w.renderCosts(body);
  const shown = (id) => cells(doc.querySelector('.csrc tr[data-source="' + id + '"]'))[10];

  //then
  assert.deepStrictEqual(never.map(shown), never.map(() => '\u2013'), 'an uncached source has no hit share, whatever the payload holds');
  assert.deepStrictEqual(cached.map(shown), ['95 %', '0 %', '0 %', '0 %', '0 %', '0 %'], 'a cached source keeps its real zero');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a source that is never cached shows a dash, not 0 percent');
}

async function theInvestigatorShowsUnderItsNameForTheStoredValueAndTheLegacyOne() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  w.BRAND.podBy = 'Claude (pod)';
  const got = [];
  w.URL.createObjectURL = (b) => { got.push(b); return 'blob:costs'; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function () {};
  const body = costsBody(7);
  body.runs = [body.runs[0], Object.assign({}, body.runs[0], {id: 'r7', by: 'Claude (pod)'})];
  body.topAskers = [{by: 'pod', runs: 1, calls: 1, usd: 0.4}, {by: 'Claude (pod)', runs: 1, calls: 1, usd: 0.3}];
  const who = (b) => doc.querySelector('#costs-people .cobj[data-filter="by"][data-value="' + b + '"]');

  //when
  w.renderCosts(body);
  const table = [...doc.querySelectorAll('#costs-runs tbody tr')].map((r) => cells(r)[2]);
  const buttons = [who('pod').textContent, who('Claude (pod)').textContent];
  who('pod').click();
  await wait(20);
  const heading = doc.querySelector('#costs-runs h3').textContent;
  doc.querySelector('#costs-runs .ccsv').click();
  const csv = (await got[0].text()).split('\r\n');

  //then
  assert.deepStrictEqual(table, ['Investigator', 'Investigator']);
  assert.deepStrictEqual(buttons, ['Investigator', 'Investigator']);
  assert.ok(heading.startsWith('1 run by this person: Investigator '), heading);
  assert.ok(csv[1].startsWith('"' + body.runs[0].at + '","Investigator runs","Investigator",'), csv[1]);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS the investigator shows under its name for the stored value and the legacy one');
}

async function aTranslatedHeadingIsTextAndALabelIsNeverSubstitutedTwice() {
  //given
  const hostile = {'{n} run from this source: {label}': '<b>x</b> & {n} :: {label}'};
  const {dom, w, doc, errors} = await boot({hash: '#t=costs', i18n: {de: hostile}});
  await wait(200);
  doc.querySelector('.csrc tr[data-source="pod"] .cobj').click();
  await wait(20);
  const h3 = doc.querySelector('#costs-runs h3');
  const text = h3.firstChild.textContent;
  const made = h3.querySelectorAll('b').length;
  const body = costsBody(7);
  body.topAskers = [{by: '{n} {label}', runs: 1, calls: 1, usd: 0.1}];
  body.runs[0] = Object.assign({}, body.runs[0], {by: '{n} {label}'});

  //when
  w.renderCosts(body);
  doc.querySelector('#costs-people .cobj[data-filter="by"]').click();
  await wait(20);
  const label = doc.querySelector('#costs-runs h3').firstChild.textContent;

  //then
  assert.strictEqual(made, 0, 'no element is created from the translation');
  assert.ok(text.startsWith('<b>x</b> & 1 :: Investigator runs'), text);
  assert.ok(label.startsWith('1 run by this person: {n} {label}'), label);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a translated heading is text and a label is never substituted twice');
}

async function aDeclinedCallIsItsOwnObjectionOnTheLineTheChartTheFilterTheLinkAndTheCsv() {
  //given
  const runs = [objectionRun('d1', {declined: 2, other: 1}), objectionRun('d2', {other: 1}), objectionRun('d3', {declined: 1}, {what: '=cmd'})];
  const over = {'-1': {declined: 2, other: 1}};
  const {dom, w, doc, errors} = await boot({hash: '#t=costs', guard: 'declined', objections: runs, guardOver: over});
  await wait(200);
  const got = [];
  w.URL.createObjectURL = (b) => { got.push(b); return 'blob:costs'; };
  w.URL.revokeObjectURL = () => {};
  w.HTMLAnchorElement.prototype.click = function () {};
  const line = [...doc.querySelectorAll('.csrc-guard .cobj')].map((b) => b.textContent);
  const sec = doc.getElementById('costs-guard');
  const last = sec.querySelector('.ccol:last-child');
  const tableRow = [...sec.querySelectorAll('.ctable tbody tr')].map(cells).pop();

  //when
  doc.querySelector('.csrc-guard .cobj[data-filter="objection"][data-value="declined"]').click();
  await wait(20);
  const picked = [...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run);
  const head = doc.querySelector('#costs-runs h3').textContent.trim();
  const address = w.location.hash;
  const tags = [...doc.querySelectorAll('#costs-runs .cobj-n')].map((x) => x.textContent);
  doc.querySelector('#costs-runs .ccsv').click();
  const csv = (await got[0].text()).split('\r\n');

  //then
  assert.deepStrictEqual(line, ['other 1', 'declined to judge 2'], 'a declined call is counted on its own line after other');
  assert.deepStrictEqual([...last.querySelectorAll('b')].map((b) => b.className), ['g-other', 'g-declined'], 'the chart stacks it with its own colour');
  assert.strictEqual(last.title, '24 Oct \u00b7 3 \u00b7 other 1 \u00b7 declined to judge 2');
  assert.deepStrictEqual(tableRow, ['24 Oct', '0', '0', '0', '0', '1', '2'], 'and the table folds it in as its own column');
  assert.deepStrictEqual(picked, ['d1', 'd3'], 'the filter lists only the runs the guard declined to judge');
  assert.strictEqual(head, '2 runs with this objection: declined to judge Show all runs Download CSV');
  assert.strictEqual(address, '#t=costs/7d/objection/declined');
  assert.deepStrictEqual(tags, ['declined to judge 2', 'declined to judge 1']);
  assert.strictEqual(csv.length, 4, 'the CSV follows the filter: a header, two runs and the closing line break');
  assert.ok(csv[2].includes(',"\'=cmd",'), 'and a formula in it is defused: ' + csv[2]);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a declined call is its own objection on the line, chart, filter, link and CSV');
}

async function losingAdminLeavesNothingAboutDeclinedOnTheCostsPage() {
  //given
  const runs = [objectionRun('d1', {declined: 1})];
  const {dom, w, doc, errors} = await boot({hash: '#t=costs/7d/objection/declined', guard: 'declined', objections: runs, guardOver: {'-1': {declined: 2}}});
  await wait(200);
  const before = [[...doc.querySelectorAll('#costs-runs tr[data-run]')].map((tr) => tr.dataset.run), w.location.hash];

  //when
  w.setAdminAccess(false);
  await wait(20);

  //then
  assert.deepStrictEqual(before, [['d1'], '#t=costs/7d/objection/declined'], 'the link opens the declined filter for an admin');
  assert.ok(!/declined/.test(doc.getElementById('costs').textContent), 'no text about declined stays on the page');
  assert.strictEqual(doc.querySelector('.cobj[data-value="declined"]'), null);
  assert.strictEqual(doc.getElementById('costs-guard'), null);
  assert.strictEqual(w.location.hash, '#t=costs/7d');
  assert.strictEqual(JSON.stringify(w.COSTS).includes('declined'), false, 'and nothing in the data either');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS losing admin leaves nothing about declined on the Costs page');
}

async function secondOpinionsShowOnTheObjectionsLineAndGoWhenAdminIsLost() {
  //given
  const both = await boot({hash: '#t=costs', guard: 'second', objections: [objectionRun('s1', {contradicted: 1})], guardOver: {'-1': {contradicted: 1}}});
  const alone = await boot({hash: '#t=costs', guard: 'second-only', objections: []});
  const none = await boot({hash: '#t=costs', guard: 'zero', objections: []});
  const plain = await boot({hash: '#t=costs', guard: 'noted', objections: [objectionRun('s2', {contradicted: 1})]});
  await wait(200);
  const text = (b) => [...b.doc.querySelectorAll('.csrc-guard td.cmodels')].map((td) => td.textContent);

  //when
  const before = [text(both), text(alone), text(none), text(plain)];
  both.w.setAdminAccess(false);
  alone.w.setAdminAccess(false);
  await wait(20);

  //then
  assert.deepStrictEqual(before[0], ['contradicted 1 \u00b7 second opinions: 3'], 'the count follows the categories on the objections line');
  assert.deepStrictEqual(before[1], ['second opinions: 2'], 'it shows alone when no run was objected to');
  assert.deepStrictEqual(before[2], [], 'a zero shows nothing');
  assert.ok(!/second opinions/.test(before[3].join('')), 'and a count that is absent shows nothing');
  assert.ok(!/second opinion/.test(both.doc.getElementById('costs').textContent + alone.doc.getElementById('costs').textContent), 'no text about it stays once admin is lost');
  assert.strictEqual(JSON.stringify(both.w.COSTS).includes('secondOpinions') || JSON.stringify(alone.w.COSTS).includes('secondOpinions'), false, 'and nothing in the data either');
  assert.deepStrictEqual(both.errors.concat(alone.errors, none.errors, plain.errors), []);
  [both, alone, none, plain].forEach((b) => b.dom.window.close());
  console.log('PASS second opinions show on the objections line and go when admin is lost');
}

async function everyPackSaysSecondOpinions() {
  //given
  const all = await Promise.all(['de', 'es', 'fr', 'tr'].map((lang) => boot({hash: '#t=costs', lang, guard: 'second-only', objections: []})));
  await wait(200);

  //when
  const said = all.map((b) => b.doc.querySelector('.csrc-guard td.cmodels').textContent);

  //then
  assert.deepStrictEqual(said, ['Zweitmeinungen: 2', 'segundas opiniones: 2', 'seconds avis : 2', 'ikinci g\u00f6r\u00fc\u015fler: 2']);
  all.forEach((b) => { assert.deepStrictEqual(b.errors, []); b.dom.window.close(); });
  console.log('PASS every pack says second opinions');
}

async function noRunsInTheRangeIsOneLineAndDownloadSaysWhyItIsOff() {
  //given
  const {dom, w, doc, errors} = await boot();
  doc.getElementById('tab-costs').click();
  await wait(100);
  const body = costsBody(7);
  body.runs = [];

  //when
  w.renderCosts(body);
  const runs = doc.getElementById('costs-runs');
  const csv = runs.querySelector('.ccsv');

  //then
  assert.strictEqual(runs.querySelector('.cruns'), null, 'no empty box with column headers to scroll');
  assert.strictEqual(runs.querySelector('.cempty').textContent, 'No runs in this range.');
  assert.ok(csv.disabled, 'Download CSV is off');
  assert.strictEqual(csv.title, 'No runs to download', 'and says why');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS an empty run list is one line, and the disabled CSV button says why');
}

(async () => {
  await theCostsTabSitsNextToHistoryAndLoadsWhenOpened();
  await aDeclinedCallIsItsOwnObjectionOnTheLineTheChartTheFilterTheLinkAndTheCsv();
  await losingAdminLeavesNothingAboutDeclinedOnTheCostsPage();
  await secondOpinionsShowOnTheObjectionsLineAndGoWhenAdminIsLost();
  await everyPackSaysSecondOpinions();
  await theRangeSwitchRefetchesAndRemembersTheChoice();
  await aGuestGetsTheReasonAndNoNumbers();
  await aFailedRangeSwitchShowsTheUnavailableNoteInsteadOfTheOldNumbers();
  await aGuestFollowingACostsLinkLandsOnTheDefaultTab();
  await costsAreForOperatorsOnlyAndAGuestNeverSeesTheTab();
  await theStripShowsTodayAgainstTheCapAndTheRange();
  await oneDayIsCutIntoHoursAndThirtyDaysLabelEveryFifthDay();
  await spendPerDayStacksEverySourceWithALegendTooltipsAndATable();
  await advisorSpendIsItsOwnLineUnderItsUseAndRunsCountTheCalls();
  await theBySourceTableShowsSplitHitShareAverageAndModels();
  await cacheEfficiencyIsTwoChartsAHitShareLineAndWriteBars();
  await topCardsAndTopAskersSitSideBySide();
  await cardsInBothTablesShowTheirReadableNameLinkToTheCardAndMuteTheGoneOnes();
  await clickingACardLinkInCostsOpensTheAnomaliesTabOnThatCardRinged();
  await everyChartColourIsDefinedForLightAndBothDarkScopes();
  await theRunListShowsTheSplitBarAndLinksTheFullRunRecord();
  await aRunLinkOpensTheRecordInTheJsonViewerAndCostsStays();
  await historyUsageIsOneLineThatOpensCosts();
  await theSplitBarScalesFromThePartsAndAnIdThatNeedsEncodingStillLinks();
  await theUsageLineFollowsWhoLooksAndWhetherUsageIsThere();
  await accessResolvingBeforeTheInvestigationsDoesNotRenderAnEmptyHistory();
  await hostileTextIsRenderedAsTextAndEmptyOrZeroDataNeverProducesNaN();
  await theStoredModelAuthorsShowAProviderNeutralName();
  await theGuardIsItsOwnSourceAndTheCapNoteSaysAnswersAreHeld();
  await theGuardLineCountsItsObjectionsPerCategory();
  await aNonAdminGetsNoGuardObjectionCountsAtAll();
  await guardObjectionsOverTimeAreAnAdminChartOfWholeNumbers();
  await anAdminClicksAnObjectionToSeeOnlyThoseRuns();
  await sourceAndPersonCountsFilterTheRunList();
  await oneRunWithAnObjectionIsCountedInTheSingular();
  await theRunListDownloadsAsCsvWithTheFilterAndSafeCells();
  await aFullListDownloadsEveryRunInTheRangeNotJustTheListedOnes();
  await losingAdminRemovesTheObjectionCountsButtonsAndChart();
  await openCostsFromHistoryUsesTheSevenDayRange();
  await aCardRunCountFiltersTheRunsOnThatCard();
  await theCsvFollowsTheCardFilterEvenForAFullList();
  await aCostsLinkRestoresTheRangeAndTheFilterAndClicksKeepItCurrent();
  await aPastedCostsLinkOnTheOpenTabLoadsOnceAndAppliesTheFilter();
  await badCostsLinksAreDroppedQuietly();
  await anAdminObjectionLinkWorksAndLosingAdminDropsItFromTheAddress();
  await plainCostsLinksAndHistoryKeepTheirOldShape();
  await aFilterHeadingIsOneSentenceThatEachLanguageWordsItself();
  await theModelsCellShowsTheTwoMostUsedAndCountsTheRest();
  await theSourceTableAndTheRunSourceCellNeverWrapAndScrollInsideTheirBox();
  await aSourceThatIsNeverCachedShowsADashNotZeroPercent();
  await theInvestigatorShowsUnderItsNameForTheStoredValueAndTheLegacyOne();
  await aTranslatedHeadingIsTextAndALabelIsNeverSubstitutedTwice();
  await noRunsInTheRangeIsOneLineAndDownloadSaysWhyItIsOff();
})().catch((e) => { console.error(e); process.exit(1); });
