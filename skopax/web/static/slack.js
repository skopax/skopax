var slackActs = null;
var SQ_EMPTY = 'Nothing waiting. A post the investigator could not send shows here with Send now.';
var SQ_SENT_EMPTY = 'Nothing posted to Slack in the last 24 hours.';
function sqReports() { return reports && reports.list ? reports.list() : []; }
function sqTitle(x) { return reports && reports.title ? reports.title(x) : x.summary || 'Deploy report'; }
function sqState(r) {
  return {k: 'k-warn', text: notPosted(r.x, r.kind === 'card'), tip: draftStatus(r.x, r.kind === 'card')};
}
function sqDrafts() {
  var rows = [];
  A.forEach(function (a) { if (notPosted(a)) rows.push({kind: 'card', x: a, d: draftOf(a)}); });
  sqReports().forEach(function (r) { if (notPosted(r, false)) rows.push({kind: 'report', x: r, d: draftOf(r)}); });
  rows.forEach(function (r) { r.st = sqState(r); });
  return rows.sort(function (x, y) { return Date.parse(y.d.at) - Date.parse(x.d.at); });
}
function sqSent() {
  var since = Date.now() - 24 * 3600000, out = [];
  ALL.forEach(function (a) { if (a.slackPost && Date.parse(a.slackPost.at) >= since) out.push({kind: 'card', x: a, p: a.slackPost}); });
  sqReports().forEach(function (r) { if (r.slackPost && Date.parse(r.slackPost.at) >= since) out.push({kind: 'report', x: r, p: r.slackPost}); });
  return out.sort(function (x, y) { return Date.parse(y.p.at) - Date.parse(x.p.at); });
}
function sqWhat(r) {
  if (r.kind === 'report') return '<span class="state k-info">Report</span><span class="svc">' + esc(sqTitle(r.x)) + '</span>';
  return state(r.x.sev) + '<span class="svc">' + esc(svcName(r.x) + ' / ' + r.x.label) + '</span>';
}
function sqSender(by, drafted) { return by === AUTO_BY ? draftBy(by, drafted) : isTokenActor(by) ? tokenActorLabel(by, 'Investigator') + ' (on request)' : !by || isInvestigatorBy(by) ? investigatorName() + ' (on request)' : String(by).split('@')[0]; }
function sqFirstLine(t) { return String(t).split('\n').filter(function (l) { return l.trim(); })[0] || ''; }
function actsHeldMark() {
  var c = document.getElementById('count-acts'), tab = document.getElementById('tab-acts');
  if (!c || !tab) return;
  if (c.dataset.base === undefined) { c.dataset.base = c.textContent; tab.dataset.base = tab.title; }
  var n = sqDrafts().length;
  var held = n ? tx(n + ' not posted') : '';
  c.textContent = tx(c.dataset.base) + (n ? ' \u00b7 ' + held : '');
  tab.title = tx(tab.dataset.base) + (n ? (tab.dataset.base ? ' \u00b7 ' : '') + held : '');
  tab.classList.toggle('k-warn', n > 0);
  tab.classList.toggle('k-act', n === 0);
}
function slackSections() {
  var box = document.getElementById('hist-slack');
  if (box) box.hidden = !ME_SLACK && !sqDrafts().length && !sqSent().length;
  if (!SN.started && snOperator()) loadSlackNotices();
  else renderSlackNotices();
}
var SN = {rows: null, busy: false, started: false};
function snOperator() { return typeof window.__skopaxOperator === 'function' && window.__skopaxOperator(); }
function snState(n) {
  if (n.forgottenAt) return {k: 'k-warn', text: 'Forgotten'};
  if (n.state === 'offered') return {k: 'k-info', text: 'Waiting for an operator to keep'};
  return n.active ? {k: 'k-ok', text: 'Active now'} : {k: 'k-warn', text: 'Ended'};
}
function snName(login) { return String(login || '?').split('@')[0]; }
function snNoData(node) {
  node.setAttribute('data-no-tx', '');
  return node;
}
function snRow(n) {
  var tr = el('tr'), st = snState(n), cell = function (cls) { var c = el('td', cls); tr.appendChild(c); return c; };
  cell().appendChild(el('span', 'state ' + st.k)).textContent = st.text;
  cell('when').textContent = daytime(n.startsAt) + ' - ' + daytime(n.endsAt) + (zoneLabel() ? ' ' + zoneLabel() : '');
  var what = cell('sn-what'), scope = el('div', 'sn-scope');
  what.appendChild(snNoData(el('span', 'sn-sum'))).textContent = n.summary || '';
  (Array.isArray(n.scope) ? n.scope : []).forEach(function (item) { scope.appendChild(snNoData(el('span', 'tag plain'))).textContent = String(item); });
  if (scope.firstChild) what.appendChild(scope);
  var by = cell('sn-by');
  by.appendChild(snNoData(el('span'))).textContent = snName(n.by);
  if (n.keptBy && n.keptBy !== n.by) {
    by.appendChild(el('br'));
    by.appendChild(snNoData(el('span', 'muted'))).textContent = tx('kept by') + ' ' + snName(n.keptBy);
  }
  var acts = cell('sn-acts');
  if (slackThread(n.permalink)) {
    var a = el('a', 'slack-msg');
    a.textContent = tx('Slack message') + ' \u2197';
    a.href = n.permalink;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    acts.appendChild(a);
  }
  if (n.state === 'kept' && !n.forgottenAt) {
    var b = el('button', 'btn sec small sn-forget');
    b.type = 'button';
    b.textContent = 'Forget';
    b.addEventListener('click', function () { forgetSlackNotice(n, b); });
    acts.appendChild(b);
  }
  return tr;
}
function renderSlackNotices() {
  var box = document.getElementById('hist-notices'), tb = document.querySelector('#team-notices tbody');
  if (!box || !tb) return;
  var rows = SN.rows || [];
  box.hidden = !snOperator() || SN.rows === null || (!ME_SLACK && !rows.length);
  tb.innerHTML = '';
  if (!rows.length) tb.appendChild(el('tr', 'empty', '<td colspan="5">No team notices in the last 7 days.</td>'));
  rows.forEach(function (n) { tb.appendChild(snRow(n)); });
}
async function loadSlackNotices() {
  if (SN.busy || !snOperator() || typeof window.__skopaxApi !== 'function') { renderSlackNotices(); return; }
  SN.busy = true;
  SN.started = true;
  try {
    var rows = await window.__skopaxApi('GET', '/api/team-notices');
    SN.rows = Array.isArray(rows) ? rows : [];
  } catch (e) {
    if (SN.rows !== null && (!e || (e.code !== 401 && e.code !== 403))) failToast('the team notices could not be loaded');
  } finally {
    SN.busy = false;
  }
  renderSlackNotices();
}
async function forgetSlackNotice(n, b) {
  if (b.disabled) return;
  var ask = window.__skopaxConfirm;
  if (typeof ask !== 'function' || !(await ask(tx('Forget this notice?'), tx('It stays in the history and stops being used.'), tx('Forget')))) return;
  b.disabled = true;
  try {
    await window.__skopaxApi('POST', '/api/team-notices/' + encodeURIComponent(n.id) + '/forget');
    await loadSlackNotices();
  } catch (e) { b.disabled = false; }
}
function renderSlackSent() {
  var tb = document.querySelector('#slack-sent tbody');
  if (!tb) return;
  tb.innerHTML = '';
  var rows = sqSent();
  if (!rows.length) tb.appendChild(el('tr', 'empty', '<td colspan="4">' + SQ_SENT_EMPTY + '</td>'));
  rows.forEach(function (r) {
    var tr = el('tr');
    tr.innerHTML = '<td class="when">' + slackLink(r.p.permalink, dayhm(r.p.at)) + '</td><td>' + sqWhat({kind: r.kind, x: r.x}) + '</td><td>' + esc(sqSender(r.p.by, (r.x.slackDraft || {}).by)) + '</td>' +
      '<td><span class="tag ' + (r.p.draft ? 'k-act' : 'plain') + '" title="' + esc(r.p.draft ? 'The investigator\u2019s text was the message' : 'The standard message built from the card or the report') + '">' + (r.p.draft ? 'investigator' : 'plain') + '</span></td>';
    tb.appendChild(tr);
  });
}
function renderSlackQ() {
  var tb = document.querySelector('#slackq tbody');
  if (!tb || tb.querySelector('[data-confirm]')) return;
  tb.innerHTML = '';
  var rows = sqDrafts();
  if (!rows.length) tb.appendChild(el('tr', 'empty', '<td colspan="4">' + SQ_EMPTY + '</td>'));
  rows.forEach(function (r) {
    var tr = el('tr');
    tr.innerHTML = '<td>' + sqWhat(r) + '</td>' +
      '<td class="sq-d"><span title="' + esc(r.d.text + '\n\n' + draftBy(r.d.by) + ' · ' + dayhm(r.d.at)) + '">' + esc(sqFirstLine(r.d.text)) + '</span>' + shotsHtml({screenshots: r.d.screenshots, startedAt: r.d.at}, 'mini') + '</td>' +
      '<td><span class="state ' + r.st.k + '" title="' + esc(r.st.tip) + '">' + esc(r.st.text) + '</span></td><td class="sq-c"></td>';
    var acts = el('div', 'sq-acts');
    acts.__row = r;
    tr.querySelector('.sq-c').appendChild(acts);
    tb.appendChild(tr);
  });
  renderSlackSent();
  slackSections();
  actsHeldMark();
  if (slackActs) slackActs(tb);
}
