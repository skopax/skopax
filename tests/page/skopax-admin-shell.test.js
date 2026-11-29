const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const svg = (doc, html) => { const box = doc.createElement('div'); box.innerHTML = html; return box.firstChild.outerHTML; };
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const EVIL = '<img src=x onerror=alert(1)>"\'';
const FEATURE_SRC = fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'features.py'), 'utf8');
const TABLE = [...FEATURE_SRC.matchAll(/Feature\('([a-z-]+)', '([a-z.-]+)', '([^']+)',\s*'([^']*)', '([a-z]+)'(?:, edition='([a-z]+)')?/g)].map((m) => ({id: m[1], key: m[2], label: m[3], help: m[4], icon: m[5], edition: m[6] || 'community'}));

function setting(key, group, label, extra) {
  return Object.assign({key, group, label, help: label + ' help', kind: 'bool', live: true, value: 'true', base: 'true', default: 'true', source: 'default', by: null, at: null}, extra || {});
}

function settings() {
  return [
    setting('investigate.model', 'Investigator', 'Card model', {kind: 'choice', value: 'claude-opus-5-5', base: 'claude-opus-5-5', default: 'claude-opus-5-5', choices: ['claude-opus-5-5', 'claude-sonnet-5-5']}),
    setting('slack.channel', 'Slack', 'Channel', {kind: 'text', value: 'C0123', base: '', default: '', source: 'admin', by: 'alice@example.com', at: iso(20)}),
    setting('access.public-read', 'Access', 'Read without login', {value: 'false', base: 'false', default: 'false'}),
    setting('access.session-hours', 'Access', 'Session length (h)', {kind: 'int', value: '12', base: '12', default: '12', low: 1, high: 720}),
    setting('core.investigator', 'Features', 'AI investigator'),
    setting('self-review.enabled', 'Features', 'Self-review', {value: 'false', base: 'false', default: 'false'}),
    setting('core.release-settle', 'Features', 'Release settle', {live: false}),
  ];
}

function features() {
  return TABLE.map((f) => {
    const off = ['public-read', 'self-review', 'langfuse-tracing', 'hide-attribution', 'semantic-search'].indexOf(f.id) >= 0;
    const locked = f.edition !== 'community';
    return {id: f.id, key: f.key, label: f.label, help: f.help, icon: f.icon, on: !off, stored: !off, locked, edition: f.edition, needs: [], restart: null, source: 'default',
      reason: locked ? f.label + ' needs the Enterprise edition.' : null};
  });
}

function plugins() {
  return {edition: 'community', secretsKey: 'env',
    plugins: [{id: 'acme', name: 'Acme metrics', state: 'ok', enabled: true, fields: [], instances: []}, {id: 'beta', name: 'Beta logs', state: 'ok', enabled: true, fields: [], instances: []},
      {id: 'gold', name: 'Gold board', state: 'locked', enabled: true, reason: 'Gold board needs the Enterprise edition of Skopax', fields: [], instances: []},
      {id: 'quiet', name: 'Quiet', state: 'ok', enabled: false, fields: [], instances: []}]};
}

async function boot(opts) {
  opts = opts || {};
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const admin = opts.admin !== false;
  const srv = {notices: opts.notices || [], history: opts.history || [], items: opts.items || settings(), features: features(), users: opts.users || []};
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + (opts.hash || '#t=anoms'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      Object.keys(opts.stored || {}).forEach((k) => w.localStorage.setItem(k, opts.stored[k]));
      w.fetch = async (p0, o) => {
        const p = String(p0), method = (o && o.method) || 'GET';
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const bad = (status, detail) => ({ok: false, status, json: async () => ({detail})});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', userRole: admin ? 'admin' : 'viewer', operator: admin, admin, teams: [], tags: []});
        if (p.startsWith('/api/admin')) {
          calls.push([method, p]);
          if (!admin) return bad(403, 'Admins only');
          if (p === '/api/admin/notices') return ok({items: srv.notices});
          if (p === '/api/admin/settings') return ok({items: srv.items, rev: 1, refreshSeconds: 15});
          if (p.startsWith('/api/admin/history')) return ok(srv.history);
          if (p === '/api/admin/features') return ok({edition: 'community', items: srv.features});
          if (p === '/api/admin/plugins') return ok(plugins());
          if (p === '/api/admin/anthropic-key') return ok({using: null, admin: false, config: false, unreadable: false, updatedBy: null, updatedAt: null, note: null});
          if (p === '/api/admin/users') return ok(srv.users);
          if (p === '/api/admin/tokens') return ok([]);
          if (p.startsWith('/api/admin/small-talk')) return bad(404, 'none');
        }
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    }});
  await wait(opts.settle || 300);
  return {dom, w: dom.window, doc: dom.window.document, errors, calls, srv};
}

const MAP = JSON.parse(/var SET_MAP = ([\s\S]*);\s*$/.exec(fs.readFileSync(path.join(path.dirname(TEMPLATE), 'static', 'settingpages.js'), 'utf8'))[1]);
const SHOWN = MAP.pages.filter((p) => p.id !== 'you-email');
const navRows = (doc) => [...doc.querySelectorAll('#set-nav a.tab')];
const currentIds = (doc) => [...doc.querySelectorAll('[aria-current="page"]')].map((a) => a.id);

async function theSettingsMenuGroupsEveryPageByTopic() {
  //given
  const {dom, doc, errors} = await boot({hash: '#t=settings/ai-guard'});
  const nav = doc.getElementById('set-nav');

  //then
  assert.ok(nav.matches('nav.adm-nav') && nav.getAttribute('aria-label') === 'Settings pages', 'one Settings pages navigation');
  assert.deepStrictEqual([...nav.querySelectorAll('.set-gh .g-t')].map((h) => h.textContent), MAP.groups.map((g) => g.label));
  assert.deepStrictEqual(navRows(doc).map((a) => [a.dataset.set, a.querySelector('.lbl').textContent]), SHOWN.map((p) => [p.id, p.label]), 'Email shows once the server can send mail');
  assert.deepStrictEqual(navRows(doc).map((a) => a.getAttribute('href')), SHOWN.map((p) => '#t=settings/' + p.id));
  assert.ok(!doc.getElementById('adm-shell').hidden && doc.getElementById('tab-settings').getAttribute('aria-current') === 'page');
  assert.strictEqual(doc.getElementById('crumb-page').textContent, 'Settings \u203a AI & Investigator \u203a Guard');
  assert.strictEqual(doc.getElementById('set-title').textContent, 'Guard');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'the Settings menu lists every page under its group, with its own link, and the crumb names the page';
}

async function aLinkOpensItsPageWithTheSettingsRowCurrentAndOtherTabsHideTheShell() {
  //given
  const {dom, doc, errors, calls} = await boot({hash: '#t=settings/access-sso'});

  //then
  assert.ok(!doc.getElementById('sp-access').hidden && !doc.getElementById('panel-settings').hidden, 'the link opens Access');
  assert.deepStrictEqual(currentIds(doc).sort(), ['set-tab-access-sso', 'tab-settings', 'user-btn'], 'the account button, the Settings row and the page are current');
  assert.strictEqual(doc.getElementById('crumb-page').textContent, 'Settings \u203a Access \u203a Single sign-on');
  assert.ok(calls.some((c) => c[1] === '/api/admin/users'), 'Access loads its users');

  //when
  doc.getElementById('tab-anoms').click();
  await wait(30);

  //then
  assert.ok(doc.getElementById('adm-shell').hidden && !doc.getElementById('panel-anoms').hidden, 'the settings shell hides on the board');
  assert.ok(!doc.getElementById('tab-settings').hasAttribute('aria-current'));
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a settings link opens its page with the Settings row current, and the shell hides on any other page';
}

async function theSettingsRowOpensTheLastPageAndTheFirstTimeTheAdminHome() {
  //given
  const fresh = await boot({hash: '#t=anoms'});
  const row = fresh.doc.getElementById('tab-settings');
  const first = row.getAttribute('href');

  //when
  row.click();
  await wait(60);

  //then
  assert.strictEqual(first, '#t=settings', 'the Settings row links to Settings itself');
  assert.strictEqual(fresh.w.SET_PAGE, 'ai-overview', 'the first time an admin lands on Overview & mode');
  assert.ok(!fresh.doc.getElementById('sp-ai-overview').hidden);
  fresh.dom.window.close();
  for (const id of ['ai-models', 'cards-tags', 'workspace-changes']) {
    //when
    const t = await boot({hash: '#t=settings/' + id});
    t.doc.getElementById('tab-anoms').click();
    await wait(20);
    t.doc.getElementById('tab-settings').click();
    await wait(60);

    //then
    assert.strictEqual(t.w.SET_PAGE, id, 'the Settings row goes back to ' + id);
    assert.strictEqual(t.w.localStorage.getItem('skopax-set-page'), id, 'and remembers it');
    assert.deepStrictEqual(t.errors, []);
    t.dom.window.close();
  }

  //when
  const back = await boot({hash: '#t=settings', stored: {'skopax-set-page': 'ai-guard'}});
  const bogus = await boot({hash: '#t=settings', stored: {'skopax-set-page': 'nothing'}});

  //then
  assert.strictEqual(back.w.SET_PAGE, 'ai-guard', 'a stored page opens after a reload');
  assert.strictEqual(bogus.w.SET_PAGE, 'ai-overview', 'a stored value that is not a page is ignored');
  back.dom.window.close(); bogus.dom.window.close();
  return 'the Settings row opens the last page, the admin home the first time, and a stored page that does not exist is ignored';
}

async function everySettingKeyOfASectionLandsOnItsOwnPageOnly() {
  //given
  const {dom, doc, errors} = await boot({hash: '#t=settings/slack-slack'});
  const keys = [...doc.querySelectorAll('#set-body .adm-row')].map((r) => r.dataset.key);

  //then
  assert.deepStrictEqual(keys, ['slack.channel'], 'only the settings this page owns');
  assert.ok(!doc.querySelector('#set-body .adm-row[data-key="access.session-hours"]'), 'no row of another page');
  assert.ok(!doc.querySelector('#set-body .adm-hist'), 'no Changes list on a settings page');
  assert.ok(!doc.getElementById('adm-find'), 'no filter box: the search opens a setting on its page');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a page shows only its own keys, with no filter box and no Changes list';
}

async function accessRowsInChangesAreNamedAndHaveNoRevert() {
  //given
  const history = [
    {id: 'a1', key: 'access', access: true, at: iso(3), by: 'Alice Moss', text: 'User Dana Gray created with the viewer role'},
    {id: 'h1', seq: 1, key: 'slack.channel', old: null, new: 'C0123', by: 'alice@example.com', at: iso(20)},
  ];

  //when
  const {dom, doc, errors} = await boot({hash: '#t=settings/workspace-changes', history});
  const rows = [...doc.querySelectorAll('#changes .adm-hist tbody tr')];

  //then
  assert.deepStrictEqual([...rows[0].children].slice(1, 4).map((c) => c.textContent), ['Alice Moss', 'People and access', 'User Dana Gray created with the viewer role']);
  assert.ok(!rows[0].querySelector('.adm-revert'), 'an access row has no Revert');
  assert.ok(!rows[0].textContent.includes('@'));
  assert.ok(rows[1].querySelector('.adm-revert'), 'a setting row keeps its Revert');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'an access row in Changes shows who, People and access and the change by name, with no Revert';
}

async function changesListsTheHistoryAndASecretRowHasNoRevert() {
  //given
  const history = [
    {id: 'h2', seq: 2, key: 'anthropic.api-key', old: null, new: 'set', by: 'alice@example.com', at: iso(5), secret: true},
    {id: 'h1', seq: 1, key: 'slack.channel', old: null, new: 'C0123', by: 'alice@example.com', at: iso(20)},
  ];
  const {dom, doc, errors, calls} = await boot({hash: '#t=settings/workspace-changes', history});
  const rows = [...doc.querySelectorAll('#changes .adm-hist tbody tr')];

  //then
  assert.ok(calls.some((c) => c[1] === '/api/admin/history?limit=200'), 'Changes asks for the latest 200 changes');
  assert.strictEqual(rows.length, 2);
  assert.ok(/not set/.test(rows[0].children[3].textContent) && /\bset\b/.test(rows[0].children[3].textContent.replace('not set', '')), 'the secret row says not set and set: ' + rows[0].children[3].textContent);
  assert.ok(!rows[0].querySelector('.adm-revert'), 'a secret row has no Revert');
  assert.ok(rows[1].querySelector('.adm-revert') && rows[1].children[2].textContent === 'Channel', 'a setting row is named and can be reverted');
  assert.ok(/2 changes/.test(doc.querySelector('#changes .adm-head').textContent), 'the head counts the changes');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'Changes lists the history; the AI key row reads not set to set and has no Revert';
}

async function noticesAreTextAndOnlyAWarningPutsADotOnTheSettingsRow() {
  //given
  const info = [{id: 'secret-key', level: 'info', text: 'Secrets are sealed with a generated key.'}];
  const warned = info.concat([{id: 'proxy', level: 'warn', text: EVIL, at: iso(3)}, {id: 'plugin:bad', level: 'warn', text: 'bad was not loaded: ' + EVIL}]);
  const calm = await boot({hash: '#t=anoms', notices: info});
  const loud = await boot({hash: '#t=settings/ai-overview', notices: warned});
  const strip = loud.doc.getElementById('adm-notices');
  const dot = (t) => t.doc.querySelector('#tab-settings .a-dot');

  //then
  assert.ok(calm.calls.some((c) => c[1] === '/api/admin/notices'), 'notices load for an admin on any page');
  assert.ok(dot(calm).hidden, 'an info notice alone puts no dot on the Settings row');
  assert.strictEqual(calm.doc.getElementById('adm-notices').textContent, info[0].text, 'but it is in the strip');
  assert.ok(!dot(loud).hidden && /2 warnings/.test(loud.doc.getElementById('tab-settings').title), 'warnings put a dot on the Settings row: ' + loud.doc.getElementById('tab-settings').title);
  assert.ok(!strip.hidden && strip.closest('#adm-shell') && strip.compareDocumentPosition(loud.doc.getElementById('panel-settings')) & loud.w.Node.DOCUMENT_POSITION_FOLLOWING, 'the strip sits above the settings page');
  assert.deepStrictEqual([...strip.querySelectorAll('.adm-notice')].map((n) => [n.dataset.id, n.classList.contains('k-warn')]), [['secret-key', false], ['proxy', true], ['plugin:bad', true]]);
  assert.strictEqual(strip.querySelectorAll('img').length, 0, 'a hostile notice text is never markup');
  assert.strictEqual(strip.querySelector('[data-id="proxy"] .adm-notice-t').textContent, EVIL);
  assert.strictEqual(strip.querySelector('[data-id="plugin:bad"] .adm-notice-t').textContent, 'bad was not loaded: ' + EVIL);

  //when
  const before = loud.calls.filter((c) => c[1] === '/api/admin/notices').length;
  loud.srv.notices = info;
  loud.w.setOpen('ai-providers');
  await wait(60);
  const after = loud.calls.filter((c) => c[1] === '/api/admin/notices').length;
  const cleared = dot(loud).hidden;
  loud.srv.notices = warned;
  loud.w.setOpen('workspace-changes');
  await wait(60);
  loud.w.setAdminAccess(false);
  await wait(20);

  //then
  assert.strictEqual(after, before + 1, 'each admin page asks for the notices again');
  assert.ok(cleared, 'and the dot goes once the warnings are gone');
  assert.ok(dot(loud).hidden && loud.doc.getElementById('adm-notices').hidden, 'losing the role clears the dot and the strip');
  assert.ok(!loud.doc.getElementById('panel-anoms').hidden, 'and leaves the admin pages');
  assert.deepStrictEqual(calm.errors.concat(loud.errors), []);
  calm.dom.window.close(); loud.dom.window.close();
  return 'notices show as text in one strip above every settings page, are fetched again on each page, and only a warning puts a dot on the Settings row';
}

async function aViewerSeesOnlyTheYouPagesAndAdminLinksFallBack() {
  //given
  const t = await boot({admin: false, hash: '#t=settings/ai-guard'});

  //then
  assert.ok(!t.doc.getElementById('panel-anoms').hidden && t.doc.getElementById('panel-settings').hidden && t.doc.getElementById('adm-shell').hidden, '#t=settings/ai-guard opens the board instead');
  assert.deepStrictEqual(navRows(t.doc).map((a) => a.dataset.set), ['you-appearance', 'you-account', 'integrations'], 'a signed-in viewer sees You and Integrations, nothing else');

  //when
  t.w.location.hash = '#t=changes';
  await wait(60);
  t.w.setOpen('ai-providers');
  await wait(30);

  //then
  assert.ok(t.doc.getElementById('panel-settings').hidden || t.w.SET_PAGE === 'you-appearance', 'no admin page opens');
  assert.ok(!t.doc.querySelector('#sp-workspace-changes:not([hidden]), #sp-ai-providers:not([hidden])'), 'no admin page section is shown');
  assert.deepStrictEqual(t.calls, [], 'and the admin API is never called');
  assert.deepStrictEqual(t.errors, []);
  t.dom.window.close();
  return 'a viewer sees only the You pages, an admin link falls back, and the admin API is never called';
}

async function theMenuIsAColumnOnWideContentAndASelectOnNarrow() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const rule = (text, sel) => (new RegExp('(^|\\n)\\s*' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}').exec(text) || [])[2] || '';
  const narrow = /@container content \(max-width: 899px\) \{\n([\s\S]*?)\n\}/.exec(css);

  //then
  assert.match(rule(css, '.adm-shell'), /grid-template-columns: 216px minmax\(0, 1fr\)/, 'a 216 px column beside the page');
  assert.match(rule(css, '.adm-nav'), /flex-direction: column/);
  assert.match(rule(css, '.set-pick-w'), /display: none/, 'the select is hidden while the column shows');
  assert.ok(narrow, 'the narrow rule follows the content width, not the window');
  assert.match(rule(narrow[1], '.adm-shell'), /grid-template-columns: minmax\(0, 1fr\)/, 'below 900 px the page takes the whole width');
  assert.match(rule(narrow[1], '.set-nav'), /display: none/, 'the column goes');
  assert.match(rule(narrow[1], '.set-pick-w'), /display: block/, 'and a select takes its place');
  return 'the menu is a 216 px column while the content is 900 px or wider, and a select below that';
}

async function theSelectOnNarrowListsTheSamePagesAndOpensOne() {
  //given
  const t = await boot({hash: '#t=settings/ai-overview'});
  const pick = t.doc.getElementById('set-pick');

  //when
  pick.value = 'cards-tags';
  pick.dispatchEvent(new t.w.Event('change', {bubbles: true}));
  await wait(60);

  //then
  assert.deepStrictEqual([...pick.querySelectorAll('option')].map((o) => o.value), navRows(t.doc).map((a) => a.dataset.set), 'the same pages as the column');
  assert.ok(SHOWN.every((p) => pick.querySelector('option[value="' + p.id + '"]')));
  assert.deepStrictEqual([...pick.querySelectorAll('optgroup')].map((g) => g.label), MAP.groups.map((g) => g.label));
  assert.strictEqual(t.w.SET_PAGE, 'cards-tags');
  assert.ok(!t.doc.getElementById('sp-cards-tags').hidden);
  assert.deepStrictEqual(t.errors, []);
  t.dom.window.close();
  return 'the select lists every page under its group and opens the one picked';
}

async function aShortTextWithLinesIsAMultiLineBoxAndAPlainOneStaysOneLine() {
  //given
  const items = settings().concat([setting('core.org-about', 'Investigator', 'About', {kind: 'text', value: 'Shop team', base: '', default: '', limit: 300, lines: 4}),
    setting('core.own-sites', 'Investigator', 'Your websites', {kind: 'text', value: 'example.com', base: '', default: '', limit: 300})]);
  const {dom, doc, errors} = await boot({hash: '#t=settings/ai-behaviour', items});

  //when
  const about = doc.querySelector('#set-body .adm-row[data-key="core.org-about"] textarea');
  const channel = doc.querySelector('#set-body .adm-row[data-key="core.own-sites"]');

  //then
  assert.ok(about, 'a text setting with lines is a text box');
  assert.strictEqual(about.getAttribute('rows'), '4');
  assert.strictEqual(about.getAttribute('maxlength'), '300');
  assert.strictEqual(about.value, 'Shop team');
  assert.ok(about.classList.contains('adm-long'), 'it takes the full width');
  assert.ok(!channel.querySelector('textarea') && channel.querySelector('input'), 'a plain short text stays one line');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a short text setting that asks for lines gets a 4-row full-width box, other short texts stay one line';
}

(async () => {
  console.log('PASS ' + await theSettingsMenuGroupsEveryPageByTopic());
  console.log('PASS ' + await aLinkOpensItsPageWithTheSettingsRowCurrentAndOtherTabsHideTheShell());
  console.log('PASS ' + await theSettingsRowOpensTheLastPageAndTheFirstTimeTheAdminHome());
  console.log('PASS ' + await everySettingKeyOfASectionLandsOnItsOwnPageOnly());
  console.log('PASS ' + await changesListsTheHistoryAndASecretRowHasNoRevert());
  console.log('PASS ' + await accessRowsInChangesAreNamedAndHaveNoRevert());
  console.log('PASS ' + await noticesAreTextAndOnlyAWarningPutsADotOnTheSettingsRow());
  console.log('PASS ' + await aViewerSeesOnlyTheYouPagesAndAdminLinksFallBack());
  console.log('PASS ' + await theMenuIsAColumnOnWideContentAndASelectOnNarrow());
  console.log('PASS ' + await theSelectOnNarrowListsTheSamePagesAndOpensOne());
  console.log('PASS ' + await aShortTextWithLinesIsAMultiLineBoxAndAPlainOneStaysOneLine());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
