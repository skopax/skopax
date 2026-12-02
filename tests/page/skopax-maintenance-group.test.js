const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

async function aMaintenanceGroupShowsItsNoticeAndItsMembersAndAClosedMemberNamesPlannedMaintenance() {
  //given
  const card = (key, extra) => Object.assign({key, sev: 'crit', status: 'open', svc: key.split('|')[1], label: '5xx responses', src: 'prom', sig: 'err', now: 1, firstSeen: iso(30), lastSeen: iso(1)}, extra || {});
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [
      {key: 'maintenance|n1', src: 'maintenance', sig: 'maintenance', ns: '-', svc: 'maintenance', sub: '', sev: 'info', now: 0, unit: '', status: 'open', num: 9, noHealth: true, firstSeen: iso(30),
        label: 'OS upgrade of the prod nodes', what: 'OS upgrade of the prod nodes (2 grouped, 1 stopped)', short: 'INFO maintenance OS upgrade of the prod nodes (2 grouped, 1 stopped)',
        links: [{label: 'Team notice', url: 'https://chat.example.com/archives/C1/p100'}], maintenance: {id: 'n1', summary: 'OS upgrade of the prod nodes', permalink: 'https://chat.example.com/archives/C1/p100'}},
      card('err|loan-service', {num: 1, parent: 'maintenance|n1'}),
      card('err|listing-service', {num: 2, parent: 'maintenance|n1', status: 'cleared', clearedAt: iso(5)}),
      card('err|deposit-service', {num: 3, status: 'cleared', clearedAt: iso(20), triage: 'handled', resolution: {kind: 'maintenance', by: 'system', via: 'system', at: iso(2), ref: 'OS upgrade of the prod nodes'}})],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/#t=anoms/all', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        const ok = (b) => ({ok: true, status: 200, json: async () => b, text: async () => JSON.stringify(b)});
        p = String(p);
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'dora.lane@example.com', operator: true, teams: [], tags: []});
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        return ok([]);
      };
    },
  });
  await wait(400);
  const doc = dom.window.document;

  //when
  const keys = [...doc.querySelectorAll('#anoms article.inc')].map((c) => c.dataset.key);
  const group = doc.querySelector('#anoms article.inc[data-key="maintenance|n1"]');
  const closed = doc.querySelector('#anoms article.inc[data-key="err|deposit-service"]');

  //then
  assert.ok(group, 'the maintenance group is a card of its own');
  assert.ok(!keys.includes('err|loan-service') && !keys.includes('err|listing-service'), 'its members are not separate rows');
  assert.ok(group.textContent.includes('OS upgrade of the prod nodes') && group.textContent.includes('+2 merged'), 'the group names the notice and counts its members');
  assert.ok(group.querySelector('a[href="https://chat.example.com/archives/C1/p100"]'), 'the group links to the notice');
  assert.ok(closed && closed.textContent.includes('Planned maintenance') && !closed.textContent.includes('quality check'), 'a member closed at the end reads Planned maintenance');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  console.log('PASS a maintenance group shows the notice summary and a link with its members under it, and a member closed at the end reads Planned maintenance');
}

(async () => {
  await aMaintenanceGroupShowsItsNoticeAndItsMembersAndAClosedMemberNamesPlannedMaintenance();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
