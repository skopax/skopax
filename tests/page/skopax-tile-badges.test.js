const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const OWNED = 'log|shop-web|ERROR|owned';
const PLAIN = 'log|shop-web|ERROR|plain';

function card(key, num, extra) {
  return Object.assign({key, num, sev: 'warn', status: 'open', svc: key.split('|')[1], label: key.split('|')[2], src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1), what: 'text'}, extra || {});
}
function state() {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(-59), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card(OWNED, 41, {owner: 'alice.baker@example.com', ownerName: 'Alice Baker', triage: 'investigating', tags: [{id: 'developer', by: 'alice@example.com', at: iso(5)}]}), card(PLAIN, 42)],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot() {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: 'board'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state())), {
    url: 'https://skopax.example.com/#t=anoms/all', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {}; w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        p = String(p);
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'op@example.com', operator: true, teams: [], tags: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/state')) return ok(state());
        return {ok: false, status: 404, json: async () => ({})};
      };
    }});
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors};
}

async function theAssigneeDoesNotPullTheAgeOffTheRightEdge() {
  //given
  const {w, doc, errors} = await boot();

  //when
  const top = doc.querySelector('#anoms .tile[data-key="' + OWNED + '"] .tile-top');
  const age = w.getComputedStyle(top.querySelector('.tile-age')), asg = w.getComputedStyle(top.querySelector('.tile-asg'));
  const plainTop = w.getComputedStyle(doc.querySelector('#anoms .tile[data-key="' + PLAIN + '"] .tile-top'));

  //then
  assert.strictEqual(age.marginLeft, 'auto', 'the age takes the free space');
  assert.ok(asg.marginLeft !== 'auto', 'the avatar sits right after the age: ' + asg.marginLeft);
  assert.strictEqual(w.getComputedStyle(top).minHeight, plainTop.minHeight, 'tiles with and without an avatar share the top line height');
  assert.strictEqual(plainTop.minHeight, '22px');
  assert.deepStrictEqual(errors, []);
}

async function theFootBadgesShareOneHeightAndCentreOnOneLine() {
  //given
  const {w, doc, errors} = await boot();

  //when
  const foot = doc.querySelector('#anoms .tile[data-key="' + OWNED + '"] .tile-foot');
  const tags = [...foot.querySelectorAll('.tag')].map((t) => w.getComputedStyle(t));

  //then
  assert.ok(tags.length >= 2, 'the investigating tag and a business tag');
  assert.deepStrictEqual([...new Set(tags.map((t) => t.minHeight))], ['18px'], 'one minimum height for every footer badge');
  assert.deepStrictEqual([...new Set(tags.map((t) => t.paddingTop + '/' + t.paddingBottom))].length, 1);
  assert.strictEqual(w.getComputedStyle(foot).alignItems, 'center');
  assert.deepStrictEqual(errors, []);
}

async function everyImageThatOpensBiggerShowsTheZoomInCursor() {
  //given
  const {w, doc, errors} = await boot();
  const holder = doc.createElement('div');
  holder.innerHTML = ['', 'phone'].map((c) => '<span class="shots"><a class="shot ' + c + '" href="/x.png" data-shot="s1"><img src="/x.png" alt=""></a></span>').join('') +
    '<div class="live-rows"><span class="shots"><a class="shot" href="/x.png" data-shot="s2"><img src="/x.png" alt=""></a></span></div>' +
    '<span class="shots mini"><a class="shot" href="/x.png" data-shot="s3"><img src="/x.png" alt=""></a></span>';
  doc.body.appendChild(holder);

  //when
  const links = [...holder.querySelectorAll('a.shot')].map((a) => w.getComputedStyle(a).cursor);
  const imgs = [...holder.querySelectorAll('a.shot img')].map((i) => w.getComputedStyle(i).cursor);

  //then
  assert.deepStrictEqual([...new Set(links)], ['zoom-in']);
  assert.deepStrictEqual([...new Set(imgs)], ['zoom-in']);
  assert.deepStrictEqual(errors, []);
}

(async () => {
  const jobs = [
    ['assignee keeps age right', theAssigneeDoesNotPullTheAgeOffTheRightEdge],
    ['foot badges one height', theFootBadgesShareOneHeightAndCentreOnOneLine],
    ['zoom-in cursor on shots', everyImageThatOpensBiggerShowsTheZoomInCursor],
  ];
  for (const [name, job] of jobs) {
    try { await job(); console.log('PASS ' + name); } catch (e) {
      console.error('FAIL ' + name + ': ' + e.message.replace(/\x1b\[[0-9;]*m/g, '').split('\n').slice(0, 12).join(' | ')); process.exitCode = 1;
    }
  }
  process.exit(process.exitCode || 0);
})();
