var SET_TAB = 'settings', SET_PAGES = Object.create(null), SET_GROUPS = Object.create(null), SET_KEYS = Object.create(null), SET_PAGE = '', SET_AUTO = false, SET_PARK = null, SET_LAST_KEY = 'skopax-set-page', SET_REVEAL = null, SET_HIT_MS = 2000;
var SET_HOME_ADMIN = 'ai-overview', SET_HOME_USER = 'you-appearance', SET_FALLBACK = 'workspace-this', SET_PROBE = 'integrations';
function setMap(o) { return Object.assign(Object.create(null), o); }
var SET_ACCESS = setMap({'access-people': 'people', 'access-sso': 'sso', 'access-tokens': 'tokens', 'access-mcp': 'mcp'});
var SET_OWN = ['ai-models', 'ai-guard'];
var SET_LAYOUT = setMap({'ai-providers': ['feats', 'keys', 'widget']});
var SET_OLD = setMap({ai: 'ai-overview', features: 'ai-overview', workspaces: 'workspace-others', changes: 'workspace-changes', prefs: 'you-appearance', integrations: 'integrations', access: 'access-people'});
var SET_ACCESS_NOTE = 'Who can sign in and how: people and their roles, single sign-on, API tokens and MCP sign-in. Roles are viewer, operator and admin.';
var SET_NOTES = setMap({
  'ai-overview': 'The AI investigator switch, the mode it runs in and what it spends today. Stop and Resume are in the Investigator menu at the top.',
  'ai-providers': 'The AI provider keys, Vertex AI connections and compatible connections that the investigator, the chat and the self-review use. Each use can run on a different provider; Default provider supplies the model of any use left on its default. A key set here is saved sealed, takes the place of ANTHROPIC_API_KEY or OPENAI_API_KEY and is never shown again. Test connection tries the key typed here, or the key in use when the field is empty.',
  'ai-models': 'Which model each use runs, and with which effort. A use left on its default follows Default provider under Providers & keys.',
  'ai-guard': 'The guard checks questions and answers before the investigator sees or shows them. It needs a guard model.',
  'workspace-others': 'Other workspaces of {brand}, such as staging, that the switcher at the top of the sidebar opens; they share nothing with this one.',
  'workspace-changes': 'Every change made on the Settings pages, newest first, with who made it. Revert puts back the value from before a change; a secret only shows whether it was set.'
});
['access-people', 'access-sso', 'access-tokens', 'access-mcp'].forEach(function (id) { SET_NOTES[id] = SET_ACCESS_NOTE; });
var SET_WIDGETS = setMap({
  'ai-overview': ['ai-over'], 'ai-providers': ['ai'], 'ai-models': ['ai-rows'], 'ai-guard': ['ai-guard-rows'], 'slack-talk': ['set-talk'],
  'access': ['access'], 'workspace-others': ['workspaces'], 'workspace-changes': ['changes'], 'integrations': ['integrations', 'pqc']
});
var SET_LOADING = setMap({ai: 'Loading the key\u2026', access: 'Loading\u2026', workspaces: 'Loading\u2026', changes: 'Loading changes\u2026', integrations: 'Loading integrations\u2026'});
function setIndex() {
  SET_PAGES = setMap({});
  SET_GROUPS = setMap({});
  SET_KEYS = setMap({});
  SET_MAP.groups.forEach(function (g) { SET_GROUPS[g.id] = g; });
  SET_MAP.pages.forEach(function (p) {
    SET_PAGES[p.id] = p;
    p.keys.forEach(function (k) { SET_KEYS[k] = p.id; });
  });
}
setIndex();
function setPartOf(id) { return SET_ACCESS[id] ? 'access' : id; }
function setPageOf(key, item) {
  if (SET_KEYS[key]) return SET_KEYS[key];
  for (var n = 0; n < SET_MAP.rules.length; n++) if (new RegExp(SET_MAP.rules[n].match).test(key)) return SET_MAP.rules[n].page;
  return item && item.plugin ? SET_PROBE : SET_FALLBACK;
}
function setGroupOf(id) { return SET_GROUPS[(SET_PAGES[id] || {}).group] || null; }
function setAdminOnly(id) { var g = setGroupOf(id); return !!g && g.admin; }
function setAdminOn() { return typeof ADMIN_OK !== 'undefined' && !!ADMIN_OK; }
function setCan(id) {
  if (!SET_PAGES[id]) return false;
  if (id === 'integrations') return typeof INT_SIGNED !== 'undefined' && INT_SIGNED === true;
  if (setAdminOnly(id)) return setAdminOn();
  if (id === 'you-account') { var a = document.getElementById('pf-acct'); return !!a && !a.hidden; }
  if (id === 'you-email') { var m = document.getElementById('pf-mail'); return !!m && !m.hidden; }
  return true;
}
function setHome() { return setAdminOn() ? SET_HOME_ADMIN : SET_HOME_USER; }
function setLast() {
  var last = load(SET_LAST_KEY);
  return SET_PAGES[last] ? last : '';
}
function setLabel(id) { var p = SET_PAGES[id]; return p ? p.label : ''; }
function setCrumb(id) {
  var p = SET_PAGES[id], g = setGroupOf(id);
  if (!p) return tx('Settings');
  return tx('Settings') + ' \u203a ' + (g.label === p.label ? '' : tx(g.label) + ' \u203a ') + tx(p.label);
}
function setRedirect(parts) {
  var id = parts[0], sub = parts[1] || '';
  if (id === SET_TAB) {
    if (!sub) return {page: '', tail: []};
    if (SET_PAGES[sub]) return {page: sub, tail: parts.slice(2)};
    return {page: '', tail: []};
  }
  if (id === 'access') return {page: SET_PAGES['access-' + sub] ? 'access-' + sub : 'access-people', tail: []};
  if (id === 'integrations') return {page: 'integrations', tail: parts.slice(1)};
  if (Object.prototype.hasOwnProperty.call(SET_OLD, id)) return {page: SET_OLD[id], tail: []};
  return null;
}
function setPath() {
  var p = SET_PAGE || setHome();
  return SET_TAB + '/' + encodeURIComponent(p);
}
function setOpen(id, tail) {
  SET_PAGE = SET_PAGES[id] ? id : setHome();
  SET_AUTO = false;
  if (tail && SET_PAGE === 'integrations' && typeof intWant === 'function') intApplyTail(tail);
  pickTab(SET_TAB);
}
function intApplyTail(tail) {
  var sub = tail[0] || '';
  if (sub === 'open' && typeof INT_OPEN_WANT !== 'undefined') INT_OPEN_WANT = /^[a-z][a-z0-9-]{1,30}$/.test(tail[1] || '') ? tail[1] : '';
  intWant(sub === 'mcp' ? tail[1] || '' : '', sub === 'signin-expired');
}
function setEnter() {
  var explicit = SET_PAGES[SET_PAGE] ? SET_PAGE : '', last = setLast(), page = explicit || (last && setCan(last) ? last : '');
  if (!page) { page = setHome(); SET_AUTO = true; }
  SET_PARK = null;
  if (setCan(page)) { SET_PAGE = page; return true; }
  SET_PAGE = '';
  if (page === 'integrations' && typeof INT_SIGNED !== 'undefined' && INT_SIGNED === false) return false;
  if (setAdminOnly(page) || page === 'integrations') { SET_PARK = {page: page, auto: SET_AUTO}; return false; }
  SET_PAGE = SET_HOME_USER;
  return true;
}
function setUnpark() {
  if (!SET_PARK) return false;
  var want = SET_PARK;
  if (!setCan(want.page)) return false;
  var note = document.getElementById('link-note');
  if (note) note.remove();
  SET_PARK = null;
  SET_PAGE = want.page;
  SET_AUTO = want.auto;
  showTab(SET_TAB);
  return true;
}
function setAccessChanged() {
  setMenu();
  var held = document.getElementById('link-note');
  if (held && held.dataset.denied) held.textContent = setDeniedText(held.dataset.denied);
  if (SET_PARK) return setUnpark();
  if (typeof curTab === 'undefined' || curTab !== SET_TAB) return false;
  if (!setCan(SET_PAGE)) { showTab('anoms'); return true; }
  if (SET_AUTO && setAdminOn()) { SET_PAGE = ''; showTab(SET_TAB); return true; }
  return false;
}
function setDeniedText(raw) {
  var why = typeof INT_SIGNED !== 'undefined' && INT_SIGNED === false ? 'Log in first' : 'Admins only';
  return tx('No {0} page for you here: {1}; showing Board instead.').replace(/\{([01])\}/g, function (m, n) { return n === '0' ? '\u201c' + raw + '\u201d' : tx(why); });
}
function setDeniedNote(raw) {
  if (typeof curTab !== 'undefined' && curTab === SET_TAB) return;
  var note = el('p', 'panel-note');
  note.id = 'link-note';
  note.dataset.denied = raw;
  note.textContent = setDeniedText(raw);
  var panel = document.getElementById('panel-' + curTab);
  if (panel) panel.prepend(note);
}
function setIs(page) { return typeof curTab !== 'undefined' && curTab === SET_TAB && SET_PAGE === page; }
function setPart(part) { return typeof curTab !== 'undefined' && curTab === SET_TAB && setPartOf(SET_PAGE) === part; }
function setMenu() {
  var nav = document.getElementById('set-nav'), pick = document.getElementById('set-pick');
  if (!nav || !pick) return;
  nav.textContent = '';
  pick.textContent = '';
  SET_MAP.groups.forEach(function (g) {
    var pages = SET_MAP.pages.filter(function (p) { return p.group === g.id && setCan(p.id); });
    if (!pages.length) return;
    var box = el('div', 's-grp set-grp'), h = el('h2', 'g-h set-gh'), opt = document.createElement('optgroup');
    h.id = 'set-gh-' + g.id;
    h.appendChild(el('span', 'g-t')).textContent = g.label;
    box.setAttribute('role', 'group');
    box.setAttribute('aria-labelledby', h.id);
    box.appendChild(h);
    opt.label = g.label;
    pages.forEach(function (p) {
      var a = el('a', 'tab', '<span class="lbl"></span>');
      a.querySelector('.lbl').textContent = p.label;
      a.id = 'set-tab-' + p.id;
      a.href = '#t=' + SET_TAB + '/' + p.id;
      a.dataset.set = p.id;
      a.dataset.label = p.label;
      a.addEventListener('click', setClick);
      a.addEventListener('keydown', setClick);
      box.appendChild(a);
      var o = document.createElement('option');
      o.value = p.id;
      o.textContent = p.label;
      opt.appendChild(o);
    });
    nav.appendChild(box);
    pick.appendChild(opt);
  });
  setMark();
}
function setClick(e) {
  var a = e.currentTarget;
  if (e.type === 'keydown') { if (e.key !== ' ' && e.key !== 'Spacebar') return; }
  else if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
  e.preventDefault();
  setOpen(a.dataset.set);
}
function setMark() {
  var nav = document.getElementById('set-nav'), pick = document.getElementById('set-pick');
  if (nav) [].forEach.call(nav.querySelectorAll('a.tab'), function (a) { if (a.dataset.set === SET_PAGE) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  if (pick && SET_PAGES[SET_PAGE] && pick.querySelector('option[value="' + SET_PAGE + '"]')) pick.value = SET_PAGE;
}
function setSection(part) {
  var body = document.getElementById('set-body');
  return body ? body.querySelector('#sp-' + part) : null;
}
function setBuild() {
  var body = document.getElementById('set-body');
  if (!body || body.firstChild) return;
  var made = {};
  SET_MAP.pages.forEach(function (p) {
    var part = setPartOf(p.id);
    if (made[part]) return;
    made[part] = true;
    var sec = el('section', 'set-page' + (p.group === 'you' ? ' set-you' : '') + (p.id === 'integrations' ? ' set-integ' : ''));
    sec.id = 'sp-' + part;
    sec.hidden = true;
    sec.dataset.part = part;
    var layout = SET_LAYOUT[p.id] || ['feats', 'widget', 'keys'];
    if (p.group === 'you') {
      var held = document.querySelector('#set-parts [data-part="' + p.id + '"]');
      if (held) sec.appendChild(held);
      body.appendChild(sec);
      return;
    }
    layout.forEach(function (what) {
      if (what === 'feats') { var f = el('div', 'admin set-feats'); f.dataset.for = part; sec.appendChild(f); }
      else if (what === 'keys') { if (SET_OWN.indexOf(p.id) >= 0) return; var k = el('div', 'admin set-keys'); k.id = 'sk-' + part; sec.appendChild(k); }
      else (SET_WIDGETS[part] || SET_WIDGETS[p.id] || []).forEach(function (wid) {
        var w = el('div', 'admin' + (wid === 'pqc' ? ' pqc-box' : ''));
        w.id = wid;
        if (SET_LOADING[wid]) w.appendChild(el('p', 'muted', SET_LOADING[wid]));
        sec.appendChild(w);
      });
    });
    body.appendChild(sec);
  });
  setMenu();
  var pick = document.getElementById('set-pick');
  pick.addEventListener('change', function () { if (SET_PAGES[pick.value]) setOpen(pick.value); });
}
function setTitle(page) {
  var title = document.getElementById('set-title'), note = document.getElementById('set-note'), text = setNoteText(page);
  title.textContent = tx(setLabel(page));
  note.textContent = text;
  note.hidden = !text;
}
function setNoteText(id) {
  var t = SET_NOTES[id];
  if (!t) return '';
  return tx(t).replace('{brand}', brandName());
}
var SET_SHOWN = '';
function setShow() {
  var page = SET_PAGE;
  if (SET_SHOWN && SET_SHOWN !== page) setLeave(SET_SHOWN);
  SET_SHOWN = page;
  SET_AUTO = SET_AUTO && page === setHome();
  if (!SET_AUTO) save(SET_LAST_KEY, page);
  setMenu();
  var body = document.getElementById('set-body'), part = setPartOf(page);
  [].forEach.call(body.children, function (sec) { sec.hidden = sec.dataset.part !== part; });
  setTitle(page);
  if (SET_ACCESS[page] && typeof accWant === 'function') accWant(SET_ACCESS[page]);
  if (setAdminOnly(page) && typeof adminNotices === 'function') adminNotices();
  if (setAdminOn() && FEATS) renderFeatures();
  setLoad(page);
}
function setExit() {
  if (SET_SHOWN) setLeave(SET_SHOWN);
  SET_SHOWN = '';
}
function setLeave(from) {
  var gone = setSection(setPartOf(from));
  if (gone && setPartOf(from) !== setPartOf(SET_PAGE)) [].forEach.call(gone.querySelectorAll('.set-feats, .set-keys'), function (box) { box.textContent = ''; });
  if (typeof clearAccessSecret === 'function' && setPartOf(from) === 'access') clearAccessSecret();
  if (from === 'integrations' && typeof intLeave === 'function') intLeave();
}
function setLoad(page) {
  if (!setAdminOn() && page !== 'integrations') { if (page === 'you-email' && typeof ntMailAgain === 'function') ntMailAgain(); return; }
  if (page === 'you-email' && typeof ntMailAgain === 'function') ntMailAgain();
  if (page === 'integrations') {
    if (typeof intShow === 'function') intShow();
    if (setAdminOn()) loadAdmin();
    return;
  }
  if (SET_PAGES[page].group === 'you') return;
  var kind = page === 'ai-providers' || page === 'ai-models' || page === 'ai-guard' ? 'ai' : SET_ACCESS[page] ? 'access' : page === 'workspace-others' ? 'workspaces' : page === 'workspace-changes' ? 'changes' : 'admin';
  if (kind === 'ai') loadAi();
  else if (kind === 'access') loadAccess();
  else if (kind === 'workspaces') loadInstances();
  else if (kind === 'changes') loadChanges();
  else loadAdmin();
  if (typeof markTab === 'function') markTab();
}
function setItems(page) {
  var feats = {}, covered = adminCoveredKeys();
  featKeys().forEach(function (k) { feats[k] = 1; });
  return adminItems().filter(function (i) {
    if (setPageOf(i.key, i) !== page || i.plugin || feats[i.key] || covered[i.key]) return false;
    return [SIGNIN_GROUP, MCP_GROUP, INSTANCES_GROUP].indexOf(i.group) < 0;
  });
}
function setFeatsOf(page) {
  return featItems().filter(function (f) { return setPageOf(f.key) === page; });
}
function setFeatBox() { var sec = setSection(setPartOf(SET_PAGE)); return sec ? sec.querySelector('.set-feats') : null; }
function renderFeatures() {
  var box = setFeatBox();
  if (!box || !FEATS || typeof curTab === 'undefined' || curTab !== SET_TAB) return;
  var keep = document.activeElement && box.contains(document.activeElement) ? document.activeElement.id : null;
  box.textContent = '';
  var list = setFeatsOf(SET_PAGE);
  if (list.length) {
    var grid = accText('div', 'feat-grid');
    list.forEach(function (f) { grid.appendChild(featCard(f)); });
    box.appendChild(grid);
  }
  if (keep && document.getElementById(keep)) document.getElementById(keep).focus();
}
function renderAdmin(saved) {
  var sec = setSection(setPartOf(SET_PAGE)), box = sec ? sec.querySelector('.set-keys') : null;
  if (!box || !ADMIN || SET_OWN.indexOf(SET_PAGE) >= 0 || typeof curTab === 'undefined' || curTab !== SET_TAB) return;
  adminKeep(box, saved, function () {
    box.textContent = '';
    var all = setItems(SET_PAGE), switches = all.filter(function (i) { return i.group === FEATURES_GROUP; }), rest = all.filter(function (i) { return i.group !== FEATURES_GROUP; });
    if (SET_PAGE === SET_PROBE) {
      if (all.length && !intRO()) {
        var pr = el('section', 'adm-grp set-probe');
        pr.appendChild(accText('h3', null, 'Reachability probe'));
        admCards(pr, all);
        box.appendChild(pr);
      }
    } else {
      if (switches.length) {
        var top = el('section', 'adm-grp set-switches');
        admCards(top, switches);
        box.appendChild(top);
      }
      if (rest.length) {
        var grp = el('section', 'adm-grp set-rows');
        admCards(grp, rest);
        box.appendChild(grp);
      }
    }
    if (SET_PAGE === 'slack-talk' && ADMIN_TALK) {
      var tb = document.getElementById('set-talk');
      if (tb) { tb.textContent = ''; tb.appendChild(talkGroup()); }
    }
    renderFeatures();
    setOverview();
    setReveal();
  });
}
function setReveal() {
  var want = SET_REVEAL;
  if (!want || !setIs(want.page)) return;
  SET_REVEAL = null;
  var sec = setSection(setPartOf(want.page));
  if (!sec) return;
  var hit = [].filter.call(sec.querySelectorAll('.adm-row, .aiu-row, .feat, .sso-f, .sso-sw'), function (n) { return n.dataset.key === want.key || (!!want.id && n.dataset.id === want.id); })[0];
  if (!hit) return;
  var fold = hit.closest('details');
  if (fold) fold.open = true;
  hit.classList.add('adm-hit');
  setTimeout(function () { hit.classList.remove('adm-hit'); }, SET_HIT_MS);
  hit.scrollIntoView({block: 'center'});
  var ctl = hit.classList.contains('aiu-row') ? hit.querySelector('select.aiu-in') : null;
  if (ctl && !ctl.disabled) { ctl.focus({preventScroll: true}); return; }
  hit.tabIndex = -1;
  hit.focus({preventScroll: true});
}
function setFind(key, label) {
  var feature = featItems().filter(function (f) { return f.key === key; })[0], page = setPageOf(key, adminItems().filter(function (i) { return i.key === key; })[0]);
  if (!setCan(page)) return;
  SET_REVEAL = {page: page, key: key, id: feature ? feature.id : null, label: label};
  if (setIs(page)) { setReveal(); return; }
  setOpen(page);
}
function setOverview() {
  var box = document.getElementById('ai-over');
  if (!box || !setIs('ai-overview')) return;
  var i = typeof INV_INFO !== 'undefined' && INV_INFO ? INV_INFO : {}, keep = document.activeElement && box.contains(document.activeElement) ? document.activeElement.id : null;
  box.textContent = '';
  var sec = el('section', 'adm-grp set-over');
  var list = el('dl', 'set-state');
  var row = function (k, v, cls) {
    var d = el('div', 'set-state-r' + (cls ? ' ' + cls : ''));
    d.appendChild(el('dt', null)).textContent = k;
    d.appendChild(el('dd', null)).textContent = v;
    list.appendChild(d);
  };
  var off = ME_FEATURES && ME_FEATURES.investigator === false;
  row(tx('Mode'), i.mode ? String(i.mode) : '\u2013');
  row(tx('State'), off ? tx('Switched off') : i.stopped ? tx('Stopped') + (i.stopped.by ? ' \u00b7 ' + i.stopped.by + ' ' + dayhm(i.stopped.at) : '') : i.mode === 'off' ? tx('Off') : tx('Running'), i.stopped ? 'k-warn' : '');
  row(tx('Spent today'), i.cap != null ? usdText(i.spentToday) + ' / ' + usdText(i.cap) : '\u2013');
  row(tx('Which model runs'), typeof cardModelSummary === 'function' ? cardModelSummary().replace(/^Which model runs:\s*/, '') : '\u2013');
  sec.appendChild(list);
  var line = accText('p', 'adm-help', 'Stop and Resume are in the Investigator menu at the top.');
  sec.appendChild(line);
  var known = typeof INV_INFO !== 'undefined' && !!INV_INFO;
  if (off) {
    var gone = accText('p', 'adm-help', 'The AI investigator is switched off');
    gone.id = 'set-inv-off';
    sec.appendChild(gone);
  } else if (known && i.mode && i.mode !== 'off') {
    var open = accText('button', 'btn sec small', 'Open the Investigator menu');
    open.type = 'button';
    open.id = 'set-inv-menu';
    open.setAttribute('data-inv-open', '');
    open.addEventListener('click', function (e) { if (typeof openInvMenu === 'function') openInvMenu(e); });
    sec.appendChild(open);
  } else if (known) {
    var note = accText('p', 'adm-help', 'The Investigator menu is hidden while the mode is off. Set a mode on this page and the menu appears at the top.');
    note.id = 'set-inv-off';
    sec.appendChild(note);
  }
  box.appendChild(sec);
  if (keep && document.getElementById(keep)) document.getElementById(keep).focus();
}
document.addEventListener('skopax:state', function () { if (typeof curTab !== 'undefined' && curTab === SET_TAB) setOverview(); });
setBuild();
