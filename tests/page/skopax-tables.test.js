const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const CSS = fs.readFileSync(TEMPLATE, 'utf8');
const CHAT_CSS = fs.readFileSync(path.join(__dirname, '..', '..', 'skopax', 'chatui', 'public', 'skopax-chat.css'), 'utf8');
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

async function boot(me, anomalies) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(-59), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'Quiet', points: [], at: iso(1)},
    anomalies: anomalies || [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, deploys: []};
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/#t=acts', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        const u = String(p);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (u.startsWith('/api/me')) return ok(Object.assign({loginEnabled: true, user: 'op@example.com', operator: true}, me));
        if (u.startsWith('/api/rev')) return ok({rev: 1});
        if (u.startsWith('/api/state')) return ok(state);
        if (u.startsWith('/api/server')) return ok({investigate: {mode: 'live', enabled: true, stopped: null, spentToday: 0, cap: 20}});
        if (u.startsWith('/api/actions') || u.startsWith('/api/investigations') || u.startsWith('/api/deploy')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors};
}

const draftCard = {key: 'log|checkout-service|ERROR|boom', svc: 'checkout-service', label: 'ERROR pattern', sev: 'warn', status: 'open', now: 4, d1: 1, d7: 1, firstSeen: iso(30), lastSeen: iso(1), ns: '-', src: 'logs',
  slackDraft: {text: 'Checkout errors went up.', by: 'Claude', at: iso(5), notAutoSent: 'planted text'}};

async function historyHidesTheSlackSectionsWhenSlackIsOffAndNothingWaits() {
  //given
  const off = await boot({slack: false});
  const on = await boot({slack: true});
  const held = await boot({slack: false}, [draftCard]);

  //when
  const hidden = (t) => t.doc.getElementById('hist-slack').hidden;

  //then
  assert.strictEqual(hidden(off), true, 'no Slack tables or long explanation without Slack');
  assert.strictEqual(hidden(on), false, 'with Slack the two sections show');
  assert.strictEqual(hidden(held), false, 'a held post still shows, so it is never lost from view');
  assert.ok(on.doc.getElementById('hist-slack').querySelector('#sq-h') && on.doc.getElementById('hist-slack').querySelector('#slack-sent'));
  assert.deepStrictEqual(off.errors.concat(on.errors, held.errors), []);
  off.w.close();
  on.w.close();
  held.w.close();
  console.log('PASS History shows the Slack sections only when Slack is set up or a post is waiting');
}

function rule(selector) {
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const m = new RegExp('(^|\\n)' + esc + ' \\{([^}]*)\\}').exec(CSS);
  return m ? m[2] : null;
}

async function theNotificationsListRunsTheFullWidthAndItsHeadingMatchesTheSidebar() {
  //given
  const {w, doc, errors} = await boot({});

  //when
  const heading = doc.getElementById('nt-h').textContent;
  const side = doc.querySelector('#tab-slack').textContent;

  //then
  assert.ok(side.includes(heading), 'the heading is the sidebar name');
  assert.ok(!/max-width/.test(rule('.nt-sec')), 'the rows are not held to a narrow column');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS the Notifications page uses one name and the full content width');
}

async function tablesShareOneCellPaddingAndAskForNoInnerWrap() {
  //given
  const shared = /\.csrc th, \.csrc td, \.cruns th, \.cruns td, #svcs th, #svcs td, \.inv-recent th, \.inv-recent td \{ padding-inline: 10px; \}/;

  //when
  const models = rule('.csrc td.cmodels:not([colspan])');

  //then
  assert.ok(shared.test(CSS), 'Costs, Services and Recent runs share the Tools and Nodes padding');
  assert.ok(/overflow: hidden/.test(models) && /text-overflow: ellipsis/.test(models), 'the Models cell ends in an ellipsis');
  assert.ok(/mask-image: linear-gradient\(to right, #000 calc\(100% - 36px\), transparent\)/.test(rule('.box.sc-r')), 'a fade marks a table with more to the right');
  console.log('PASS the data tables share cell padding, cut Models with an ellipsis and fade at a scrolling edge');
}

async function theSidebarWordmarkFollowsTheThemeAndTheEmptyStatesAreQuiet() {
  //given
  const light = /\.wordmark \.wm-dark \{ display: none; \}/.test(CSS);
  const dark = /:root\[data-theme="dark"\] \.wordmark \.wm-dark \{ display: block; \}/.test(CSS) && /:root\[data-theme="dark"\] \.wordmark \.wm-light \{ display: none; \}/.test(CSS);
  const system = /prefers-color-scheme: dark\) \{ :root:not\(\[data-theme="light"\]\) \.wordmark \.wm-light \{ display: none; \}/.test(CSS);

  //when
  const info = rule('.info-empty');

  //then
  assert.ok(light && dark && system, 'the light wordmark shows on the light sidebar and the dark one on the dark sidebar');
  assert.ok(/padding: 8px 0;/.test(info), 'the Information empty text lines up with its intro');
  assert.ok(/\.alert\.bg-blue-50\.m-3 \{ background: transparent !important;/.test(CHAT_CSS), 'the chat list says no threads without a loud blue box');
  assert.ok(!/(^|\n)\.alert\.bg-blue-50 [{p.]|(^|\n)\.alert\.bg-blue-50 svg/.test(CHAT_CSS), 'and only that box, never another info alert of the chat app');
  console.log('PASS the wordmark follows the theme and the chat and Information empty texts are quiet');
}

(async () => {
  await historyHidesTheSlackSectionsWhenSlackIsOffAndNothingWaits();
  await theNotificationsListRunsTheFullWidthAndItsHeadingMatchesTheSidebar();
  await tablesShareOneCellPaddingAndAskForNoInnerWrap();
  await theSidebarWordmarkFollowsTheThemeAndTheEmptyStatesAreQuiet();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
