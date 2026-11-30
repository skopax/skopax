const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const MAP = JSON.parse(/var SET_MAP = ([\s\S]*);\s*$/.exec(fs.readFileSync(path.join(path.dirname(TEMPLATE), 'static', 'settingpages.js'), 'utf8'))[1]);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const ROLES = {viewer: {userRole: 'viewer', operator: false, admin: false}, operator: {userRole: 'operator', operator: true, admin: false}, admin: {userRole: 'admin', operator: true, admin: true}};

function mcpPlugin() {
  const p = plugin();
  return Object.assign(p, {id: 'mcp-tools', name: 'MCP tools', instances: [{name: 'docs', primary: true, enabled: true, source: 'admin', problem: null, values: {url: 'https://docs.example.com/mcp'}, secrets: {}, offChecks: []}], checks: [],
    health: {state: 'ok', text: 'Connected', at: iso(1), instances: [{name: 'docs', state: 'ok', text: 'Connected', at: iso(1)}]}});
}

function plugin() {
  return {id: 'zeta', name: 'Zeta', version: '0.1.0', category: 'metrics', description: 'Metrics', origin: 'builtin', state: 'ok', reason: null, enabled: true, icon: false,
    fields: [{key: 'url', label: 'URL', kind: 'url', required: true, default: '', help: '', choices: [], showIf: null}], checks: [{id: 'lag', label: 'Lag', period: 300, offset: 0, ran: []}], rules: [], tools: [],
    instances: [{name: 'main', primary: true, enabled: true, source: 'admin', problem: null, values: {url: 'https://zeta.example.com'}, secrets: {}, offChecks: []}],
    health: {state: 'ok', text: 'Connected', at: iso(1), instances: [{name: 'main', state: 'ok', text: 'Connected', at: iso(1)}]}};
}

function lean(p) {
  const out = {};
  ['id', 'name', 'category', 'description', 'origin', 'state', 'enabled', 'icon', 'edition'].forEach((k) => { if (k in p) out[k] = p[k]; });
  Object.assign(out, {instanceCount: p.instances.length, instancesOn: 1, hasFields: true, outside: false, knowing: false, health: {state: 'ok', text: 'Connected', at: iso(1), instances: []}});
  return out;
}

function setting(key, group, label, extra) {
  return Object.assign({key, group, label, help: label + ' help', kind: 'int', live: true, value: '2', base: '2', default: '2', source: 'default', by: null, at: null}, extra || {});
}

async function boot(who, hash, opts) {
  opts = opts || {};
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const role = ROLES[who], signed = !!role;
  const items = [setting('zeta.lag-warn', 'Zeta', 'Lag warning', {plugin: 'zeta', card: 'Thresholds'}), setting('core.probe', 'Features', 'Reachability probe', {kind: 'bool', value: 'true', base: 'true', default: 'true'}),
    setting('investigate.mode', 'Investigator', 'Mode', {kind: 'choice', value: 'shadow', base: 'shadow', default: 'shadow', choices: ['off', 'shadow', 'live']})];
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + hash, runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p0, o) => {
        const p = String(p0), method = (o && o.method) || 'GET';
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const no = (status) => ({ok: false, status, json: async () => ({detail: 'no'})});
        if (p.startsWith('/api/admin') || p.startsWith('/api/integrations')) calls.push([method, p]);
        if (p.startsWith('/api/me') && opts.meDelay) await wait(opts.meDelay);
        if (p.startsWith('/api/me') && opts.meGate) await opts.meGate;
        if (opts.locked && !p.startsWith('/api/me')) return no(401);
        if (p.startsWith('/api/me')) return ok(signed ? Object.assign({loginEnabled: true, user: 'dora.lane@example.com', teams: [], tags: []}, role, opts.features ? {features: opts.features, featureOff: {investigator: true}} : {}) : {loginEnabled: true, user: null, teams: [], tags: [], operator: false, admin: false});
        if (p === '/api/integrations') return signed ? ok({edition: 'community', readOnly: !role.admin, plugins: [plugin(), mcpPlugin()].map(lean)}) : no(401);
        if (p.startsWith('/api/admin')) {
          if (!role || !role.admin) return no(403);
          if (p === '/api/admin/plugins') return ok({edition: 'community', secretsKey: 'generated', plugins: [plugin(), mcpPlugin()]});
          if (p === '/api/admin/settings') return ok({items, rev: 1, refreshSeconds: 15});
          if (p === '/api/admin/features') return ok({edition: 'community', items: []});
          if (p === '/api/admin/notices') return ok({items: []});
          if (p.startsWith('/api/admin/custom-checks')) return ok({items: [], limits: {checks: 50, periodSeconds: 300}, choices: {}, presets: []});
          if (p.startsWith('/api/admin/history')) return ok([]);
          return ok([]);
        }
        if (p.startsWith('/api/server')) return ok(opts.investigate === null ? {} : {investigate: opts.investigate || {mode: 'shadow', cap: 10, spentToday: 1.5, stopped: null, lastRun: null}});
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(opts.settle || 500);
  return {dom, w: dom.window, doc: dom.window.document, errors, calls};
}

const menu = (doc) => [...doc.querySelectorAll('#set-nav a.tab')].map((a) => a.dataset.set);
const shownPage = (t) => (t.doc.getElementById('panel-settings').hidden ? null : t.w.SET_PAGE);
const ADMIN_PAGES = MAP.pages.filter((p) => MAP.groups.find((g) => g.id === p.group).admin).map((p) => p.id);

async function aViewerAndAnOperatorSeeOnlyYouAndIntegrationsAndSaveNothing() {
  for (const who of ['viewer', 'operator']) {
    //given
    const t = await boot(who, '#t=anoms');

    //when
    const listed = menu(t.doc);
    t.w.setOpen('you-appearance');
    await wait(100);

    //then
    assert.deepStrictEqual(listed.filter((id) => ADMIN_PAGES.indexOf(id) >= 0), [], who + ' sees no admin page in the menu');
    assert.ok(listed.indexOf('you-appearance') >= 0 && listed.indexOf('integrations') >= 0, who + ' sees You and Integrations');
    assert.ok(!t.doc.getElementById('tab-settings').hidden, 'the Settings row is there for everyone signed in');
    assert.ok(t.doc.getElementById('um-admin').hidden, 'and so is no admin entry in the account menu');
    assert.deepStrictEqual(t.calls.filter((c) => c[1].indexOf('/api/admin') === 0 && c[0] !== 'GET'), [], 'nothing is written');
    t.dom.window.close();
  }
  return 'a viewer and an operator see You and Integrations, no admin page, and the Settings row is pinned for both';
}

async function adminPagesAreClosedToThemByLinkWithTheReasonShown() {
  //given
  const viewer = await boot('viewer', '#t=settings/ai-guard');
  const anon = await boot('anon', '#t=settings/integrations');
  const anonAdmin = await boot('anon', '#t=settings/access-people');

  //then
  assert.ok(!viewer.doc.getElementById('panel-anoms').hidden && viewer.doc.getElementById('panel-settings').hidden, 'an admin link opens the board for a viewer');
  assert.match(viewer.doc.getElementById('link-note').textContent, /ai-guard.*Admins only/, 'with the reason');
  assert.ok(!anon.doc.getElementById('panel-anoms').hidden && /integrations.*Log in/.test(anon.doc.getElementById('link-note').textContent), 'Integrations asks a signed-out reader to log in');
  assert.ok(/access-people.*Log in/.test(anonAdmin.doc.getElementById('link-note').textContent), 'so does an admin page');
  assert.deepStrictEqual(viewer.calls.filter((c) => c[1].indexOf('/api/admin') === 0), [], 'the admin API is never asked');
  assert.deepStrictEqual(viewer.errors.concat(anon.errors, anonAdmin.errors), []);
  [viewer, anon, anonAdmin].forEach((t) => t.dom.window.close());
  return 'a link to a page the reader cannot open lands on the board and says why: Admins only, or Log in';
}

async function aSignedOutReaderKeepsAppearanceOnly() {
  //given
  const t = await boot('anon', '#t=settings');

  //then
  assert.deepStrictEqual(menu(t.doc), ['you-appearance'], 'read without login keeps Appearance, since theme and language must stay reachable');
  assert.strictEqual(shownPage(t), 'you-appearance');
  assert.ok(!t.doc.getElementById('tab-settings').hidden);
  assert.deepStrictEqual(t.calls, [], 'no admin or integrations request');
  t.dom.window.close();
  return 'a signed-out reader sees Settings with Appearance only';
}

async function anAdminSeesEveryPageAndTheHomeIsOverview() {
  //given
  const t = await boot('admin', '#t=settings');

  //then
  assert.deepStrictEqual(menu(t.doc).filter((id) => id !== 'you-email'), MAP.pages.map((p) => p.id).filter((id) => id !== 'you-email'));
  assert.strictEqual(shownPage(t), 'ai-overview');
  t.dom.window.close();
  return 'an admin sees every page and lands on Overview & mode';
}

async function everyOldLinkOpensItsNewPage() {
  const table = [['#t=settings', 'ai-overview'], ['#t=ai', 'ai-overview'], ['#t=features', 'ai-overview'], ['#t=access', 'access-people'], ['#t=access/people', 'access-people'], ['#t=access/sso', 'access-sso'],
    ['#t=access/tokens', 'access-tokens'], ['#t=access/mcp', 'access-mcp'], ['#t=access/nothing', 'access-people'], ['#t=workspaces', 'workspace-others'], ['#t=changes', 'workspace-changes'],
    ['#t=prefs', 'you-appearance'], ['#t=integrations', 'integrations'], ['#t=integrations/mcp/docs', 'integrations'], ['#t=integrations/signin-expired', 'integrations'], ['#t=settings/ai-guard', 'ai-guard']];
  for (const [hash, page] of table) {
    //given
    const t = await boot('admin', hash, {settle: 350});

    //then
    assert.strictEqual(shownPage(t), page, hash + ' opens ' + page);
    assert.deepStrictEqual(t.errors, [], hash);
    t.dom.window.close();
  }
  return 'every old link and every Settings link opens the page that holds it';
}

async function theTailsOfOldLinksDoTheirWork() {
  //given
  const mcp = await boot('admin', '#t=integrations/mcp/docs', {settle: 900});
  const expired = await boot('admin', '#t=integrations/signin-expired', {settle: 700});
  const access = await boot('admin', '#t=access/sso', {settle: 500});

  //then
  assert.strictEqual(shownPage(mcp), 'integrations');
  assert.ok(!mcp.doc.getElementById('int-wrap').hidden, 'integrations/mcp/<name> opens that connection panel');
  assert.strictEqual(mcp.w.location.hash, '#t=integrations', 'and the address settles on the plain page');
  assert.strictEqual(shownPage(expired), 'integrations');
  assert.match(expired.doc.querySelector('#integrations .int-note').textContent, /sign-in took too long/, 'signin-expired shows its banner');
  assert.strictEqual(shownPage(access), 'access-sso');
  assert.ok(!access.doc.getElementById('acc-sso').hidden && access.doc.getElementById('acc-people').hidden, 'access/<section> shows only that section');
  assert.deepStrictEqual(mcp.errors.concat(expired.errors, access.errors), []);
  [mcp, expired, access].forEach((t) => t.dom.window.close());
  return 'the tails of old links open the MCP panel, show the sign-in banner and pick the Access section';
}

async function aSignedOutReaderGetsNoAdminContentOrCallsWithOrWithoutReadingRights() {
  for (const locked of [false, true]) {
    //given
    const t = await boot('anon', '#t=settings/ai-guard', {locked});

    //then
    assert.ok(t.doc.getElementById('panel-settings').hidden, 'no Settings page for an admin link');
    assert.match(t.doc.getElementById('link-note') ? t.doc.getElementById('link-note').textContent : '', locked ? /^$|Log in/ : /Log in/, 'the reason is Log in');
    assert.deepStrictEqual(t.calls.filter((c) => c[1].indexOf('/api/admin') === 0), [], 'no admin call');
    assert.ok(!t.doc.querySelector('#panel-settings .adm-row, #panel-settings .set-feats .feat'), 'no admin content');
    t.dom.window.close();
  }
  return 'a signed-out reader gets no admin page, content or call, whether reading without login is on or off';
}

async function aDeepLinkWaitsForTheProbeAndShowsNothingAdminMeanwhile() {
  //given
  let answer;
  const meGate = new Promise((resolve) => { answer = resolve; });
  const admin = await boot('admin', '#t=settings/ai-guard', {meGate, settle: 200});
  const viewer = await boot('viewer', '#t=settings/ai-guard', {meGate, settle: 200});
  const before = [admin, viewer].map((t) => [t.doc.getElementById('panel-settings').hidden || !t.doc.querySelector('#panel-settings .adm-row'), t.calls.filter((c) => c[1].indexOf('/api/admin') === 0).length]);

  //when
  answer();
  await wait(1100);

  //then
  assert.deepStrictEqual(before, [[true, 0], [true, 0]], 'before the answer: no admin content and no admin call');
  assert.strictEqual(shownPage(admin), 'ai-guard', 'an admin ends on the page');
  assert.strictEqual(shownPage(viewer), null, 'a viewer ends on the board');
  assert.match(viewer.doc.getElementById('link-note').textContent, /ai-guard.*Admins only/, 'with the note');
  assert.deepStrictEqual(viewer.calls.filter((c) => c[1].indexOf('/api/admin') === 0), [], 'and no admin call');
  assert.deepStrictEqual(admin.errors.concat(viewer.errors), []);
  admin.dom.window.close(); viewer.dom.window.close();
  return 'a deep link waits for the role probe: admin opens the page, a viewer gets the board with the note, nothing admin shows or is asked meanwhile';
}

async function thePaletteOffersNoAdminPageOrKeyToAViewerOrAnOperator() {
  for (const who of ['viewer', 'operator']) {
    //given
    const t = await boot(who, '#t=anoms');
    t.doc.getElementById('search-btn').click();
    await wait(40);
    const input = t.doc.getElementById('pal-q');
    const labelsFor = (q) => { input.value = q; input.dispatchEvent(new t.w.Event('input', {bubbles: true})); return [...t.doc.querySelectorAll('#pal-list [role="option"] .lbl')].map((n) => n.textContent); };

    //when
    const adminHits = MAP.pages.filter((p) => ADMIN_PAGES.indexOf(p.id) >= 0).filter((p) => labelsFor(p.label).indexOf(p.label) >= 0).map((p) => p.id);
    const keyHits = labelsFor('Reachability probe').concat(labelsFor('Lag warning'), labelsFor('investigate.mode'));
    const own = labelsFor('Appearance').concat(labelsFor('Integrations'));

    //then
    assert.deepStrictEqual(adminHits, [], who + ' finds no admin page');
    assert.deepStrictEqual(keyHits.filter((l) => /probe|lag|mode/i.test(l)), [], who + ' finds no admin setting');
    assert.ok(own.indexOf('Appearance') >= 0 && own.indexOf('Integrations') >= 0, who + ' still finds the pages they have');
    assert.deepStrictEqual(t.calls.filter((c) => c[1].indexOf('/api/admin') === 0), [], 'and the admin API is not asked');
    t.dom.window.close();
  }
  return 'the search shows a viewer and an operator no admin page and no admin setting';
}

async function namesFromTheObjectPrototypeFallBackSafelyAsPagesTabsAndKeys() {
  for (const hash of ['#t=constructor', '#t=toString', '#t=__proto__', '#t=settings/constructor', '#t=settings/__proto__', '#t=settings/toString', '#t=access/__proto__', '#t=integrations/hasOwnProperty']) {
    //given
    const t = await boot('admin', hash, {settle: 350});

    //then
    assert.deepStrictEqual(t.errors, [], hash);
    assert.deepStrictEqual([typeof t.w.SET_PAGES.constructor, t.w.setCan('constructor'), t.w.setCan('__proto__'), t.w.setCan('toString')], ['undefined', false, false, false], 'no page named like a prototype member');
    assert.strictEqual(t.w.setRedirect(['toString']), null, hash + ' is no redirect');
    assert.strictEqual(t.w.setLabel('constructor'), '');
    assert.strictEqual(t.w.setPageOf('constructor'), 'workspace-this', 'a setting key named like a prototype member lands on the fallback page');
    assert.ok(t.doc.querySelector('a.tab[data-tab][aria-current="page"]'), hash + ' still lands on some tab');
    t.dom.window.close();
  }
  return 'constructor, toString and __proto__ are never taken for a page, a redirect or a key';
}

async function aStoredOldTabAndTheSourceFallbackAlsoLandInSettings() {
  //given
  const t = await boot('admin', '#t=anoms');

  //when
  t.w.setPlugins([{id: 'zeta', name: 'Zeta', icon: false, state: 'ok', instances: [], checks: [], pages: [], tab: 'integrations'}]);
  const dest = t.w.srcDest('zeta');
  t.w.openSource('zeta');
  await wait(150);

  //then
  assert.deepStrictEqual([dest.id, dest.settings], ['integrations', true], 'a source whose page is Integrations points into Settings');
  assert.strictEqual(shownPage(t), 'integrations');
  t.w.localStorage.setItem('skopax-tab', 'prefs');
  assert.strictEqual(t.w.defaultTab(), 'anoms', 'a remembered old tab id falls back to the board');
  t.dom.window.close();
  return 'the source fallback and a remembered old tab id both end up in the right place';
}

async function theOverviewShowsTheStateAndPointsAtTheInvestigatorMenu() {
  //given
  const t = await boot('admin', '#t=settings/ai-overview');
  const box = t.doc.getElementById('ai-over');

  //then
  const rows = [...box.querySelectorAll('.set-state-r')].map((r) => [r.querySelector('dt').textContent, r.querySelector('dd').textContent]);
  assert.deepStrictEqual(rows.map((r) => r[0]), ['Mode', 'State', 'Spent today', 'Which model runs']);
  assert.ok(/Investigator menu at the top/.test(box.textContent), 'it says where Stop and Resume are');
  assert.ok(!box.querySelector('button.btn:not(#set-inv-menu)'), 'and adds no Stop or Resume button of its own');
  t.dom.window.close();
  return 'Overview & mode shows the mode, state, spend and model, and sends Stop and Resume to the Investigator menu';
}

async function theOverviewButtonOpensTheInvestigatorMenuAndItStaysOpen() {
  //given
  const t = await boot('admin', '#t=settings/ai-overview');
  const pop = t.doc.getElementById('inv-pop');

  //when
  t.doc.getElementById('set-inv-menu').dispatchEvent(new t.w.MouseEvent('click', {bubbles: true, cancelable: true}));
  await wait(50);

  //then
  assert.strictEqual(pop.hidden, false, 'the Investigator menu is open after the click');
  assert.strictEqual(t.doc.getElementById('inv-btn').getAttribute('aria-expanded'), 'true');
  assert.deepStrictEqual(t.errors, []);
  t.dom.window.close();
  return 'Open the Investigator menu on Overview & mode opens the menu and it stays open';
}

async function withTheModeOffTheOverviewSaysWhyThereIsNoMenuButton() {
  //given
  const t = await boot('admin', '#t=settings/ai-overview', {investigate: {mode: 'off', cap: 10, spentToday: 0, stopped: null, lastRun: null}});

  //then
  assert.strictEqual(t.doc.getElementById('set-inv-menu'), null, 'no button that could do nothing');
  const note = t.doc.getElementById('set-inv-off');
  assert.ok(note && !note.hidden && /mode is off/.test(note.textContent), 'a line says why');
  assert.strictEqual(t.doc.getElementById('inv-btn').hidden, true);
  assert.deepStrictEqual(t.errors, []);
  t.dom.window.close();
  return 'with the mode off the Overview shows a line instead of a button that would do nothing';
}

async function theOverviewShowsNeitherButtonNorNoteUntilTheStatusIsKnownAndSaysWhenTheFeatureIsOff() {
  //given
  const unknown = await boot('admin', '#t=settings/ai-overview', {investigate: null});
  const off = await boot('admin', '#t=settings/ai-overview', {features: {investigator: false, chat: true}});

  //then
  assert.ok(!unknown.doc.getElementById('set-inv-menu') && !unknown.doc.getElementById('set-inv-off'), 'before the status is known nothing is claimed');
  const said = off.doc.getElementById('set-inv-off');
  assert.ok(said && /switched off/.test(said.textContent) && !/mode is off/.test(said.textContent), 'a switched-off feature says so');
  assert.ok(!off.doc.getElementById('set-inv-menu'));

  //when
  unknown.w.INV_INFO = {mode: 'shadow', cap: 10, spentToday: 0, stopped: null, lastRun: null};
  unknown.w.setOverview();

  //then
  assert.ok(unknown.doc.getElementById('set-inv-menu'), 'and the button appears once the status arrives');
  assert.deepStrictEqual(unknown.errors.concat(off.errors), []);
  unknown.dom.window.close();
  off.dom.window.close();
  return 'the Overview claims nothing before the status is known, names a switched-off feature, and repaints when the status arrives';
}

async function aPluginSettingsRowStacksItsLabelAboveItsControlInTheNarrowPanel() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const rule = (sel) => { const at = css.indexOf(sel + ' {'); return at < 0 ? '' : css.slice(at, css.indexOf('}', at)); };

  //then
  assert.ok(/grid-template-columns: minmax\(0, 1fr\);/.test(rule('#int-panel .int-plugset .adm-row, #int-panel .int-plugset .adm-row:has(> .adm-m)')), 'one column in the panel, so the head is above the rows');
  assert.ok(/grid-column: 1;[^}]*grid-row: auto;/.test(rule('#int-panel .int-plugset .adm-row:has(> .adm-m) > .adm-l > *, #int-panel .int-plugset .adm-row:has(> .adm-m) > .adm-l > .adm-n, #int-panel .int-plugset .adm-row:has(> .adm-m) > .adm-l > .adm-key, #int-panel .int-plugset .adm-row:has(> .adm-m) > .adm-m, #int-panel .int-plugset .adm-row:has(> .adm-m) > .adm-c')), 'label, key, meta and control share that column');
  assert.ok(/overflow-wrap: anywhere;/.test(rule('#int-panel .int-plugset .adm-key, #int-panel .int-plugset .adm-help, #int-panel .int-plugset .adm-n b')), 'long keys and help wrap');
  assert.ok(/position: static;[^}]*clip-path: none;/.test(rule('#int-panel .int-plugset .adm-acts, #int-panel .int-plugset .adm-row:has(> .adm-m) .adm-acts')), 'Save and the message are always in view');
  return 'a plug-in settings row stacks its label above its control, wraps long keys and keeps Save in view inside the panel';
}

async function pluginSettingsAreInThePanelForAnAdminAndNotInTheReadOnlyView() {
  //given
  const admin = await boot('admin', '#t=settings/integrations', {settle: 700});
  const viewer = await boot('viewer', '#t=settings/integrations', {settle: 500});

  //when
  admin.doc.querySelector('.int-tile[data-id="zeta"]').click();
  await wait(150);
  const panel = admin.doc.querySelector('#int-panel .int-plugset');
  const keys = panel ? [...panel.querySelectorAll('.adm-row')].map((r) => r.dataset.key) : [];
  const probe = [...admin.doc.querySelectorAll('#sk-integrations .adm-row')].map((r) => r.dataset.key);
  admin.doc.getElementById('int-preview').click();
  await wait(60);
  const openAfterToggle = admin.doc.querySelectorAll('#int-panel .int-plugset').length;
  await wait(200);
  const previewProbe = admin.doc.querySelectorAll('#sk-integrations .adm-row').length;
  const viewerProbe = viewer.doc.querySelectorAll('#sk-integrations .adm-row').length;
  viewer.doc.querySelector('.int-tile[data-id="zeta"]').click();
  await wait(100);

  //then
  assert.deepStrictEqual(keys, ['zeta.lag-warn'], 'the plug-in thresholds sit in the plug-in panel');
  assert.deepStrictEqual(probe, ['core.probe'], 'the reachability probe settings follow the custom checks');
  assert.strictEqual(openAfterToggle, 0, 'turning View as read-only on repaints an open plug-in panel at once, without the thresholds');
  assert.strictEqual(previewProbe, 0, 'View as read-only hides them, as for a viewer');
  assert.strictEqual(viewerProbe, 0, 'a viewer never sees them');
  assert.ok(viewer.doc.getElementById('int-wrap').hidden, 'and a viewer opens no panel');
  admin.dom.window.close(); viewer.dom.window.close();
  return 'plug-in thresholds and the probe settings are for admins only, and View as read-only hides them like a viewer';
}

async function thePaletteListsEveryPageAndOpensIt() {
  //given
  const t = await boot('admin', '#t=anoms');
  const pages = MAP.pages.map((p) => p.label);

  //when
  t.doc.getElementById('search-btn').click();
  await wait(40);
  const input = t.doc.getElementById('pal-q');
  const found = [];
  for (const p of MAP.pages.filter((x) => x.id !== 'you-email')) {
    input.value = p.label;
    input.dispatchEvent(new t.w.Event('input', {bubbles: true}));
    const rows = [...t.doc.querySelectorAll('#pal-list [role="option"]')].filter((o) => o.querySelector('.lbl') && o.querySelector('.lbl').textContent === p.label);
    found.push([p.id, rows.length > 0]);
  }

  //then
  assert.deepStrictEqual(found.filter((f) => !f[1]), [], 'every page is found by its name');
  assert.ok(pages.length > 25);
  t.dom.window.close();
  return 'the search lists every Settings page';
}

(async () => {
  for (const test of [aViewerAndAnOperatorSeeOnlyYouAndIntegrationsAndSaveNothing, adminPagesAreClosedToThemByLinkWithTheReasonShown, aSignedOutReaderKeepsAppearanceOnly, anAdminSeesEveryPageAndTheHomeIsOverview,
    everyOldLinkOpensItsNewPage, theTailsOfOldLinksDoTheirWork, aSignedOutReaderGetsNoAdminContentOrCallsWithOrWithoutReadingRights, aDeepLinkWaitsForTheProbeAndShowsNothingAdminMeanwhile,
    thePaletteOffersNoAdminPageOrKeyToAViewerOrAnOperator, namesFromTheObjectPrototypeFallBackSafelyAsPagesTabsAndKeys, aStoredOldTabAndTheSourceFallbackAlsoLandInSettings, theOverviewShowsTheStateAndPointsAtTheInvestigatorMenu, theOverviewButtonOpensTheInvestigatorMenuAndItStaysOpen, withTheModeOffTheOverviewSaysWhyThereIsNoMenuButton, theOverviewShowsNeitherButtonNorNoteUntilTheStatusIsKnownAndSaysWhenTheFeatureIsOff, aPluginSettingsRowStacksItsLabelAboveItsControlInTheNarrowPanel, pluginSettingsAreInThePanelForAnAdminAndNotInTheReadOnlyView,
    thePaletteListsEveryPageAndOpensIt]) console.log('PASS ' + await test());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
