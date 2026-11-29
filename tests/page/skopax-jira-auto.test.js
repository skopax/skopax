const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

function item(key, label, value, kind, order) {
  return {key, group: 'Jira tasks', label, help: label + ' help text', kind, live: true, value, base: value, default: value, source: 'default', by: null, at: null, card: 'Automatic tasks', order};
}

const ON = {on: true, project: 'OPS', problem: null, since: '2026-11-29T10:00:00Z', createdHour: 2, createdToday: 5, cap: 10, lastError: null, backlog: 3};

async function boot(status, post) {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const list = [item('jira.auto', 'Automatic tasks', 'true', 'bool', 1), item('jira.auto-project', 'Automatic tasks: project', 'OPS', 'text', 2)];
  let current = status;
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/#t=settings/cards-jira', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (path, opts) => {
        const p = String(path), method = (opts && opts.method) || 'GET';
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/admin')) {
          calls.push([method, p, opts && opts.body ? JSON.parse(opts.body) : null]);
          if (p === '/api/admin/jira-auto' && method === 'GET') return ok(current);
          if (p === '/api/admin/jira-auto/backlog') {
            const out = post();
            if (out.fail) return {ok: false, status: 409, json: async () => ({detail: out.fail})};
            current = {...current, backlog: 0};
            return ok(out);
          }
          if (p.startsWith('/api/admin/history')) return ok([]);
          if (p === '/api/admin/notices') return ok({items: []});
          if (p === '/api/admin/features') return ok({edition: 'community', items: []});
          if (p === '/api/admin/anthropic-key') return ok({using: null, admin: false, config: false, unreadable: false, updatedBy: null, updatedAt: null, note: null});
          if (p.startsWith('/api/admin/small-talk')) return {ok: false, status: 404, json: async () => ({})};
          if (p.startsWith('/api/admin/settings') && method === 'GET') return ok({items: list, rev: 3, refreshSeconds: 15});
          return ok([]);
        }
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'dora.lane@example.com', userRole: 'admin', operator: true, admin: true, teams: [], tags: []});
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors, calls};
}

const row = (doc) => doc.querySelector('#set-body .adm-row[data-key="jira.auto"]');

async function theSettingShowsItsStateAndTheBacklogButton() {
  //given
  const {w, doc, errors} = await boot({...ON, lastError: {text: 'Jira answered HTTP 400: <b>x</b>', key: 'k', at: '2026-11-29T11:00:00Z'}}, () => ({queued: 3}));

  //then
  const state = row(doc).querySelector('.adm-jira-auto-state').textContent, go = row(doc).querySelector('.adm-jira-auto-go');
  assert.strictEqual(state, 'Automatic tasks are on for project OPS \u00b7 Created this hour: 2 of 10 \u00b7 Created today: 5 \u00b7 Last error: Jira answered HTTP 400: <b>x</b>');
  assert.ok(!go.hidden && go.textContent === 'Create tasks for the 3 open cards that match', go.textContent);
  assert.ok(!row(doc).querySelector('.adm-jira-auto b'), 'the error text is never markup');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the setting shows on, the project, this hour and today, the last error as text, and the backlog button with its count';
}

async function theBacklogNeedsASecondClickAndThenQueuesTheCards() {
  //given
  const {w, doc, errors, calls} = await boot({...ON}, () => ({queued: 3}));
  const go = row(doc).querySelector('.adm-jira-auto-go');

  //when
  go.click();
  await wait(30);
  const armed = go.textContent;
  const early = calls.filter((c) => c[0] === 'POST').length;
  go.click();
  await wait(80);

  //then
  assert.strictEqual(armed, 'Click again to create 3 tasks; the hourly limit still applies, so they go out over time');
  assert.strictEqual(early, 0, 'the first click only asks to confirm');
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'POST'), [['POST', '/api/admin/jira-auto/backlog', {confirm: true}]]);
  assert.strictEqual(row(doc).querySelector('.adm-jira-auto-note').textContent, '3 cards queued');
  assert.ok(row(doc).querySelector('.adm-jira-auto-state').textContent.endsWith('No card matches right now'), 'the count is read again and nothing is left');
  assert.ok(row(doc).querySelector('.adm-jira-auto-go').hidden);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the backlog button asks to confirm first, then posts the confirm once and reads the count again';
}

async function aRefusedQueueSaysWhyAndKeepsTheButton() {
  //given
  const {w, doc, errors} = await boot({...ON}, () => ({fail: 'Automatic tasks are off: switch them on first'}));
  const go = row(doc).querySelector('.adm-jira-auto-go');

  //when
  go.click();
  go.click();
  await wait(80);

  //then
  assert.strictEqual(row(doc).querySelector('.adm-jira-auto-note').textContent, 'Automatic tasks are off: switch them on first');
  assert.ok(!go.disabled && !go.hidden, 'the button can be used again');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a refused queue shows the reason and leaves the button usable';
}

async function whenItIsOffThereIsNoButton() {
  //given
  const {w, doc, errors} = await boot({...ON, on: false, backlog: 0}, () => ({queued: 0}));

  //then
  assert.strictEqual(row(doc).querySelector('.adm-jira-auto-state').textContent, 'Automatic tasks are off');
  assert.ok(row(doc).querySelector('.adm-jira-auto-go').hidden);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'when it is off the setting says so and offers no button';
}

(async () => {
  for (const t of [theSettingShowsItsStateAndTheBacklogButton, theBacklogNeedsASecondClickAndThenQueuesTheCards, aRefusedQueueSaysWhyAndKeepsTheButton, whenItIsOffThereIsNoButton]) console.log('PASS ' + await t());
})().catch((e) => { console.log('FAIL ' + e.message); console.error(e); process.exit(1); });
