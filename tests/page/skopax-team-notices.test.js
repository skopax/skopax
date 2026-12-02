const pageHtml = require('./skopax-page');
const assert = require('assert');
const kit = require('./skopax-guard-kit');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

function slack() {
  return {id: 'slack', name: 'Slack', version: '0.1.0', category: 'chat', description: 'Slack', origin: 'builtin', state: 'ok', reason: null, enabled: true, icon: false,
    fields: [{key: 'bot-token', label: 'Bot token', kind: 'secret', required: true, default: '', help: '', choices: [], showIf: null}],
    checks: [], rules: [], tools: [], setup: {steps: ['Create the app.'], docs: 'https://slack.example.com/docs', docsLabel: 'Guide'},
    instances: [{name: 'main', primary: true, enabled: true, source: 'admin', problem: null, values: {}, secrets: {'bot-token': {set: true}}, offChecks: []}],
    health: {state: 'ok', text: 'Connected', at: iso(1), instances: [{name: 'main', state: 'ok', text: 'Connected', at: iso(1)}]}};
}

const notice = (id, extra) => Object.assign({id, channel: 'C1', rootTs: '1.' + id, ts: '1.' + id, permalink: 'https://example.slack.com/archives/C1/p' + id, by: 'alice@example.com', operator: true,
  summary: 'Planned database failover', startsAt: iso(30), endsAt: new Date(Date.now() + 3600000).toISOString(), scope: ['db-1', 'checkout-service'], language: 'en', state: 'kept', keptBy: 'alice@example.com',
  createdAt: iso(30), updatedAt: iso(30), forgottenBy: null, forgottenAt: null, active: true}, extra);

const PACK = kit.packOf('tr');

async function boot(role, rows, pack) {
  const errors = [], calls = [], data = {rows};
  const toasts = () => [...dom.window.document.querySelectorAll('#fail-toasts *')].map((e) => e.textContent).join(' ');
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const admin = role === 'admin';
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/#t=acts', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      if (pack) { w.SKOPAX_I18N = pack; w.document.cookie = 'skopax_lang=' + Object.keys(pack)[0] + '; path=/'; }
      w.fetch = async (path, opts) => {
        const p = String(path), method = (opts && opts.method) || 'GET';
        const ok = (b, status) => ({ok: true, status: status || 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (p.startsWith('/api/team-notices')) calls.push([method, p]);
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', userRole: role, operator: role !== 'viewer', admin, slack: true, teams: [], tags: []});
        if (p === '/api/integrations') return ok({edition: 'community', readOnly: !admin, plugins: [slack()]});
        if (p === '/api/integrations/custom-checks') return ok({readOnly: true, items: [], limits: {checks: 50, periodSeconds: 300}, choices: {}, presets: []});
        if (p === '/api/team-notices' && method === 'GET') {
          if (rows === null || data.fail) return {ok: false, status: 500, json: async () => ({})};
          if (role === 'viewer') return {ok: false, status: 403, json: async () => ({detail: 'no'})};
          return ok(data.rows);
        }
        const forget = /^\/api\/team-notices\/([^/]+)\/forget$/.exec(p);
        if (forget && method === 'POST') {
          data.rows = data.rows.map((n) => (n.id === forget[1] ? Object.assign({}, n, {forgottenAt: iso(0), forgottenBy: 'alice@example.com', active: false}) : n));
          return ok({id: forget[1]});
        }
        if (p.startsWith('/api/admin')) {
          if (!admin) return {ok: false, status: 403, json: async () => ({detail: 'no'})};
          if (p === '/api/admin/slack-redraw') return ok({running: false});
          if (p === '/api/admin/plugins') return ok({edition: 'community', secretsKey: 'generated', plugins: [slack()]});
          if (p.startsWith('/api/admin/custom-checks')) return ok({items: [], limits: {checks: 50, periodSeconds: 300}, choices: {}, presets: []});
          if (p === '/api/admin/notices') return ok({items: []});
          if (p.startsWith('/api/admin/settings')) return ok({items: [], rev: 1, refreshSeconds: 15});
          return ok([]);
        }
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  dom.window.__skopaxConfirm = async () => true;
  await wait(400);
  const doc = dom.window.document;
  return {w: dom.window, doc, errors, calls, data, toasts};
}

async function anOperatorSeesTheNoticesWithStateWindowScopeAndLinks() {
  //given
  const rows = [
    notice('a1'),
    notice('a2', {summary: 'Old maintenance', active: false, endsAt: iso(5), keptBy: 'bob@example.com'}),
    notice('a3', {state: 'offered', keptBy: null, by: 'carol@example.com', operator: false, active: false}),
  ];

  //when
  const {w, doc, errors} = await boot('operator', rows);
  const trs = [...doc.querySelectorAll('#team-notices tbody tr')];

  //then
  assert.strictEqual(trs.length, 3);
  assert.deepStrictEqual(trs.map((t) => t.querySelector('.state').textContent), ['Active now', 'Ended', 'Waiting for an operator to keep']);
  assert.deepStrictEqual([...trs[0].querySelectorAll('.sn-scope .tag')].map((c) => c.textContent), ['db-1', 'checkout-service']);
  assert.match(trs[0].querySelector('.when').textContent, / - /);
  assert.match(trs[1].querySelector('.sn-by').textContent, /alice/);
  assert.match(trs[1].querySelector('.sn-by').textContent, /kept by bob/);
  const link = trs[0].querySelector('a.slack-msg');
  assert.strictEqual(link.href, 'https://example.slack.com/archives/C1/pa1');
  assert.strictEqual(link.target, '_blank');
  assert.strictEqual(link.rel, 'noopener noreferrer');
  assert.ok(trs[0].querySelector('.sn-forget') && trs[1].querySelector('.sn-forget'), 'kept ones can be forgotten');
  assert.ok(!trs[2].querySelector('.sn-forget'), 'an offer has no Forget');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an operator sees each notice with its state, window, scope chips, who kept it and a safe Slack link';
}

async function aNoticeThatIsForgottenShowsAsForgottenWithoutAButton() {
  //given
  const {w, doc, errors} = await boot('operator', [notice('f1', {forgottenAt: iso(1), forgottenBy: 'bob@example.com', active: false})]);

  //then
  const tr = doc.querySelector('#team-notices tbody tr');
  assert.strictEqual(tr.querySelector('.state').textContent, 'Forgotten');
  assert.ok(!tr.querySelector('.sn-forget'));
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a forgotten notice reads Forgotten and has no Forget button';
}

async function aListThatCannotBeLoadedStaysHiddenWithoutANoise() {
  //given
  const {w, doc, errors, toasts} = await boot('operator', null);

  //then
  assert.strictEqual(doc.querySelector('#hist-notices').hidden, true);
  assert.strictEqual(toasts(), '');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a first load that fails leaves the section hidden and raises no toast';
}

async function noNoticesShowsTheEmptyState() {
  //given
  const {w, doc, errors} = await boot('operator', []);

  //then
  const empty = doc.querySelector('#team-notices tbody tr.empty');
  assert.ok(empty);
  assert.strictEqual(empty.textContent, 'No team notices in the last 7 days.');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'with no notices the list says so';
}

async function forgetCallsTheApiAndRefreshesTheList() {
  //given
  const {w, doc, calls, errors} = await boot('operator', [notice('g1')]);
  const before = calls.filter((c) => c[0] === 'GET').length;

  //when
  doc.querySelector('.sn-forget').click();
  await wait(200);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'POST'), [['POST', '/api/team-notices/g1/forget']]);
  assert.strictEqual(calls.filter((c) => c[0] === 'GET').length, before + 1, 'the list is read again');
  assert.strictEqual(doc.querySelector('#team-notices .state').textContent, 'Forgotten');
  assert.ok(!doc.querySelector('.sn-forget'));
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Forget posts once and the list is refreshed';
}

async function forgetDoesNothingWhenTheOperatorDeclines() {
  //given
  const {w, doc, calls} = await boot('operator', [notice('h1')]);
  w.__skopaxConfirm = async () => false;

  //when
  doc.querySelector('.sn-forget').click();
  await wait(150);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'POST'), []);
  assert.ok(doc.querySelector('.sn-forget'));
  w.close();
  return 'declining the confirmation sends nothing';
}

async function aViewerGetsNoNoticeSectionAndSendsNoRequest() {
  //given
  const {w, doc, calls, errors} = await boot('viewer', [notice('v1')]);

  //then
  assert.strictEqual(doc.querySelector('#hist-notices').hidden, true);
  assert.deepStrictEqual(calls, []);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees no notice list and nothing is requested';
}

async function noticeTextIsShownAsTextAndUnsafeLinksAreDropped() {
  //given
  const evil = '<img src=x onerror="window.__pwned=1"><b>bold</b>';
  const {w, doc, errors} = await boot('operator', [notice('x1', {summary: evil, scope: [evil], by: evil, permalink: 'javascript:window.__pwned=2'})]);

  //then
  const tr = doc.querySelector('#team-notices tbody tr');
  assert.strictEqual(tr.querySelector('.sn-sum').textContent, evil);
  assert.strictEqual(tr.querySelector('.sn-scope .tag').textContent, evil);
  assert.ok(!tr.querySelector('img') && !tr.querySelector('b'));
  assert.ok(!tr.querySelector('a'), 'a link that is not a Slack address is not drawn');
  assert.strictEqual(w.__pwned, undefined);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'summary, scope and sender are text, and a non-Slack permalink gets no link';
}

async function theHeadingHeadersStatesAndRefreshFailureAreTranslatedButNoticeTextIsNot() {
  //given
  const {w, doc, errors, data, toasts} = await boot('operator', [notice('t1', {summary: 'Active now'})], {tr: PACK.pack});
  const page = PACK.raw.page;

  //then
  const box = doc.querySelector('#hist-notices');
  assert.strictEqual(box.querySelector('h3').textContent, page['Team notices']);
  assert.deepStrictEqual([...box.querySelectorAll('th')].map((t) => t.textContent), [page.State, page.Window, page.Notice, page.By, page.Message]);
  assert.strictEqual(box.querySelector('.state').textContent, page['Active now']);
  assert.strictEqual(box.querySelector('.sn-forget').textContent, page.Forget);
  assert.strictEqual(box.querySelector('.sn-sum').textContent, 'Active now');

  //when
  data.fail = true;
  box.querySelector('.sn-forget').click();
  await wait(250);

  //then
  assert.match(toasts(), /ekip duyurular/);
  assert.ok(!/Not done/.test(toasts()), toasts());
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'headings, column headers, states and the refresh failure are translated by the real tr pack, and the notice text stays as written';
}

async function aSlackQueueRedrawSendsNoNoticeRequest() {
  //given
  const {w, calls, errors} = await boot('operator', [notice('q1')]);
  const before = calls.length;

  //when
  w.renderSlackQ();
  w.renderSlackQ();
  w.slackSections();
  await wait(150);

  //then
  assert.strictEqual(calls.length, before, 'no request after redraws');
  assert.strictEqual(w.document.querySelectorAll('#team-notices tbody tr').length, 1);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'redrawing the Slack queue paints the list from what is cached and reads nothing';
}

async function forgetDoesNothingWithoutAConfirmationDialog() {
  //given
  const {w, doc, calls} = await boot('operator', [notice('n1')]);
  w.__skopaxConfirm = undefined;

  //when
  doc.querySelector('.sn-forget').click();
  await wait(150);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'POST'), []);
  assert.ok(doc.querySelector('.sn-forget') && !doc.querySelector('.sn-forget').disabled);
  w.close();
  return 'with no confirmation dialog available Forget fails closed and sends nothing';
}

(async () => {
  for (const t of [aListThatCannotBeLoadedStaysHiddenWithoutANoise, anOperatorSeesTheNoticesWithStateWindowScopeAndLinks, aNoticeThatIsForgottenShowsAsForgottenWithoutAButton, noNoticesShowsTheEmptyState, forgetCallsTheApiAndRefreshesTheList, forgetDoesNothingWhenTheOperatorDeclines, aViewerGetsNoNoticeSectionAndSendsNoRequest, noticeTextIsShownAsTextAndUnsafeLinksAreDropped, theHeadingHeadersStatesAndRefreshFailureAreTranslatedButNoticeTextIsNot, aSlackQueueRedrawSendsNoNoticeRequest, forgetDoesNothingWithoutAConfirmationDialog]) {
    console.log('PASS ' + await t());
  }
  process.exit(0);
})().catch((e) => { console.error('FAIL ' + (e && e.stack || e)); process.exit(1); });
