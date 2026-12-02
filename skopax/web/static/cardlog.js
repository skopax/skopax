var HIST_ACTS = {take: 'Started progress', resolve: 'Resolved', ticket: 'Ticket created', link: 'Ticket linked', mute: 'Muted', unmute: 'Unmuted', known: 'Marked known noise', reopen: 'Reopened',
  dive: 'Investigation queued', group: 'Grouped', severity: 'Severity changed', ask: 'Asked the investigator', keep: 'Kept open', oncall: 'Paged on-call'};
var HIST_TRIED = {take: 'Start progress', resolve: 'Resolve', ticket: 'Create task', link: 'Link ticket', mute: 'Mute', unmute: 'Unmute', known: 'Mark as known noise', reopen: 'Reopen',
  dive: 'Investigate', group: 'Group', severity: 'Change severity', ask: 'Ask the investigator', keep: 'Keep open', oncall: 'Page on-call'};
var HIST_SEV = {crit: 'Critical', high: 'High', warn: 'Warning', info: 'Info'};
var HIST_CUT = 160;
function svcReal(v) { v = String(v == null ? '' : v).trim(); return v === '-' ? '' : v; }
function svcFromCluster(a) { return !!(a && a.cluster && !svcReal(a.svc) && !svcReal(a.ns) && !svcReal(a.sub)); }
function svcName(a) {
  a = a || {};
  var fromKey = svcReal(String(a.key || '').split('|')[1]);
  return svcReal(a.svc) || svcReal(a.ns) || svcReal(a.sub) || (a.cluster ? 'instance ' + a.cluster : '') || svcReal(a.label) || svcReal(a.src) || fromKey || '?';
}
function histEsc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
function histWho(by) {
  var s = String(by == null ? '' : by);
  if (!s) return 'system';
  if (isInvestigatorBy(s) && s !== 'Claude') return investigatorName();
  if (s === 'Claude' || s === 'pod') return 'Investigator';
  if (s === 'server' || s === 'auto' || s === 'system') return 'system';
  if (typeof isTokenActor === 'function' && isTokenActor(s)) return tokenActorLabel(s, 'Investigator');
  return s.split('@')[0];
}
function histCut(t) { t = String(t || '').replace(/\s+/g, ' ').trim(); return t.length > HIST_CUT ? t.slice(0, HIST_CUT - 1) + '\u2026' : t; }
function histFirst(t) { return String(t || '').split('\n').map(function (x) { return x.trim(); }).filter(Boolean)[0] || ''; }
var HIST_FIXED = {Investigator: 1, system: 1, signal: 1, rule: 1};
function histTx(t) { return typeof tx === 'function' ? tx(t) : t; }
function histLabel(id, names) { return (names && names[id]) || (typeof tagName === 'function' ? tagName(id) : id); }
var ROUTE_POSTED = {teams: ['Posted to Teams', 'Sent to Teams'], email: ['Sent by email', 'Sent by email']};
function routePosted(plugin) { var p = plugin || 'teams'; return Object.hasOwn(ROUTE_POSTED, p) ? ROUTE_POSTED[p] : ['Posted by the ' + p + ' route', 'Sent by the ' + p + ' route']; }
function cardHistoryRows(c, data, runs, names) {
  c = c || {};
  data = data || {};
  var rows = [], key = c.key || '', acts = (data.actions || []).slice(), log = data.activity || [];
  function add(at, who, label, data, extra) {
    if (!at || !(label || data)) return;
    rows.push(Object.assign({at: at, who: who, label: label ? histTx(label) : '', data: data || '', what: label && data ? label + (extra && extra.bare ? ' ' : ': ') + data : label || data}, extra || {}));
  }
  function plain(text) {
    var t = String(text || ''), tail = ' \u00b7 ' + key;
    if (key && t.slice(-tail.length) === tail) t = t.slice(0, -tail.length);
    return t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
  }
  var said = log.map(function (r) { return r.kind + ':' + plain(r.text).toLowerCase(); });
  var assignLogged = log.some(function (r) { return r.kind === 'assign'; });
  acts.sort(function (x, y) { return (x.doneAt || x.requestedAt || '') < (y.doneAt || y.requestedAt || '') ? -1 : 1; });
  var sevNow = null;
  acts.forEach(function (x) {
    if (!HIST_ACTS[x.type] || ['done', 'failed', 'cancelled'].indexOf(x.status) < 0) return;
    var at = x.doneAt || x.failedAt || x.cancelledAt || x.requestedAt, who = histWho(x.requestedBy);
    if (x.status !== 'done') { add(at, who, HIST_TRIED[x.type] + (x.status === 'failed' ? ' failed' : ' cancelled'), x.result ? histCut(x.result) : '', {kind: 'action'}); return; }
    if (x.type === 'severity') {
      var to = HIST_SEV[x.sev] || (/\(([A-Za-z]+)\)$/.exec(x.result || '') || [])[1] || x.sev || '';
      var from = sevNow || (/the signal says ([A-Za-z]+)/.exec(x.result || '') || [])[1] || '';
      add(at, who, 'Severity changed', '', {kind: 'severity', from: from && from !== to ? histTx(from) : '', to: histTx(to)});
      sevNow = to;
      return;
    }
    add(at, who, HIST_ACTS[x.type], x.result ? histCut(x.result) : '', {kind: 'action'});
  });
  function routeRecorded(r) {
    var at = Date.parse(r.t || '');
    return (c.teamsPosts || []).some(function (p) { return p && p.route && String(r.text || '').indexOf(' \u00b7 ' + p.route + ' \u00b7 ') >= 0 && Math.abs(Date.parse(p.at || '') - at) <= 120000; });
  }
  log.forEach(function (r) { if ((r.kind === 'routes' && routeRecorded(r)) || r.kind === 'oncall') return; add(r.t, histWho(r.who), '', histCut(plain(r.text)), {kind: r.kind}); });
  (runs || []).forEach(function (r) {
    if (!r || !r.id) return;
    var line = histFirst(r.recap);
    add(r.startedAt, 'Investigator', (r.late || []).indexOf(key) >= 0 ? 'Investigated late, it was not looked at when it fired' : 'Investigation run', line ? histCut(line) : r.outcome || '', {kind: 'run', href: '/api/investigations/' + encodeURIComponent(r.id)});
  });
  (c.tags || []).forEach(function (t) {
    var label = histLabel(t.id, names);
    if (said.indexOf('tags:tagged ' + label.toLowerCase()) >= 0) return;
    add(t.at, t.by === 'rule' ? 'rule' : histWho(t.by), 'Tag added', label, {kind: 'tags'});
  });
  var b = c.business;
  if (b && b.text && b.at && said.indexOf('tags:business sentence saved') < 0) add(b.at, b.by === 'rule' ? 'rule' : histWho(b.by), 'Business note written', '', {kind: 'tags'});
  if (c.assigned && c.assigned.at && !assignLogged) add(c.assigned.at, histWho(c.assigned.by), 'Assigned to', String(c.owner || '').split('@')[0], {kind: 'assign', bare: true});
  if (c.sevSet && c.sevSet.at && !acts.some(function (x) { return x.type === 'severity'; })) add(c.sevSet.at, histWho(c.sevSet.by), 'Severity changed', '', {kind: 'severity', from: histTx(HIST_SEV[c.sevSet.auto] || ''), to: histTx(HIST_SEV[c.sevSet.sev] || c.sevSet.sev)});
  var p = c.slackPost;
  if (p && p.at) add(p.at, histWho(p.by), 'Posted to Slack', '', {kind: 'slack', href: p.permalink && /^https:\/\//.test(p.permalink) ? p.permalink : ''});
  (c.teamsPosts || []).filter(function (t) { return t && !t.into; }).forEach(function (t) { add(t.at, histWho(t.by), routePosted(t.plugin)[0], histLabel(t.route, names), {kind: 'teams'}); });
  if (c.clearedAt) add(c.clearedAt, 'signal', 'Stopped firing', '', {kind: 'signal'});
  var again = acts.some(function (x) { return (x.doneAt || x.requestedAt || '') < (c.firstSeen || ''); }) || !!(c.seenBefore && c.seenBefore.count);
  if (c.firstSeen) add(c.firstSeen, 'signal', again ? 'Fired again' : 'Fired', '', {kind: 'signal'});
  return rows.sort(function (x, y) { return x.at < y.at ? 1 : x.at > y.at ? -1 : 0; });
}
function cardHistoryHtml(rows, when, state) {
  if (state === 'loading') return '<p class="muted h-note">Loading the history\u2026</p>';
  var note = state === 'failed' ? '<p class="muted h-note">Actions and activity could not be loaded; showing what the card itself records.</p>' : '';
  if (!rows.length) return note + '<p class="muted h-note">Nothing recorded yet.</p>';
  var full = typeof load === 'function' && load('skopax.fold.hist') === '1';
  return note + '<button type="button" class="btn sec small h-tog" aria-expanded="' + full + '"' + (full ? '' : ' hidden') + '>' + (full ? 'Show less' : 'Show more') + '</button><ol class="h-rows' + (full ? '' : ' h-clamp') + '">' + rows.map(function (r) {
    var chg = r.to ? ' <span class="h-chg">' + (r.from ? '<span class="h-old">' + histEsc(r.from) + '</span> \u2192 ' : '') + '<span class="h-new">' + histEsc(r.to) + '</span></span>' : '';
    var link = r.href ? ' <a class="h-link" href="' + histEsc(r.href) + '" target="_blank" rel="noopener">' + (r.kind === 'run' ? 'Run record' : 'Open') + ' \u2197</a>' : '';
    return '<li class="h-' + histEsc(r.kind || 'row') + '"><time datetime="' + histEsc(r.at) + '" title="' + histEsc(r.at) + '">' + histEsc(when(r.at)) + '</time><span class="h-body"><span class="h-what">' + (r.label ? '<span class="h-l">' + histEsc(r.label) + '</span>' + (r.data ? (r.bare ? ' ' : ': ') : '') : '') +
      (r.data ? '<span data-no-tx>' + histEsc(r.data) + '</span>' : '') + '</span>' + chg +
      ' <span class="h-who"' + (HIST_FIXED[r.who] ? '' : ' data-no-tx') + '>' + histEsc(r.who) + '</span>' + link + '</span></li>';
  }).join('') + '</ol>';
}

var FAIL_SEEN = {}, FAIL_GAP_MS = 10000;
function failToast(text) {
  var said = String(text || 'Something went wrong').slice(0, 300), now = Date.now();
  if (FAIL_SEEN[said] && now - FAIL_SEEN[said] < FAIL_GAP_MS) return null;
  FAIL_SEEN[said] = now;
  var box = document.getElementById('fail-toasts');
  if (!box) {
    box = document.createElement('div');
    box.className = 'toasts fail-toasts';
    box.id = 'fail-toasts';
    box.setAttribute('role', 'alert');
    document.body.appendChild(box);
  }
  var t = document.createElement('div');
  t.className = 'toast fail';
  t.innerHTML = '<span class="toast-t"></span><button type="button" class="toast-x" aria-label="Dismiss" title="Dismiss">\u00d7</button>';
  t.querySelector('.toast-t').textContent = 'Not done: ' + said + '.';
  t.querySelector('.toast-x').addEventListener('click', function () { t.remove(); });
  box.appendChild(t);
  setTimeout(function () { t.remove(); }, 12000);
  return t;
}
