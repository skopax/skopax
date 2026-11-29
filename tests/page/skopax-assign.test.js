const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const PICKED = 'log|checkout-service|ERROR|boom';
const MINE = 'log|payments-api|ERROR|npe';
const FREE = 'log|shop-web|ERROR|other';
const ME = 'paul.stone@example.com';

function state() {
  const card = (key, extra) => Object.assign({key, sev: 'warn', status: 'open', svc: key.split('|')[1], label: 'x', src: 'logs', sig: 'log', now: 1, firstSeen: iso(30), lastSeen: iso(1)}, extra || {});
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card(PICKED, {owner: 'Nina White', assigned: {by: 'zoe.hart@example.com', at: iso(20)}}), card(MINE, {owner: 'Paul Stone', ticket: 'OPS-1'}), card(FREE)],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(hash, who) {
  const errors = [], calls = [], asked = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state()));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/' + (hash || '#t=anoms'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (path, opts) => {
        const p = String(path);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (opts && (opts.method === 'POST' || opts.method === 'PUT')) {
          const body = opts.body ? JSON.parse(opts.body) : null;
          calls.push([opts.method, p, body]);
          if (p === '/api/assignee') {
            const name = body.me ? ME : body.name;
            return ok({rev: 2, owner: name || null, assigned: name ? {by: ME, at: iso(0)} : null, dm: !name ? null : body.me ? 'self' : body.email ? 'sent' : 'none', thread: !!body.email});
          }
          return ok({});
        }
        if (p.startsWith('/api/assignable')) {
          asked.push(p);
          const q = decodeURIComponent(p.split('q=')[1] || '');
          const own = [{name: 'Paul Stone', email: ME, source: 'skopax'}, {name: 'Zoe Park', email: 'zoe.park@example.com', source: 'skopax'}].filter((x) => !q || x.name.toLowerCase().includes(q));
          const jira = q ? [{name: 'Zoe Hart', email: 'zoe.hart@example.com', source: 'jira'}, {name: 'Zoe Lane', email: null, source: 'jira'}] : [];
          if (who && who.jiraDown) return ok({people: own, jira: 'error', jiraText: 'Jira did not answer'});
          return ok({people: own.concat(jira), jira: q ? 'ok' : 'idle', jiraText: ''});
        }
        if (p.startsWith('/api/me')) return ok(Object.assign({loginEnabled: true, user: ME, operator: true, teams: [], tags: []}, who || {}));
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        if (p.startsWith('/api/requests')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors, calls, asked};
}

const cardOf = (doc, k) => doc.querySelector('#anoms article.inc[data-key="' + k + '"]');
const shown = (doc) => [...doc.querySelectorAll('#anoms article.inc')].map((c) => c.dataset.key);

async function everyCardShowsItsAssigneeOnTheRowAndTheSideMenuFiltersAssignedMineAndUnassigned() {
  //given
  const {w, doc, errors} = await boot();
  const row = doc.querySelector('#fb-m-who');
  const chips = () => ['who:any', 'who:me', 'who:none'].map((t) => doc.querySelector('#panel-anoms [data-type="' + t + '"]')).map((b) => b.querySelector('.lbl').textContent + ' ' + b.querySelector('.count').textContent);
  const acts = (k) => [...cardOf(doc, k).querySelectorAll('.acts .card-main > .btn')].map((b) => b.textContent.trim());
  const form = (k) => [...cardOf(doc, k).querySelectorAll('.acts .asg-form button')].map((b) => b.textContent.trim());

  //then
  assert.strictEqual(doc.getElementById(row.getAttribute('aria-labelledby')).textContent, 'Assignee');
  assert.deepStrictEqual(chips(), ['Assigned 2', 'Mine 1', 'Unassigned 1']);
  assert.strictEqual(cardOf(doc, PICKED).querySelector('.inc-title .asg-tag').textContent, '@Nina White');
  assert.ok(cardOf(doc, PICKED).querySelector('.asg-tag').title.includes('set by zoe.hart'));
  assert.strictEqual(cardOf(doc, FREE).querySelector('.asg-tag'), null);
  assert.deepStrictEqual(acts(FREE).slice(0, 2), ['Take it', 'Assign'], 'Assign sits in the main row, right after Take it');
  assert.strictEqual(cardOf(doc, FREE).querySelector('.asg'), null, 'no assignee box in the middle of the card');
  assert.ok(cardOf(doc, PICKED).querySelector('.asg-btn').title.includes('Assignee: Nina White'));
  assert.deepStrictEqual(form(FREE), ['Assign to me', 'Assign'], 'the popover lists Assign to me first, Assign closes it at the bottom');
  assert.deepStrictEqual(form(PICKED), ['Assign to me', 'Remove assignee', 'Assign'], 'an assigned card also offers Remove assignee');
  const mineBtn = cardOf(doc, MINE).querySelector('.asg-me');
  assert.ok(!mineBtn || mineBtn.hidden, 'no Assign to me on a card that is already yours');

  //when
  doc.querySelector('#bf-lists .fb-i[data-type="who:none"]').click();
  await wait(20);
  const unassigned = shown(doc);
  doc.querySelector('#bf-lists .fb-i[data-type="who:none"]').click();
  doc.querySelector('#bf-lists .fb-i[data-type="who:any"]').click();
  await wait(20);
  const assigned = shown(doc);
  doc.querySelector('#panel-anoms .qf-c[data-type="who:me"]').click();
  await wait(20);

  //then
  assert.deepStrictEqual(unassigned, [FREE]);
  assert.deepStrictEqual(assigned.sort(), [MINE, PICKED].sort());
  assert.deepStrictEqual(shown(doc), [MINE]);
  assert.ok(decodeURIComponent(w.location.hash).endsWith('/who:me'), w.location.hash);
  assert.ok(doc.querySelector('.filter-note').textContent.includes('Assigned to me'));
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS every card shows its assignee as a chip on the row, Assign sits in the action row, and the Assignee group filters to Assigned, Mine and Unassigned');
}

async function anOperatorAssignsAPersonFromTheListThemselvesAndNobody() {
  //given
  const {w, doc, errors, calls, asked} = await boot('#t=anoms', {jira: true});
  const acts = (k) => cardOf(doc, k).querySelector('.acts');
  const people = (k) => [...acts(k).querySelectorAll('.asg-person')].map((b) => b.querySelector('.asg-pn').textContent + (b.closest('.asg-people').querySelector('.asg-from') ? '' : ''));

  //when
  acts(FREE).querySelector('.asg-btn').click();
  await wait(60);
  const inp = acts(FREE).querySelector('.asg-form input');
  const opened = !acts(FREE).querySelector('.asg-form').hidden;
  const idle = {save: acts(FREE).querySelector('.asg-save').disabled, listed: people(FREE), placeholder: inp.placeholder};
  inp.value = 'zo';
  inp.dispatchEvent(new w.Event('input', {bubbles: true}));
  await wait(400);
  const headed = [...acts(FREE).querySelectorAll('.asg-people > *')].map((n) => n.classList.contains('asg-from') ? '[' + n.textContent + ']' : n.querySelector('.asg-pn').textContent);
  const rows = [...acts(FREE).querySelectorAll('.asg-person')];
  rows[1].click();
  const picked = {save: acts(FREE).querySelector('.asg-save').disabled, value: inp.value};
  acts(FREE).querySelector('.asg-save').click();
  await wait(30);
  const said = cardOf(doc, FREE).querySelector('.asg-msg').textContent;
  cardOf(doc, FREE).querySelector('.asg-me').click();
  await wait(30);
  cardOf(doc, PICKED).querySelector('.asg-clear').click();
  await wait(30);

  //then
  assert.ok(opened, 'the Assign button opens its form');
  assert.deepStrictEqual(idle, {save: true, listed: ['Paul Stone', 'Zoe Park'], placeholder: 'Search people'}, 'Skopax people are listed before anything is typed and Assign waits for a pick');
  assert.deepStrictEqual(asked.slice(0, 2), ['/api/assignable?q=', '/api/assignable?q=zo']);
  assert.deepStrictEqual(headed, ['Zoe Park', '[From Jira]', 'Zoe Hart', 'Zoe Lane'], 'Skopax people first, Jira people after their own heading');
  assert.deepStrictEqual(picked, {save: false, value: 'Zoe Hart'});
  assert.deepStrictEqual(calls, [['PUT', '/api/assignee', {key: FREE, name: 'Zoe Hart', email: 'zoe.hart@example.com'}],
    ['PUT', '/api/assignee', {key: FREE, me: true}], ['PUT', '/api/assignee', {key: PICKED, name: ''}]]);
  assert.strictEqual(said, 'Assigned to Zoe Hart \u00b7 told on Slack \u00b7 noted in the Slack thread');
  assert.strictEqual(cardOf(doc, PICKED).querySelector('.asg-msg').textContent, 'Assignee removed');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS an operator assigns a person from the Skopax-first list (told on Slack, thread noted), assigns themselves and clears an assignee');
}

async function theAssignPanelSaysWhenJiraDidNotAnswerAndMentionsSlackOnlyWhenSlackIsOn() {
  //given
  const down = await boot('#t=anoms', {jira: true, jiraDown: true, slack: false});
  const slackOn = await boot('#t=anoms', {jira: true, slack: true});
  const form = ({doc}) => cardOf(doc, FREE).querySelector('.asg-form');

  //when
  for (const t of [down, slackOn]) {
    cardOf(t.doc, FREE).querySelector('.asg-btn').click();
    await wait(60);
    const inp = form(t).querySelector('input');
    inp.value = 'zo';
    inp.dispatchEvent(new t.w.Event('input', {bubbles: true}));
    await wait(400);
  }

  //then
  assert.deepStrictEqual([...form(down).querySelectorAll('.asg-person')].map((b) => b.querySelector('.asg-pn').textContent), ['Zoe Park'], 'Skopax people still show when Jira is down');
  assert.strictEqual(form(down).querySelector('.asg-note').hidden, false);
  assert.strictEqual(form(down).querySelector('.asg-note').textContent, 'Jira search failed: Jira did not answer');
  assert.ok(!form(down).querySelector('.asg-foot').textContent.includes('Slack'), 'no Slack line while Slack is off');
  assert.ok(form(slackOn).querySelector('.asg-foot').textContent.includes('They get one Slack message with the card link.'), 'the Slack line shows while Slack is on');
  assert.strictEqual(form(slackOn).querySelector('.asg-note').hidden, true);
  assert.deepStrictEqual(down.errors.concat(slackOn.errors), []);
  down.w.close(); slackOn.w.close();
  console.log('PASS the assign panel says when Jira did not answer, keeps Skopax people and names Slack only while it is on');
}

async function aViewerIsReadOnlyOnTheBoardWhileAGuestIsAskedToLogIn() {
  //given
  const viewer = await boot('#t=anoms', {operator: false});
  const guest = await boot('#t=anoms', {operator: false, user: null});
  const first = (doc) => doc.querySelector('#anoms article.inc .acts');

  //when
  const asg = (doc) => first(doc).querySelector('.asg-btn');
  const inv = (doc) => first(doc).querySelector('.inv-btn');

  //then
  assert.deepStrictEqual([asg(viewer.doc), inv(viewer.doc)].map((b) => [b.getAttribute('aria-disabled'), b.title]),
    [['true', 'Needs the operator role: ask an admin'], ['true', 'Needs the operator role: ask an admin']], 'a viewer can neither assign nor investigate');
  assert.deepStrictEqual([asg(guest.doc).getAttribute('aria-disabled'), asg(guest.doc).title], ['true', 'Log in to assign'], 'a guest is asked to log in');
  assert.deepStrictEqual(viewer.errors.concat(guest.errors), []);
  viewer.w.close(); guest.w.close();
  console.log('PASS a viewer is read-only on the board (Assign and Investigate say the operator role is needed), and a guest is asked to log in');
}

async function theSidePanelNamesJiraOnlyWhileJiraServes() {
  //given
  const off = await boot('#t=anoms', {jira: false});
  const on = await boot('#t=anoms', {jira: true, jiraUrl: 'https://jira.example.com', task: {projects: ['OPS']}});
  const words = ({doc}) => {
    const acts = cardOf(doc, FREE).querySelector('.acts');
    const take = acts.querySelector('input[id^="ticket-"]');
    const start = [...acts.querySelectorAll('button')].find((b) => /^Take with a/.test(b.getAttribute('aria-label') || ''));
    return {buttons: [...acts.querySelectorAll('.jira-act')].map((b) => b.textContent), link: acts.querySelector('.jira-form input').placeholder,
      assign: acts.querySelector('.asg-form input').placeholder, take: take ? take.placeholder : null, label: start.getAttribute('aria-label'), tip: start.title};
  };

  //when
  const typed = cardOf(off.doc, FREE).querySelector('.acts .asg-form input');
  typed.value = 'zo';
  typed.dispatchEvent(new off.w.Event('input', {bubbles: true}));
  await wait(400);
  [...cardOf(off.doc, MINE).querySelectorAll('.acts button')].find((b) => b.getAttribute('aria-label') === 'Take with a note').click();
  [...cardOf(off.doc, MINE).querySelectorAll('.acts .reason button')].find((b) => b.textContent === 'Take it').click();
  await wait(30);

  //then
  assert.deepStrictEqual(words(off), {buttons: ['Create Jira task', 'Link ticket'], link: 'Ticket key, like OPS-123', assign: 'Search people', take: null,
    label: 'Take with a note', tip: 'Take it with a note: the card goes In progress with you as owner'}, 'with Jira off the panel names no Jira ticket');
  assert.deepStrictEqual(words(on), {buttons: ['Create Jira task', 'Link Jira ticket'], link: 'Jira key, or words from the task title', assign: 'Search people', take: 'Jira key or task name to search (optional)',
    label: 'Take with a ticket or note', tip: 'Take it with a Jira ticket or a note: the card goes In progress with you as owner'});
  assert.deepStrictEqual(off.calls.map((c) => [c[1], c[2].type, c[2].ticket]), [['/api/actions', 'take', undefined]], 'Take with a note with Jira off sends no ticket field, so the server keeps the card\'s OPS-1');
  assert.deepStrictEqual(off.asked, ['/api/assignable?q=zo'], 'typing asks the Skopax-first endpoint whether or not Jira serves');
  assert.deepStrictEqual(off.errors.concat(on.errors), []);
  off.w.close(); on.w.close();
  console.log('PASS the side panel names Jira only while Jira serves: Link ticket, the people list, and no ticket field on Take with a note with Jira off');
}

(async () => {
  await everyCardShowsItsAssigneeOnTheRowAndTheSideMenuFiltersAssignedMineAndUnassigned();
  await aViewerIsReadOnlyOnTheBoardWhileAGuestIsAskedToLogIn();
  await anOperatorAssignsAPersonFromTheListThemselvesAndNobody();
  await theSidePanelNamesJiraOnlyWhileJiraServes();
  await theAssignPanelSaysWhenJiraDidNotAnswerAndMentionsSlackOnlyWhenSlackIsOn();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
