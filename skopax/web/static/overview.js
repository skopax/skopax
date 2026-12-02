function srcDest(k) {
  var tab = SRC_TAB[k] ? SRC_TAB[k][1] : 'integrations';
  var t = TABS.filter(function (x) { return x.id === tab; })[0];
  if (!t || tab === 'integrations') {
    if (typeof INT_SIGNED !== 'undefined' && !INT_SIGNED) return null;
    return {id: 'integrations', label: 'Settings \u203a Integrations', settings: true};
  }
  return t;
}
function openSource(k) {
  var t = srcDest(k);
  if (!t) return;
  if (t.id === 'svcs') kind = 'all';
  showTab(t.id);
  if (t.id === 'svcs') renderSvcs();
}
var srcOpen = {};
var INST_TEXT = {ok: 'ok', warn: 'no access', error: 'error', pending: 'pending', none: 'no checks', off: 'off'};
function instTip(i, st) {
  if (st === 'warn') return instWarn(i.status) ? String(i.status) : instSaid(i);
  if (st === 'error') return instSaid(i) || INST_TEXT.error;
  return i.state === 'off' ? instSaid(i) : INST_TEXT[st];
}
function instSpan(i) {
  var st = instState(i), said = st === 'warn' ? instWarnText(i) : i.state === 'off' ? INST_TEXT.off : INST_TEXT[st];
  return '<span class="src-i src-i-' + st + '" data-name="' + esc(i.name || '') + '" data-state="' + st + '" title="' + esc(instTip(i, st)) + '">' + esc((i.name ? i.name + ' ' : '') + said) + '</span>';
}
function srcText(k) {
  var st = srcState(k), t = TILES_BY_ID[k], warned = st === 'warn' && t ? (t.instances || []).filter(function (i) { return instState(i) === 'warn'; })[0] : null;
  return warned ? instWarnText(warned) : INST_TEXT[st];
}
function srcTile(k) {
  var t = TILES_BY_ID[k], st = srcState(k), name = SRC_TAB[k][0];
  var kk = st === 'ok' ? 'k-ok' : st === 'pending' || st === 'warn' ? 'k-warn' : st === 'none' ? 'k-muted' : 'k-crit';
  var dest = srcDest(k);
  var title = esc(name + (dest ? ' \u00b7 opens ' + dest.label : ''));
  var icon = t.icon ? '<img class="src-icon" src="' + esc(t.icon) + '" alt="" width="14" height="14">' : '';
  var queued = t.queued ? '<span class="src-q" title="A check was asked to run now; it starts when a run slot is free">queued</span>' : '';
  return '<button type="button" class="src ' + kk + '" data-src="' + esc(k) + '" title="' + title + '">' + icon + '<span class="src-n">' + esc(name) + '</span>' + queued + (t.instances || []).map(instSpan).join('') + '</button>';
}
function renderMeta() {
  var pills = '', bodies = '';
  SOURCE_GROUPS.forEach(function (g) {
    var ks = g.srcs;
    if (!ks.length) return;
    var bad = ks.filter(function (k) { return srcState(k) === 'error' || srcState(k) === 'warn' || srcState(k) === 'pending'; });
    var kk = bad.some(function (k) { return srcState(k) === 'error'; }) ? 'k-crit' : bad.length ? 'k-warn' : ks.every(function (k) { return srcState(k) === 'none'; }) ? 'k-muted' : 'k-ok';
    var on = !!srcOpen[g.id];
    var badTxt = bad.slice(0, 2).map(function (k) { return SRC_TAB[k][0] + ' ' + srcText(k); }).join(', ') + (bad.length > 2 ? ' +' + (bad.length - 2) : '');
    var title = g.label + ': ' + ks.map(function (k) { return SRC_TAB[k][0] + ' ' + srcText(k); }).join(' \u00b7 ') + ' \u00b7 Last check ' + lastPassAt();
    pills += '<button type="button" class="sg-pill ' + kk + '" data-grp="' + g.id + '" aria-expanded="' + on + '" aria-controls="sg-' + g.id + '" title="' + esc(title) + '">' + esc(g.label) +
      ' <span class="count">' + (ks.length - bad.length) + '/' + ks.length + '</span>' + (bad.length ? '<span class="sg-bad">' + esc(badTxt) + '</span>' : '') + '</button>';
    bodies += '<div class="sg-body" id="sg-' + g.id + '" data-grp="' + g.id + '"' + (on ? '' : ' hidden') + '><span class="sg-l">' + esc(g.label) + '</span>' + ks.map(srcTile).join('') + '</div>';
  });
  var meta = document.getElementById('meta');
  meta.innerHTML = pills ? '<div class="sources"><div class="sg-pills">' + pills + '</div>' + bodies + '</div>' : '';
  meta.hidden = !pills;
  document.querySelectorAll('#meta .sg-pill').forEach(function (b) {
    b.addEventListener('click', function () {
      var body = document.getElementById('sg-' + b.dataset.grp), on = body.hidden;
      body.hidden = !on;
      b.setAttribute('aria-expanded', on ? 'true' : 'false');
      srcOpen[b.dataset.grp] = on;
    });
  });
  document.querySelectorAll('#meta button.src').forEach(function (b) { b.addEventListener('click', function () { openSource(b.dataset.src); }); });
}
function lastPassAt() {
  var p = D.serverPasses || {}, at = 0;
  Object.keys(p).forEach(function (k) { var t = Date.parse((p[k] || {}).at || ''); if (t > at) at = t; });
  return at ? hm(new Date(at).toISOString()) : '–';
}
var BN_SRC_OPEN = false;
function openInvMenu(e) {
  if (typeof window.__skopaxOpenInvMenu === 'function' && window.__skopaxOpenInvMenu()) { if (e) e.preventDefault(); return true; }
  return false;
}
function liveness() {
  var inv = INV_INFO || {};
  var off = !!inv.stopped;
  document.querySelector('.page').classList.toggle('is-off', off);
  var tag = document.getElementById('off-tag');
  tag.hidden = !off;
  if (!tag.querySelector('.ot-lead')) tag.innerHTML = '<span class="ot-lead">INVESTIGATOR </span><span>STOPPED</span>';
  tag.title = 'The checks still run; only the investigator is stopped. Resume from the Investigator menu at the top.';
  if (!tag.dataset.bound) {
    tag.dataset.bound = '1';
    tag.addEventListener('click', function () { if (!openInvMenu(null)) location.hash = '#t=acts'; });
  }
  var b = document.getElementById('banner'), rows = [];
  if (off) rows.push('<p class="bn-row bn-stop"><b>Investigator stopped</b>' + (inv.stopped.by ? ' \u00b7 ' + esc(tx('by {0}').replace('{0}', function () { return inv.stopped.by; })) + ' ' + esc(dayhm(inv.stopped.at)) : '') + ' \u00b7 the checks still run; <a href="#t=acts" data-inv-open>Resume from the Investigator menu at the top</a></p>');
  if (down.length) {
    rows.push('<details class="bn-row bn-src"' + (BN_SRC_OPEN ? ' open' : '') + '><summary class="chev"><b>Not every source answered</b><span class="bn-names">' + down.map(function (k) { return esc(SRC_TAB[k][0]); }).join(', ') + '</span><span class="bn-more">Details</span></summary>' +
      '<p class="bn-detail">' + down.map(function (k) { return esc(SRC_TAB[k][0]) + ': ' + esc(srcDetail(k).replace(/\.+$/, '')); }).join(' \u00b7 ') + '. Cards from those sources keep their last state until they answer again.</p></details>');
  }
  if (!rows.length) { b.hidden = true; b.dataset.sig = ''; return; }
  b.className = 'banner k-warn' + (rows.length > 1 ? ' stack' : '');
  var sig = rows.join('');
  if (b.dataset.sig !== sig) {
    b.dataset.sig = sig;
    b.innerHTML = sig;
    var link = b.querySelector('[data-inv-open]'), more = b.querySelector('.bn-src');
    if (link) link.addEventListener('click', openInvMenu);
    if (more) more.addEventListener('toggle', function () { BN_SRC_OPEN = more.open; });
  }
  b.hidden = false;
}

var BRIEF_BY = 'The state after the last server pass, from the open cards. The links open the lists; the cards hold the evidence.';
var STRIP_LEVELS = ['crit', 'high', 'warn', 'info'];
function addressedCard(a) { return a.triage === 'progress' || a.triage === 'handled'; }
function stripCards(list) {
  var live = list.filter(healthCard);
  return {
    open: live.filter(function (a) { return a.status === 'open' && !a.muted && !addressedCard(a); }),
    waiting: live.filter(function (a) { return a.status === 'cleared' && !a.muted && !addressedCard(a) && cardSev(a.sev); })
  };
}
function stripLevel(c) {
  return STRIP_LEVELS.filter(function (v) { return c.open.some(function (a) { return a.sev === v; }); })[0] || (c.waiting.length ? 'warn' : 'ok');
}
function renderBrief() {
  var r = document.getElementById('reco');
  var strip = stripCards(A), briefOpen = strip.open;
  var lv = stripLevel(strip);
  var lvMap = {ok: ['All clear', 'k-ok'], info: ['Info', 'k-info'], warn: ['Warning', 'k-warn'], high: ['High', 'k-high'], crit: ['Critical', 'k-crit']};
  var L = lvMap[lv] || lvMap.info;
  var dot = {ok: '#1f9d55', info: '#2f6fe0', warn: '#e9b308', high: '#f97316', crit: '#dc2626'}[lv];
  var icon = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='M1.55 13.82 10.4 1 14.8 1 3.05 14.98ZM12.95 14.98 1.2 1 5.6 1 14.45 13.82Z' fill='#3cc8f0'/><path d='M6.25 7.01 8 4.48 9.75 7.01 8 9.09Z' fill='#b3eefc'/>" +
    (dot ? "<circle cx='12.5' cy='3.5' r='3.5' fill='" + dot + "' stroke='#14171c' stroke-width='1.2'/>" : '') + '</svg>';
  document.getElementById('favicon').href = 'data:image/svg+xml,' + encodeURIComponent(icon);
  var sevTxt = CARD_SEVS.map(function (s) { var n = briefOpen.filter(function (a) { return a.sev === s; }).length; return n ? n + ' ' + mapGet(SEV, s)[0].toLowerCase() : ''; }).filter(Boolean).join(' · ');
  var waitTxt = strip.waiting.length ? strip.waiting.length + ' waiting to be addressed' : '';
  var links = (briefOpen.length ? '<button type="button" class="xlink" data-open-anoms title="Show the open cards">' + esc(sevTxt || briefOpen.length) + ' open</button>' : waitTxt ? '<button type="button" class="xlink" data-open-anoms title="Show the open cards">' + esc(waitTxt) + '</button>' : '<span>Nothing open</span>') +
    (D.summary && /\brelease\b/i.test(D.summary.headline || '') ? ' · <button type="button" class="xlink" data-reps>Deploy reports ›</button>' : '');
  r.innerHTML = '<div class="brief-top"><span class="sev ' + L[1] + '" title="' + esc(BRIEF_BY) + '">' + esc(L[0]) + '</span><span class="brief-when">' + links + '</span></div>';
  r.querySelectorAll('[data-reps]').forEach(function (b) { b.addEventListener('click', function () { reports.current(); }); });
  r.querySelectorAll('[data-open-anoms]').forEach(function (b) { b.addEventListener('click', function () { showTab('anoms'); OPEN_PINNED = false; setFilter('open'); }); });
}

function noteName(t) {
  var known = whoPeople(A.concat(ARCHIVED));
  return fKinds(t).map(function (ps) {
    if (ps.length < 2) return typeName(ps[0]);
    return ps.map(function (p) { return isPersonF(p) && known[p.slice(6)] ? known[p.slice(6)].name : typeName(p); }).join(' ' + tx('or') + ' ');
  }).join(' \u00b7 ');
}
function whoPeople(base) {
  var people = {};
  base.forEach(function (a) {
    var s = a.owner ? personSlug(a.owner) : '';
    if (!s) return;
    people[s] = people[s] || {n: 0, name: (a.assigned && a.assigned.name) || ownerName(a.owner)};
    people[s].n++;
  });
  fParts(typeF).filter(isPersonF).forEach(function (t) { if (!people[t.slice(6)]) people[t.slice(6)] = {n: 0, name: t.slice(6)}; });
  return people;
}
function setType(t) {
  typeF = t || '';
  setFilter(filter === 'svc' && !svcF ? 'open' : filter);
}
var curTab = null, urlReady = false;
function tabPath(id) {
  if (id === 'anoms') {
    var f = LINK_FILTERS.indexOf(filter) >= 0 ? filter : 'open';
    return typeF ? id + '/' + f + '/' + encodeURIComponent(typeF) : f === 'open' && !openPinned() ? id : id + '/' + f;
  }
  if (id === 'svcs') return kind === 'all' ? id : id + '/' + kind;
  if (id === 'chat') return chatPath();
  if (id === 'costs') return costsPath();
  if (id === 'slos') return sloPath();
  if (id === SET_TAB) return setPath();
  return id;
}
function markTab() {
  if (!urlReady || !curTab) return;
  var h = '#t=' + tabPath(curTab), b = document.getElementById('tab-' + curTab);
  if (b) b.setAttribute('href', h);
  if (cardUrlHeld()) return;
  CARD_URL = null;
  history.replaceState(null, '', location.pathname + location.search + h);
}
function defaultTab() { var s = load('skopax-tab'); return s !== SET_TAB && TABS.some(function (t) { return t.id === s; }) ? s : 'anoms'; }
function openTabPath(raw) {
  if (/^costs(\/|$)/.test(raw)) { costsLink(raw); raw = 'costs'; }
  var p;
  try { p = decodeURIComponent(raw); } catch (e) { return; }
  var parts = p.split('/'), id = parts[0], sub = parts[1] || '';
  var note = document.getElementById('link-note');
  if (note) note.remove();
  var red = setRedirect(parts);
  if (red) {
    SET_PAGE = red.page;
    SET_AUTO = !red.page;
    if (red.tail.length || red.page === 'integrations') intApplyTail(red.tail);
    showTab(SET_TAB);
    setDeniedNote(p);
    return;
  }
  var t = TABS.filter(function (x) { return x.id === id; })[0];
  if (!t) {
    var back = defaultTab();
    if (SIDE_PAGES === null && SIDE_PAGE_TAB.test(id)) SIDE_WANTED = {raw: raw, at: back};
    showTab(back);
    note = el('p', 'panel-note', 'No \u201c' + esc(p) + '\u201d page here: showing ' + esc(TABS.filter(function (x) { return x.id === back; })[0].label) + ' instead.');
    note.id = 'link-note';
    document.getElementById('panel-' + back).prepend(note);
    return;
  }
  if (id === 'svcs') { kind = KIND.some(function (c) { return c.id === sub; }) ? sub : 'all'; renderSvcs(); }
  if (id === 'anoms') {
    var known = LINK_FILTERS.indexOf(sub) >= 0, given = known ? parts[2] : sub;
    var picks = String(given || '').split('+');
    typeF = given && picks.every(function (p) { return /^(tag:|who:(u:)?|sev:|state:)?[a-z0-9.-]{1,60}$/.test(p) && (!isSevF(p) || cardSev(p.slice(4))) && (!isStateF(p) || !!mapGet(STATE_NAMES, p)) && !(p in Object.prototype); }) ? picks.slice(0, F_MAX).join('+') : '';
    if (known && cardSev(sub)) typeF = sevPicked(sub);
    OPEN_PINNED = known && sub === 'open';
    showTab(id);
    setFilter(known ? sub : 'open');
    return;
  }
  if (id === 'chat') openChatPath(parts.slice(1));
  if (id === 'slos') sloWant(sub);
  showTab(id);
}
var relCount;
function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
function renderTabs() {
  var bad = S.filter(function (s) { return s.status !== 'ok'; });
  var svcTop = CARD_SEVS.filter(function (v) { return bad.some(function (s) { return s.status === v; }); })[0], svcK = svcTop ? mapGet(SEV, svcTop)[1] : 'k-info';
  var badTip = bad.slice(0, 5).map(function (s) { return s.svc + ' (' + (mapGet(SEV, s.status) || SEV.info)[0] + ')'; }).join(', ') + (bad.length > 5 ? ', +' + (bad.length - 5) + ' more' : '');
  var openNow = openAll(), openTop = CARD_SEVS.filter(function (s) { return openNow.some(function (a) { return healthCard(a) && a.sev === s; }); })[0];
  var anomTip = [[openBySev('crit').length, 'critical'], [openBySev('high').length, 'high'], [openBySev('warn').length, 'warning']].filter(function (x) { return x[0]; }).map(function (x) { return x[0] + ' ' + x[1]; });
  if (!openAll().length) anomTip.push('nothing open');
  var T = {
    anoms: [String(openNow.length), openTop ? mapGet(SEV, openTop)[1] : mapGet(SEV, worst)[1], !!openNow.length, anomTip.join(' · ')],
    svcs: [S.length ? svcOk + '/' + S.length : '', svcK, !!bad.length, !S.length ? 'no services yet' : bad.length ? bad.length + ' of ' + S.length + ' not healthy: ' + badTip : 'all ' + S.length + ' healthy'],
    info: [infoFiring().length, 'k-info', false, infoFiring().length ? plural(infoFiring().length, 'item', 'items') + ' still firing' : 'nothing firing'],
    lat: [(D.routes || []).length, 'k-info', false, ''],
    hist: [H.length, 'k-cleared', false, ''],
    slack: ['', 'k-info', false, ''],
    rels: deps.length ? [deps.length + ' deployed', 'k-act', true, plural(deps.length, 'service', 'services') + ' with a new image in the last 24 h: ' + deps.map(function (d) { return d.svc + clusterTag(d); }).join(', ')] :
      [relCount === undefined ? '' : relCount === null ? '–' : relCount, 'k-info', false, 'no service got a new image in the last 24 h']
  };
  Object.keys(T).forEach(function (id) {
    var b = document.getElementById('tab-' + id);
    b.className = 'tab ' + T[id][1] + (T[id][2] ? ' hot' : '');
    b.title = T[id][3];
    document.getElementById('count-' + id).textContent = String(T[id][0]);
  });
}
function renderRecent() {
  var box = document.getElementById('rels-recent');
  box.hidden = !deps.length;
  box.innerHTML = '';
  if (!deps.length) return;
  box.appendChild(el('span', null, '<b>' + esc(plural(deps.length, 'service', 'services')) + ' deployed in the last 24 h:</b> ' + esc(deps.map(function (d) { return d.svc + clusterTag(d); }).join(', ')) + ' '));
  var b = el('button', 'xlink', 'Show on Services ›');
  b.type = 'button';
  b.title = 'Opens Services, filtered to Deployed (24 h)';
  b.addEventListener('click', function () { kind = 'deployed'; showTab('svcs'); renderSvcs(); });
  box.appendChild(b);
}
function pickTab(id) {
  showTab(id);
  if (id !== 'anoms') return;
  typeF = '';
  OPEN_PINNED = false;
  setFilter('open');
}
function showTab(id) {
  if (id === 'costs' && COSTS_OP === false) id = 'anoms';
  if (id !== SET_TAB && Object.prototype.hasOwnProperty.call(SET_OLD, id)) { SET_PAGE = SET_OLD[id]; SET_AUTO = false; id = SET_TAB; }
  if (id === SET_TAB && !setEnter()) id = 'anoms';
  else if (id !== SET_TAB) SET_PARK = null;
  TABS.forEach(function (t) {
    var panel = document.getElementById('panel-' + t.id);
    if (panel) panel.hidden = t.id !== id;
  });
  sideMark(id);
  if (id !== SET_TAB) save('skopax-tab', id);
  var moved = curTab !== null && curTab !== id;
  if (moved && curTab === SET_TAB) setExit();
  curTab = id;
  if (moved && typeof window.__skopaxPoll === 'function') window.__skopaxPoll();
  var bare = id === SET_TAB || id === 'chat';
  document.getElementById('reco').hidden = bare;
  document.getElementById('reco').parentNode.hidden = bare;
  var live = document.getElementById('live');
  if (live) { live.hidden = bare; live.parentNode.classList.toggle('no-live', bare); }
  markTab();
  if ((id === 'reps' || id === 'rels' || id === 'slack') && reports) reports.refresh();
  if (typeof ntTab === 'function') ntTab(id === 'slack');
  if (id === 'acts' && typeof loadSlackNotices === 'function') loadSlackNotices();
  if (id === 'costs') loadCosts();
  if (id === 'slos') loadSlos();
  if (id === 'tools') loadTools();
  if (id === 'mcp') loadMcpInfo();
  if (id === 'reqs') loadRequests();
  if (id === 'inv') loadInvestigator();
  if (id === 'chat') loadChat();
  if (id === 'review') loadReview();
  if (id === 'docs' && typeof docsShow === 'function') docsShow();
  if (id === SET_TAB) setShow();
}

function renderFilters() {
  var triCount = function (t) { return A.filter(function (a) { return a.triage === t; }).length; };
  CH = [
    {id: 'all', label: 'All', k: 'k-act', n: A.length, seg: 'anom-chips'},
    {id: 'open', label: 'Open', k: mapGet(SEV, worst)[1], n: openAll().length, seg: 'anom-chips', tip: 'firing, or stopped with nobody acting on it yet'},
    {id: 'progress', label: TRI.progress[0], k: TRI.progress[1], n: inprog.length, seg: 'anom-chips'},
    {id: 'taken', label: 'Done', k: 'k-good', n: taken.length, seg: 'anom-chips'},
    {id: 'muted', label: 'Muted', k: 'k-muted', n: muted.length, seg: 'anom-chips'},
    {id: 'cleared', label: 'Stopped firing', k: 'k-cleared', n: cleared.length, seg: 'anom-chips'},
    {id: 'investigating', label: 'Investigating', k: 'k-act', n: triCount('investigating'), seg: 'tri-chips'},
    {id: 'dived', label: 'Investigated', k: 'k-cleared', n: triCount('dived'), seg: 'tri-chips'},
    {id: 'recurring', label: 'Recurring', k: 'k-warn', n: recurringL.length, seg: 'list-chips', whenAny: true, tip: 'cards that keep coming back with no Jira ticket on them, whatever their status'},
    {id: 'archived', label: 'Archived', k: 'k-cleared', n: ARCHIVED.length, seg: 'list-chips', tip: 'cards not firing (or muted) with no change for {0} hours; hidden everywhere else', tipArg: archiveHours()},
    {id: 'closed', label: 'Closed', k: 'k-cleared', n: CLOSED.data ? CLOSED.data.total : '', seg: 'list-chips', tip: 'cards that already left the page, kept for a year; the count is for the time range picked in the list'}
  ];
  if (svcF) CH.push({id: 'svc', label: svcF.svc + ' cards', k: 'k-act', n: svcCards(svcF).list.length});
  renderQuick();
}
function renderFilterNote(c) {
  var note = document.getElementById('filter-note');
  var f = c ? c.id : 'open';
  var statusOn = CARD_VIEW === 'board' ? !boardAll() : f !== 'open';
  note.className = 'filter-note ' + (c ? c.k : mapGet(SEV, worst)[1]) + (statusOn || typeF ? ' on' : '');
  note.title = [[openBySev('crit').length, 'critical'], [openBySev('high').length, 'high'], [openBySev('warn').length, 'warning'], [inprog.length, 'in progress'], [taken.length, 'done'], [muted.length, 'muted'], [cleared.length, 'stopped firing'], [recurringL.length, 'recurring']].filter(function (x) { return x[0]; }).map(function (x) { return x[0] + ' ' + x[1]; }).join(' \u00b7 ') || 'nothing on the page';
  var lead = CARD_VIEW === 'board' && boardAll() ? '' : '<b>' + esc(c ? c.label : 'Open') + '</b>';
  var types = typeF ? '<b>' + esc(noteName(typeF)) + '</b>' : '';
  note.innerHTML = '<span class="fn-cur">Showing ' + [lead, types].filter(Boolean).join(' \u00b7 ') +
    '<span class="count">' + esc(shownN) + '</span></span>' +
    (f === 'svc' ? '<button class="xlink" type="button" id="back-svcs">\u2190 Back to Services</button>' : '') +
    (f !== 'svc' && (statusOn || typeF) ? '<button class="xlink copy-f" type="button" id="copy-f" title="Copies a link that opens Board with this filter' + (typeF ? ' and type' : '') + '">' + ICON_LINK + 'Copy link</button>' : '');
  var copyF = document.getElementById('copy-f');
  if (copyF) copyF.addEventListener('click', function () { copyUrl(location.origin + location.pathname + '#t=' + tabPath('anoms'), copyF); });
  if (f === 'svc') document.getElementById('back-svcs').addEventListener('click', backToSvcs);
}
function clearBoardFilters() {
  OPEN_PINNED = false;
  clearCardFilters();
  setFilter('open');
}
function boardFiltersOn() { return (CARD_VIEW === 'board' ? !boardAll() : filter !== 'open') || !!typeF || !!searchQ; }
document.addEventListener('keydown', function (e) {
  if (e.key !== 'Escape' || e.defaultPrevented || curTab !== 'anoms' || !boardFiltersOn()) return;
  var t = e.target, tag = t && t.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
  if (document.body.classList.contains('drawer-open') || (typeof DRAWER !== 'undefined' && DRAWER) || [].some.call(document.querySelectorAll('.modal, .pal-box, #cf-wrap, #int-wrap, [role="dialog"], [role="menu"]'), function (x) { return !x.closest('[hidden]'); })) return;
  e.preventDefault();
  clearBoardFilters();
});
function sevPicked(s) { return fParts(typeF).filter(function (p) { return !isSevF(p); }).concat('sev:' + s).sort(function (x, y) { return F_ORDER[fKind(x)] - F_ORDER[fKind(y)]; }).join('+'); }
function setFilter(f) {
  if (cardSev(f)) { typeF = sevPicked(f); f = 'open'; }
  filter = f === 'stale' ? 'open' : f;
  renderQuick();
  renderAnoms();
  renderFilterNote(CH.filter(function (x) { return x.id === filter; })[0]);
  markTab();
  if (window.__skopaxRender) window.__skopaxRender();
}

function initAppearance() {
  var KEY = 'skopax-appearance';
  var DEFAULTS = {size: 'md', mode: 'system', density: 'comfortable', lang: 'auto'};
  var LANG_COOKIE = 'skopax_lang', langNow = null, LANG_SEGS = 8;
  var root = document.documentElement;
  var panel = document.getElementById('pf-ap');
  var ap = Object.assign({}, DEFAULTS);
  try { Object.assign(ap, JSON.parse(load(KEY) || '{}')); } catch (e) {}
  function langPacks() {
    var all = window.SKOPAX_I18N, tag = new RegExp('^(?:' + SKOPAX_LANG_TAG + ')$');
    if (!all || typeof all !== 'object') return [];
    return Object.keys(all).filter(function (k) { return tag.test(k) && k.toLowerCase() !== 'en' && all[k] && typeof all[k] === 'object'; }).sort(function (a, b) { return a.toLowerCase() < b.toLowerCase() ? -1 : a.toLowerCase() > b.toLowerCase() ? 1 : 0; });
  }
  function langName(tag) {
    var name = '';
    try { name = new Intl.DisplayNames([tag], {type: 'language'}).of(tag) || ''; } catch (e) {}
    if (!name || name === tag) return tag;
    return name.charAt(0).toLocaleUpperCase(tag) + name.slice(1);
  }
  function langChoice() {
    var packs = langPacks();
    return {packs: packs, value: ap.lang === 'auto' || ap.lang === 'en' || packs.indexOf(ap.lang) >= 0 ? ap.lang : 'auto'};
  }
  function langRow() {
    var group = panel.querySelector('[data-ap="lang"]'), packs = langPacks(), sig = packs.join('|');
    if (!group || group.dataset.packs === sig) return;
    group.dataset.packs = sig;
    var entries = [['auto', 'Auto'], ['en', 'English']].concat(packs.map(function (t) { return [t, langName(t)]; }));
    group.textContent = '';
    if (entries.length <= LANG_SEGS) {
      entries.forEach(function (en) {
        var b = document.createElement('button');
        b.type = 'button';
        b.dataset.v = en[0];
        b.innerHTML = langFlag(en[0]);
        var name = document.createElement('span');
        name.textContent = en[1];
        if (en[0] !== 'auto') name.setAttribute('data-no-tx', '');
        b.appendChild(name);
        if (en[0] === 'auto') b.title = 'Follows your browser';
        group.appendChild(b);
      });
      return;
    }
    var sel = document.createElement('select');
    sel.className = 'ap-lang-select';
    entries.forEach(function (en) {
      var o = document.createElement('option');
      o.value = en[0];
      o.textContent = en[1];
      if (en[0] !== 'auto') o.setAttribute('data-no-tx', '');
      sel.appendChild(o);
    });
    group.appendChild(sel);
  }
  function apply() {
    langRow();
    var choice = langChoice();
    root.dataset.size = ap.size;
    if (ap.mode === 'system') delete root.dataset.theme; else root.dataset.theme = ap.mode;
    if (ap.density === 'compact') root.dataset.density = 'compact'; else delete root.dataset.density;
    panel.querySelectorAll('[data-ap] button').forEach(function (b) {
      var key = b.parentNode.dataset.ap;
      b.setAttribute('aria-pressed', String((key === 'lang' ? choice.value : ap[key]) === b.dataset.v));
    });
    var pick = panel.querySelector('[data-ap="lang"] select');
    if (pick) pick.value = choice.value;
    var lang = choice.value === 'auto' ? '' : choice.value;
    document.cookie = LANG_COOKIE + '=' + lang + '; path=/; max-age=' + (lang ? 31536000 : 0) + '; samesite=lax';
    var changed = langNow !== null && langNow !== lang;
    langNow = lang;
    if (typeof sideTheme === 'function') sideTheme(false);
    if (changed) location.reload();
  }
  panel.addEventListener('click', function (e) {
    var b = e.target.closest('[data-ap] button');
    if (!b) return;
    try { Object.assign(ap, JSON.parse(load(KEY) || '{}')); } catch (err) {}
    ap[b.parentNode.dataset.ap] = b.dataset.v;
    save(KEY, JSON.stringify(ap));
    apply();
  });
  panel.addEventListener('change', function (e) {
    var sel = e.target.closest('[data-ap] select');
    if (!sel) return;
    try { Object.assign(ap, JSON.parse(load(KEY) || '{}')); } catch (err) {}
    ap.lang = sel.value;
    save(KEY, JSON.stringify(ap));
    apply();
  });
  document.getElementById('ap-reset').addEventListener('click', function () {
    ap = Object.assign({}, DEFAULTS);
    try { localStorage.removeItem(KEY); } catch (e) {}
    apply();
  });
  apply();
}
function initCardSearch() {
  var box = document.getElementById('card-search');
  if (!box) return;
  box.addEventListener('input', function () {
    var was = searchQ;
    searchQ = box.value.trim();
    if (searchQ && !was) { searchBack = filter; setFilter(boardAll() ? filter : 'all'); return; }
    if (!searchQ && was) { setFilter(LINK_FILTERS.indexOf(searchBack) >= 0 ? searchBack : 'open'); return; }
    renderAnoms();
    if (window.__skopaxRender) window.__skopaxRender();
  });
  box.addEventListener('keydown', function (e) { if (e.key === 'Escape' && box.value) { box.value = ''; box.dispatchEvent(new Event('input')); } });
}
initCardSearch();
