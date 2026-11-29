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
const NEEDS_SSO = 'Needs single sign-on (the SSO_* settings in the environment).';
const RESTART = 'Turning it on takes effect after a restart.';
const LOCKED = 'Hide "powered by Skopax" needs the Enterprise edition.';
const REFUSED = 'MCP server needs single sign-on first.';

function features() {
  return TABLE.map((f) => {
    const off = ['public-read', 'self-review', 'langfuse-tracing', 'hide-attribution', 'mcp', 'semantic-search'].indexOf(f.id) >= 0;
    const locked = f.edition !== 'community';
    return {id: f.id, key: f.key, label: f.label, help: f.help, icon: f.icon, on: !off, stored: !off, locked, edition: f.edition,
      needs: f.id === 'mcp' ? [NEEDS_SSO] : [], restart: f.id === 'slack-listener' ? RESTART : null, source: 'default', reason: locked ? LOCKED : null};
  });
}

function settings() {
  const row = (key, label, extra) => Object.assign({key, group: 'Features', label, help: label + ' help', kind: 'bool', live: true, value: 'true', base: 'true', default: 'true', source: 'default', by: null, at: null}, extra || {});
  return [row('core.investigator', 'AI investigator'), row('core.release-settle', 'Release settle', {live: false}), row('core.assign-dm', 'Assignee message'), row('self-review.enabled', 'Self-review', {value: 'false', base: 'false', default: 'false'}),
    row('access.public-read', 'Read without login', {group: 'Access', value: 'false', base: 'false', default: 'false'}), row('slack.channel', 'Channel', {group: 'Slack', kind: 'text', value: '', base: '', default: ''})];
}

async function boot(opts) {
  opts = opts || {};
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const srv = {features: opts.features || features(), items: settings(), hold: null, gates: {}, stale: null, slow: null};
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + (opts.hash || '#t=settings/ai-overview'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p0, o) => {
        const p = String(p0), method = (o && o.method) || 'GET', body = o && o.body ? JSON.parse(o.body) : null;
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const bad = (status, detail) => ({ok: false, status, json: async () => ({detail})});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', userRole: 'admin', operator: true, admin: true, teams: [], tags: []});
        if (p.startsWith('/api/admin')) {
          calls.push([method, p, body]);
          if (p.startsWith('/api/admin/features/') && method === 'PUT') {
            if (srv.hold) await srv.hold;
            const id = decodeURIComponent(p.split('/').pop());
            if (srv.gates[id]) await srv.gates[id];
            if (id === 'mcp' && body.on) return bad(409, REFUSED);
            if (body.on && srv.features.find((f) => f.id === id).locked) return bad(409, LOCKED);
            srv.features = srv.features.map((f) => f.id === id ? Object.assign({}, f, {on: body.on && !f.locked, stored: body.on}) : f);
            if (id === 'investigator') srv.features = srv.features.map((f) => f.id === 'chat' ? Object.assign({}, f, {needs: body.on ? [] : ['Needs the AI investigator: it is off or not set up (Settings \u203a AI & Investigator \u203a Overview & mode).']}) : f);
            return ok(srv.features.find((f) => f.id === id));
          }
          if (p === '/api/admin/features') {
            const items = JSON.parse(JSON.stringify(srv.stale || srv.features)), slow = srv.slow;
            srv.slow = null;
            if (slow) await slow;
            return ok({edition: 'community', items});
          }
          if (p === '/api/admin/settings' && method === 'GET') return ok({items: srv.items, rev: 1, refreshSeconds: 15});
          if (p === '/api/admin/settings' && method === 'PUT') {
            srv.items = srv.items.map((i) => i.key === body.key ? Object.assign({}, i, {value: body.value, source: 'admin', by: 'alice@example.com', at: iso(0)}) : i);
            return ok({item: srv.items.find((i) => i.key === body.key), change: {}});
          }
          if (p.startsWith('/api/admin/history')) return ok([]);
          if (p === '/api/admin/notices') return ok({items: []});
          if (p === '/api/admin/plugins') return ok({plugins: []});
          return bad(404, 'none');
        }
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    }});
  await wait(300);
  return {dom, w: dom.window, doc: dom.window.document, errors, calls, srv};
}

const card = (doc, id) => {
  const own = () => doc.querySelector('#set-body .feat[data-id="' + id + '"]');
  if (!own()) { const w = doc.defaultView, f = TABLE.find((x) => x.id === id); w.setOpen(w.setPageOf(f.key)); }
  return own();
};
const puts = (calls, id) => calls.filter((c) => c[0] === 'PUT' && c[1] === '/api/admin/features/' + id).map((c) => c[2]);
const gate = (srv, id) => { let open; srv.gates[id] = new Promise((r) => { open = r; }); return () => { delete srv.gates[id]; open(); }; };
const sw = (doc, id) => card(doc, id).querySelector('[role="switch"]');

async function everyFeatureHasOneCardOnItsOwnPageWithNeedsTheRestartNoteAndTheLock() {
  //given
  const {dom, w, doc, errors} = await boot();
  const where = {};
  const on = ['public-read', 'self-review', 'langfuse-tracing', 'hide-attribution', 'mcp', 'semantic-search'];

  //when
  for (const f of TABLE) {
    const page = w.setPageOf(f.key);
    w.setOpen(page);
    await wait(120);
    const cards = [...doc.querySelectorAll('#set-body .feat')].filter((c) => !c.closest('[hidden]'));
    const own = cards.filter((c) => c.dataset.id === f.id);
    (where[page] = where[page] || []).push(f.id);

    //then
    assert.strictEqual(own.length, 1, f.id + ' has exactly one card on ' + page);
    const c = own[0];
    assert.strictEqual(c.querySelector('.feat-l').textContent, f.label);
    assert.strictEqual(c.querySelector('.feat-i svg').outerHTML, svg(doc, w.navIcon(f.icon)), 'each card has its icon tile');
    assert.strictEqual(c.querySelector('.feat-h').textContent, f.help);
    assert.strictEqual(c.querySelector('[role="switch"]').getAttribute('aria-checked'), String(on.indexOf(f.id) < 0), f.id);
    assert.strictEqual(c.querySelector('[role="switch"]').getAttribute('aria-label'), f.label, 'every switch is named by its feature');
  }
  assert.ok(Object.keys(where).length >= 8, 'the switches sit on many topic pages: ' + Object.keys(where).join(', '));
  w.setOpen('access-mcp'); await wait(120);
  assert.deepStrictEqual([...card(doc, 'mcp').querySelectorAll('.feat-need')].map((n) => n.textContent), [NEEDS_SSO], 'a missing need is a pill');
  w.setOpen('slack-slack'); await wait(120);
  assert.strictEqual(card(doc, 'slack-listener').querySelector('.feat-restart').textContent, RESTART, 'the restart note shows');
  w.setOpen('workspace-this'); await wait(120);
  const lock = card(doc, 'hide-attribution');
  assert.strictEqual(lock.querySelector('.feat-ed').textContent, 'Enterprise', 'the locked card has the Enterprise badge');
  assert.ok(lock.classList.contains('locked'));
  assert.strictEqual(sw(doc, 'hide-attribution').getAttribute('aria-disabled'), 'true', 'and a disabled switch');
  assert.strictEqual(sw(doc, 'hide-attribution').title, LOCKED, 'whose title is the reason');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'every feature has one card on its own page with its icon, help, needs pill, restart note, and an Enterprise badge and disabled switch titled with the reason on the locked one';
}

async function aToggleSendsTheChoiceAndTheCountFollows() {
  //given
  const {dom, w, doc, errors, calls, srv} = await boot();
  let release;
  srv.hold = new Promise((r) => { release = r; });

  //when
  sw(doc, 'investigator').click();
  await wait(10);
  const during = [sw(doc, 'investigator').getAttribute('aria-checked'), sw(doc, 'investigator').getAttribute('aria-busy')];
  sw(doc, 'investigator').click();
  await wait(10);
  srv.hold = null;
  release();
  await wait(60);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT'), [['PUT', '/api/admin/features/investigator', {on: false}]], 'one PUT with the new state, and a second click while it runs sends nothing');
  assert.deepStrictEqual(during, ['false', 'true'], 'the switch moves at once and is busy until the answer');
  assert.strictEqual(sw(doc, 'investigator').getAttribute('aria-checked'), 'false');
  assert.ok(!sw(doc, 'investigator').hasAttribute('aria-busy'));
  assert.deepStrictEqual([...card(doc, 'chat').querySelectorAll('.feat-need')].map((n) => n.textContent), ['Needs the AI investigator: it is off or not set up (Settings \u203a AI & Investigator \u203a Overview & mode).'], 'the other cards show their new needs');
  assert.strictEqual(card(doc, 'investigator').querySelector('.feat-msg').textContent, 'Turned off');

  //when
  sw(doc, 'public-read').click();
  await wait(60);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT').map((c) => c.slice(1)).slice(-1), [['/api/admin/features/public-read', {on: true}]]);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a click sends PUT /api/admin/features/<id> with on, a second click waits, and the Features count and the other cards follow';
}

async function aRefusalPutsTheSwitchBackAndALockedOneSendsNothing() {
  //given
  const {dom, doc, errors, calls} = await boot();

  //when
  sw(doc, 'mcp').click();
  await wait(60);
  sw(doc, 'hide-attribution').click();
  await wait(40);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT').map((c) => c.slice(1)), [['/api/admin/features/mcp', {on: true}]], 'the locked switch sends nothing');
  assert.strictEqual(sw(doc, 'mcp').getAttribute('aria-checked'), 'false', 'a 409 puts the switch back');
  assert.strictEqual(card(doc, 'mcp').querySelector('.feat-msg').textContent, REFUSED, 'and shows the server text under the card');
  assert.ok(card(doc, 'mcp').querySelector('.feat-msg').classList.contains('bad'));
  assert.strictEqual(sw(doc, 'hide-attribution').getAttribute('aria-checked'), 'false');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a 409 puts the switch back and shows its text under the card; a locked switch sends nothing';
}

async function aLockedFeatureStoredOnCanOnlyBeSwitchedOff() {
  //given
  const stale = features().map((f) => f.id === 'hide-attribution' ? Object.assign({}, f, {stored: true}) : f);
  const {dom, doc, errors, calls} = await boot({features: stale});
  const first = {checked: sw(doc, 'hide-attribution').getAttribute('aria-checked'), disabled: sw(doc, 'hide-attribution').hasAttribute('aria-disabled'), title: sw(doc, 'hide-attribution').title,
    note: (card(doc, 'hide-attribution').querySelector('.feat-stale') || {}).textContent, badge: card(doc, 'hide-attribution').querySelector('.feat-ed').textContent};

  //when
  sw(doc, 'hide-attribution').setAttribute('aria-checked', 'false');
  sw(doc, 'hide-attribution').click();
  await wait(60);
  const after = {checked: sw(doc, 'hide-attribution').getAttribute('aria-checked'), disabled: sw(doc, 'hide-attribution').getAttribute('aria-disabled'), title: sw(doc, 'hide-attribution').title, note: !!card(doc, 'hide-attribution').querySelector('.feat-stale')};
  sw(doc, 'hide-attribution').click();
  await wait(40);

  //then
  assert.deepStrictEqual(first, {checked: 'true', disabled: false, title: LOCKED, note: 'Still saved as on from an earlier edition, where it has no effect: switch it off to clear it.', badge: 'Enterprise'}, 'a locked feature stored on shows the stored value, stays switchable and says why');
  assert.deepStrictEqual(puts(calls, 'hide-attribution'), [{on: false}], 'one click sends off, whatever the switch says, and nothing after that');
  assert.deepStrictEqual(after, {checked: 'false', disabled: 'true', title: LOCKED, note: false}, 'then it is locked and disabled like any locked switch');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a locked feature stored on is painted from the stored value and can only be switched off: one literal {on: false}, then the switch is disabled';
}

async function noPagePathSendsOnForALockedFeature() {
  //given
  const {dom, w, doc, errors, calls} = await boot();

  //when
  sw(doc, 'hide-attribution').click();
  sw(doc, 'hide-attribution').dispatchEvent(new w.KeyboardEvent('keydown', {key: ' ', bubbles: true}));
  sw(doc, 'hide-attribution').removeAttribute('aria-disabled');
  sw(doc, 'hide-attribution').setAttribute('aria-checked', 'false');
  sw(doc, 'hide-attribution').click();
  await wait(40);
  const stored = await boot({features: features().map((f) => f.id === 'hide-attribution' ? Object.assign({}, f, {stored: true}) : f)});
  sw(stored.doc, 'hide-attribution').click();
  sw(stored.doc, 'hide-attribution').click();
  await wait(60);
  sw(stored.doc, 'hide-attribution').removeAttribute('aria-disabled');
  sw(stored.doc, 'hide-attribution').click();
  await wait(40);

  //then
  assert.deepStrictEqual(puts(calls, 'hide-attribution'), [], 'a locked switch stored off sends nothing, even with its attributes changed');
  assert.deepStrictEqual(puts(stored.calls, 'hide-attribution'), [{on: false}], 'stored on, it sends one off and never on');
  assert.ok(calls.concat(stored.calls).every((c) => !(c[0] === 'PUT' && /hide-attribution/.test(c[1]) && c[2] && c[2].on === true)), 'no {on: true} for the locked feature from any click');
  assert.deepStrictEqual(errors.concat(stored.errors), []);
  dom.window.close(); stored.dom.window.close();
  return 'no click, key or tampered attribute on a locked switch ever sends {on: true}';
}

async function aStaleReadAfterAToggleDoesNotFlipTheSwitchBack() {
  //given
  const {dom, w, doc, errors, srv} = await boot();
  srv.stale = features();

  //when
  sw(doc, 'investigator').click();
  await wait(60);
  const held = [sw(doc, 'investigator').getAttribute('aria-checked'), card(doc, 'investigator').querySelector('.feat-msg').textContent];
  doc.defaultView.setOpen('ai-providers');
  await wait(30);
  doc.defaultView.setOpen('ai-overview');
  await wait(60);
  const reopened = sw(doc, 'investigator').getAttribute('aria-checked');
  srv.stale = null;
  doc.defaultView.setOpen('ai-providers');
  await wait(30);
  doc.defaultView.setOpen('ai-overview');
  await wait(60);
  const agreed = JSON.parse(w.eval('JSON.stringify(Object.keys(FEAT_HELD))'));
  w.FEAT_HOLD_MS = 0;
  srv.stale = features();
  sw(doc, 'push').click();
  await wait(60);

  //then
  assert.deepStrictEqual(held, ['false', 'Turned off'], 'a read from a pod that has not seen the change yet does not flip the switch back');
  assert.strictEqual(reopened, 'false', 'nor does reopening Features while that pod is behind');
  assert.deepStrictEqual(agreed, [], 'once a read agrees, the page drops what it held');
  assert.strictEqual(sw(doc, 'push').getAttribute('aria-checked'), 'true', 'after the hold time a read wins again, so a change made elsewhere shows');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'after a toggle the PUT answer wins for that card over a stale read, until a read agrees or the 15 s hold ends';
}

async function aCardStaysBusyWhileAnotherCardFinishes() {
  //given
  const {dom, doc, errors, calls, srv} = await boot();
  const openPush = gate(srv, 'push'), openChat = gate(srv, 'chat');

  //when
  sw(doc, 'push').click();
  sw(doc, 'chat').click();
  await wait(10);
  openPush();
  await wait(60);
  const during = [sw(doc, 'chat').getAttribute('aria-checked'), sw(doc, 'chat').getAttribute('aria-busy'), sw(doc, 'push').getAttribute('aria-checked')];
  sw(doc, 'chat').click();
  await wait(10);
  openChat();
  await wait(60);

  //then
  assert.deepStrictEqual(during, ['false', 'true', 'false'], 'the chat switch stays off and busy while the push answer repaints the grid');
  assert.deepStrictEqual(puts(calls, 'chat'), [{on: false}], 'two quick clicks give one PUT');
  assert.deepStrictEqual(puts(calls, 'push'), [{on: false}]);
  assert.strictEqual(sw(doc, 'chat').getAttribute('aria-checked'), 'false');
  assert.ok(!sw(doc, 'chat').hasAttribute('aria-busy'));
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a card stays busy, and a second click sends nothing, while another card\'s answer repaints the grid';
}

async function anAnswerThatLandsAfterALogoutHoldsAndSaysNothing() {
  //given
  const {dom, w, doc, errors, srv} = await boot();
  const openPush = gate(srv, 'push'), openMcp = gate(srv, 'mcp');
  sw(doc, 'push').click();
  sw(doc, 'mcp').click();
  await wait(10);

  //when
  w.setAdminAccess(false);
  w.setAdminAccess(true);
  openPush();
  openMcp();
  await wait(60);

  //then
  const left = JSON.parse(w.eval('JSON.stringify([Object.keys(FEAT_HELD), Object.keys(FEAT_SAID), Object.keys(FEAT_PENDING)])'));
  assert.deepStrictEqual(left, [[], [], []], 'a saved and a refused answer that end after a logout leave nothing held or said, even after a new login');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a toggle answer that ends after an admin logout holds nothing and says nothing, also after a new login';
}

async function aRepaintKeepsFocusOnTheSwitchThatHadIt() {
  //given
  const {dom, doc, errors, srv} = await boot();
  const openPush = gate(srv, 'push'), openChat = gate(srv, 'chat');

  //when
  sw(doc, 'push').focus();
  sw(doc, 'push').click();
  await wait(10);
  const pending = doc.activeElement === sw(doc, 'push');
  sw(doc, 'chat').focus();
  openPush();
  await wait(60);
  const other = doc.activeElement === sw(doc, 'chat');
  sw(doc, 'chat').click();
  await wait(10);
  openChat();
  await wait(60);
  const own = doc.activeElement === sw(doc, 'chat');
  doc.activeElement.blur();
  sw(doc, 'investigator').click();
  await wait(60);

  //then
  assert.deepStrictEqual([pending, other, own], [true, true, true], 'the focused switch keeps focus through its own repaints and through another card\'s answer');
  assert.strictEqual(doc.activeElement, doc.body, 'a repaint never moves focus into the grid when it was elsewhere');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a grid repaint keeps keyboard focus on the switch that had it, and takes none when focus was elsewhere';
}

async function anOlderReadThatEndsLastIsDropped() {
  //given
  const {dom, doc, errors, srv} = await boot();
  let release;
  srv.slow = new Promise((r) => { release = r; });

  //when
  sw(doc, 'investigator').click();
  await wait(40);
  sw(doc, 'investigator').click();
  await wait(40);
  release();
  await wait(40);

  //then
  assert.strictEqual(sw(doc, 'investigator').getAttribute('aria-checked'), 'true', 'the second toggle stands');
  assert.deepStrictEqual([...card(doc, 'chat').querySelectorAll('.feat-need')].map((n) => n.textContent), [], 'the read sent after the first toggle, ending last, does not bring back the need it saw');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a read that was sent earlier but ends later never repaints the grid';
}

async function plainSwitchesSitAtTheTopOfTheirPageAsSettingRows() {
  //given
  const {dom, w, doc, errors, calls} = await boot({hash: '#t=settings/cards-general'});
  const top = doc.querySelector('#sp-cards-general .set-switches');

  //then
  assert.ok(top, 'a switches block');
  assert.deepStrictEqual([...top.querySelectorAll('.adm-row')].map((r) => r.dataset.key), ['core.release-settle', 'core.assign-dm'], 'the Features-group settings that are not a feature card');
  assert.ok(top.querySelector('.adm-row[data-key="core.release-settle"]').textContent.includes('after restart'), 'with their after restart label');
  assert.ok(doc.querySelector('#sp-cards-general .feat[data-id="settle"]'), 'next to the Settle waiting cards card');

  //when
  const row = top.querySelector('.adm-row[data-key="core.assign-dm"]');
  const sw = row.querySelector('input.adm-sw[role="switch"]');
  assert.ok(sw.checked, 'a bool setting is a switch, on for true');
  sw.click();
  row.querySelector('.adm-save').click();
  await wait(60);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT').map((c) => c[2]), [{key: 'core.assign-dm', value: 'false'}]);
  assert.strictEqual(doc.querySelector('#sp-cards-general .adm-row[data-key="core.assign-dm"] .adm-msg').textContent, 'Saved, live within 15 s on every pod');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'plain switches sit at the top of their page as setting rows that save like any other';
}

async function hostileFeatureTextsAreText() {
  //given
  const evil = features().map((f) => f.id === 'push' ? Object.assign({}, f, {label: EVIL, help: EVIL, needs: [EVIL], restart: EVIL}) : f);
  const {dom, doc, errors} = await boot({features: evil});
  const push = card(doc, 'push');

  //then
  assert.strictEqual(push.querySelectorAll('img').length, 0, 'no markup from the server');
  assert.deepStrictEqual([push.querySelector('.feat-l').textContent, push.querySelector('.feat-h').textContent, push.querySelector('.feat-need').textContent, push.querySelector('.feat-restart').textContent], [EVIL, EVIL, EVIL, EVIL]);
  assert.strictEqual(sw(doc, 'push').getAttribute('aria-label'), EVIL);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a hostile label, help, need or restart note renders as text';
}

(async () => {
  console.log('PASS ' + await everyFeatureHasOneCardOnItsOwnPageWithNeedsTheRestartNoteAndTheLock());
  console.log('PASS ' + await aToggleSendsTheChoiceAndTheCountFollows());
  console.log('PASS ' + await aRefusalPutsTheSwitchBackAndALockedOneSendsNothing());
  console.log('PASS ' + await aLockedFeatureStoredOnCanOnlyBeSwitchedOff());
  console.log('PASS ' + await noPagePathSendsOnForALockedFeature());
  console.log('PASS ' + await aStaleReadAfterAToggleDoesNotFlipTheSwitchBack());
  console.log('PASS ' + await aCardStaysBusyWhileAnotherCardFinishes());
  console.log('PASS ' + await anAnswerThatLandsAfterALogoutHoldsAndSaysNothing());
  console.log('PASS ' + await aRepaintKeepsFocusOnTheSwitchThatHadIt());
  console.log('PASS ' + await anOlderReadThatEndsLastIsDropped());
  console.log('PASS ' + await plainSwitchesSitAtTheTopOfTheirPageAsSettingRows());
  console.log('PASS ' + await hostileFeatureTextsAreText());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
