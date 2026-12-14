var OPENK = {};
var SEEN_END = {handled: 'resolved', fixed: 'resolved', duplicate: 'resolved', 'auto-resolved': 'auto-resolved', progress: 'In progress', muted: 'muted', known: 'marked known noise', cleared: 'cleared, nobody acted', open: 'still open'};
var CARD_RUNS = {}, RUNS_TTL = 60000, RUNS_LIMIT = 10, SHOT_KEEP_DAYS = 30, SHOT_SEEN = {};
var RUN_TRIGGER = {cards: 'Investigate (auto)', action: 'Investigate', slack: 'Slack request', ask: 'Page request', assess: 'Report assessment'};
var CARD_ASK = {}, ASK_TEXT = {}, ASK_POLL_MS = 15000, ASK_WAIT_MS = 600000;
var ASK_IN_TIP = 'One question about this card: it opens a private chat with the card attached and this question as the first message, answered from the connected integrations, such as prod logs, metrics, code and tickets.';
var ASK_GO_TIP = 'Opens a private chat about this card with this question; it counts toward your chat messages per day';

function people(a) {
  var P = {}, order = [];
  function add(name, w, ref) {
    if (!P[name]) { P[name] = {name: name, w: 0, refs: []}; order.push(name); }
    P[name].w += w;
    if (!P[name].refs.some(function (r) { return r.url === ref.url && r.what === ref.what; })) P[name].refs.push(ref);
  }
  if (a.owner) {
    var tk = ticketKey(a.ticket);
    add(ownerName(a.owner), 1e9, {what: 'assignee' + asgHow(a, ', '), title: tk || brandName(), date: '', url: tk ? jiraHref(tk) : ''});
  }
  var row = S.filter(function (s) { return s.svc === a.svc && s.ns === a.ns && s.deployedAt && s.imageBy; })[0];
  if (row && a.firstSeen) {
    var gap = Math.round((new Date(a.firstSeen) - new Date(row.deployedAt)) / 60000);
    if (gap >= -5 && gap <= 180) (row.imageBy.names || []).forEach(function (n) {
      add(n, 1000, {what: 'deployed ' + row.imageBy.sha + ' ' + Math.max(gap, 0) + ' min before it started', title: row.imageBy.title, date: row.imageBy.date, url: row.imageBy.url});
    });
  }
  codeOf(a).forEach(function (c) {
    var r = String(c.lines || '').split('-'), total = r[1] ? (+r[1] - +r[0] + 1) : 1;
    (c.by || []).forEach(function (b) {
      add(b.name, b.lines, {what: 'last changed ' + c.label + (total > 1 ? ' (' + b.lines + ' of ' + total + ' lines)' : ''), title: b.title, date: b.date, url: b.url});
    });
  });
  return order.map(function (n) { return P[n]; }).sort(function (x, y) { return y.w - x.w; }).slice(0, 3);
}
function codeOf(a) { return (a.code || []).filter(function (c) { return String(c.url).startsWith('https://'); }); }
function isFix(c) { return typeof c.current === 'string' && typeof c.suggestion === 'string' && c.suggestion !== ''; }
function fixesOf(a) { return codeOf(a).filter(isFix); }
function diffRows(a, b) {
  var n = a.length, m = b.length, L = [], i, j, out = [];
  for (i = n; i >= 0; i--) {
    L[i] = [];
    for (j = m; j >= 0; j--) L[i][j] = i === n || j === m ? 0 : a[i] === b[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  }
  i = 0; j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { out.push({k: ' ', o: i, n: j, t: a[i]}); i++; j++; }
    else if (j < m && (i === n || L[i][j + 1] > L[i + 1][j])) { out.push({k: '+', n: j, t: b[j]}); j++; }
    else { out.push({k: '-', o: i, t: a[i]}); i++; }
  }
  return out;
}
function fixHtml(c, j) {
  var r = String(c.lines || '').split('-'), first = parseInt(r[0], 10) || 1, span = r[1] ? (+r[1] - +r[0] + 1) : 1;
  var rows = diffRows(c.current.split('\n'), c.suggestion.split('\n')).map(function (r) {
    return '<tr class="' + (r.k === '-' ? 'del' : r.k === '+' ? 'add' : 'ctx') + '"><td class="ln">' + (r.o == null ? '' : first + r.o) + '</td><td class="ln">' + (r.n == null ? '' : first + r.n) + '</td>' +
      '<td class="mk">' + (r.k === ' ' ? '' : r.k) + '</td><td class="cd">' + esc(r.t) + '</td></tr>';
  }).join('');
  var by = (c.by || []).map(function (b) {
    var t = String(b.url).startsWith('https://') ? '<a href="' + esc(b.url) + '" target="_blank" rel="noopener">' + esc(b.title) + ' ↗</a>' : esc(b.title);
    return '<li><span class="fix-l">Last changed by</span> <b>' + esc(b.name) + '</b> · ' + esc(b.lines + ' of ' + span + (span === 1 ? ' line' : ' lines')) + ' · ' + t + ' <span class="d">' + esc(b.date) + '</span></li>';
  }).join('');
  var at = (c.repo || '?') + ' · ' + (c.path || c.label) + ':' + c.lines + ' @ ' + (c.sha || 'master');
  return '<section class="fix"><div class="fix-h"><h5>Suggested fix (untested)</h5>' +
    '<button type="button" class="btn sec small fix-copy" data-fix="' + j + '" title="Copy the suggested lines; it is untested, verify before you use it">Copy</button></div>' +
    '<p class="fix-at"><a href="' + esc(c.url) + '" target="_blank" rel="noopener" title="These lines in GitLab at the commit they were read at">' + esc(at) + ' ↗</a></p>' +
    (by ? '<ul class="fix-by">' + by + '</ul>' : '') + (c.note ? '<p class="fix-what">' + esc(c.note) + '</p>' : '') +
    '<div class="diff" tabindex="0" role="region" aria-label="' + esc('Current lines and the suggested fix for ' + at) + '"><table><tbody>' + rows + '</tbody></table></div></section>';
}
document.addEventListener('click', function (e) {
  var b = e.target.closest && e.target.closest('#anoms .fix-copy');
  if (!b) return;
  var key = b.closest('article.inc').dataset.key, a = ALL.filter(function (x) { return x.key === key; })[0], c = a && fixesOf(a)[+b.dataset.fix];
  function shown(t) { b.textContent = t; setTimeout(function () { b.textContent = 'Copy'; }, 2000); }
  if (!c || !navigator.clipboard) { shown('Select the text to copy'); return; }
  navigator.clipboard.writeText(c.suggestion).then(function () { shown('Copied'); }, function () { shown('Select the text to copy'); });
});
function draftOf(a) { var d = a.slackDraft; if (!d || !d.text) return null; if (!a.resolvedBackAt) return d; var made = Date.parse(d.since || d.at); return made >= Date.parse(a.resolvedBackAt) ? d : null; }
function draftSent(a) { var d = draftOf(a), p = a.slackPost; return !!(d && p && Date.parse(p.at) >= Date.parse(d.at)); }
function draftLive(a) { return open.indexOf(a) >= 0 || stale.indexOf(a) >= 0; }
function updateText(a) {
  var t = [];
  if (a.triage === 'progress') t.push('In progress' + (a.ticket ? ': ' + a.ticket : '') + '.');
  else if (a.triage === 'handled') t.push('Checked, no action needed.');
  if (a.status === 'cleared' && a.clearedAt) t.push(hm(a.clearedAt) + (eventCause(a) ? ' it stopped after the event.' : ' it stopped firing.'));
  return t.join(' ') || 'Update: ';
}
var AUTO_BY = 'auto · Claude draft';
function autoSentBy(drafted) { var t = String(drafted == null ? '' : drafted), label = isTokenActor(t) && t !== 'token:bootstrap' ? tokenActorLabel(t, '') : ''; return (t === 'server' ? brandName() : label || investigatorName()) + ' \u00b7 auto-sent'; }
function draftBy(by, drafted) { return isTokenActor(by) ? tokenActorLabel(by, 'Investigator') : !by || isInvestigatorBy(by) ? investigatorName() : by === AUTO_BY ? autoSentBy(drafted) : String(by).split('@')[0]; }
function autoArmed(x) {
  var s = x.autoSend, d = draftOf(x);
  return s && s.at && !s.holdBy && !s.claimedAt && d && s.draftAt === d.at && !draftSent(x) ? s : null;
}
var OLD_TEXT = 'Not posted: the text was more than an hour old when Slack was ready';
function skippedText(x) { return (x.slackSkipped || {}).why === 'old' ? OLD_TEXT : SKIPPED_TEXT; }
function skippedTip(x) { return (x.slackSkipped || {}).why === 'old' ? OLD_TEXT : SKIPPED_TIP; }
var SKIPPED_TEXT = 'Not posted: auto-send is off', SKIPPED_TIP = 'The investigator wanted to post this to Slack, but Slack auto-send is off in Settings \u203a Slack & Chat \u203a Slack. Send to Slack still posts it by hand.';
function postFailed(x) { var s = x.autoSend || {}; return s.failedAt && s.claimedAt ? s : null; }
function notPosted(x, card) {
  var d = draftOf(x);
  if (!d || draftSent(x)) return '';
  var failed = postFailed(x);
  if (failed) return 'Slack post failed' + (failed.error ? ': ' + failed.error : '');
  if (d.notAutoSent) return 'Not posted: the run read suspicious text';
  return '';
}
function draftStatus(x, card) {
  var d = draftOf(x);
  if (!d || draftSent(x)) return '';
  var s = x.autoSend || {}, why = notPosted(x, card);
  if (why) return why + (d.notAutoSent && !postFailed(x) ? ' (' + d.notAutoSent + '); check it and use Send to Slack' : '; use Send to Slack to try again');
  var stopped = 'Not posted: the card stopped, was muted, merged or resolved first; Send to Slack still posts it';
  if (card !== false && x.key && !s.claimedAt && (done(x) || !draftLive(x))) return stopped;
  if (s.failedAt && !s.claimedAt && s.at) return 'Slack post failed' + (s.error ? ': ' + s.error : '') + '; trying again at ' + hm(s.at);
  if (autoArmed(x) && ME_FEATURES['slack-autosend'] === false) return SKIPPED_TEXT;
  if (s.claimedAt || autoArmed(x)) return 'Posting to Slack now';
  return stopped;
}
function linkify(t) {
  return String(t).split(/(https:\/\/[^\s<>"']+)/).map(function (p, j) {
    if (!(j % 2)) return esc(p);
    var url = p, tail = '';
    while (/[.,:;!?)]$/.test(url) && (!url.endsWith(')') || url.split(')').length > url.split('(').length)) { tail = url.slice(-1) + tail; url = url.slice(0, -1); }
    return '<a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(url) + '</a>' + esc(tail);
  }).join('');
}
var ICON_SEND = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>';
function statusTip(x, card) { var t = x ? draftStatus(x, card) : ''; return t ? '\n' + t : ''; }
function draftTip(d, x) { return d.text + '\n\n' + draftBy(d.by) + ' \u00b7 ' + dayhm(d.at) + statusTip(x) + '\nFull text in the expanded card'; }
var ICON_LINK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>';
function copyUrl(url, b) {
  var word = b.querySelector('.lbl') ? 'lbl' : 'sr';
  function shown(text) { menuNote(b, text); b.innerHTML = ICON_LINK + esc(text); setTimeout(function () { b.innerHTML = ICON_LINK + (b.classList.contains('icon') ? '<span class="' + word + '">Copy link</span>' : 'Copy link'); }, 2000); }
  if (!navigator.clipboard) { history.replaceState(null, '', url); shown('Link is in the address bar'); return; }
  navigator.clipboard.writeText(url).then(function () { shown('Copied'); }, function () { history.replaceState(null, '', url); shown('Link is in the address bar'); });
}
function pageLink(a) {
  if (!String(a.url || '').startsWith('https://')) return '';
  return '<a class="tag open-page" href="' + esc(a.url) + '" target="_blank" rel="noopener" title="' + esc('Open ' + a.url) + '">' + ICON_LINK + 'Open page<span aria-hidden="true">↗</span></a>';
}
function teamsTag(posts) {
  var named = function (r) { return mapGet(TAG_NAMES, r) || r; };
  var plugins = posts.map(function (p) { return p.plugin || 'teams'; }).filter(function (x, i, l) { return l.indexOf(x) === i; });
  return plugins.map(function (plugin) {
    var mine = posts.filter(function (p) { return (p.plugin || 'teams') === plugin; }), words = routePosted(plugin);
    var last = mine[mine.length - 1], routes = mine.map(function (p) { return named(p.route); }).filter(function (x, i, l) { return l.indexOf(x) === i; });
    var tip = mine.map(function (p) { return dayhm(p.at) + ' · ' + named(p.route) + ' · ' + draftBy(p.by); }).join('\n');
    return '<span class="tag k-good teams-sent" data-plugin="' + esc(plugin) + '" title="' + esc(words[0] + ':\n' + tip) + '">' + ICON_SEND + esc(words[1]) + ' · ' + esc(routes.join(', ')) + ' ' + esc(dayhm(last.at)) + '</span>';
  }).join('');
}
function goneText(a) { return 'The page answers HTTP ' + a.gone.status + ' since ' + dayhm(a.gone.since) + ': if it was taken down on purpose, Resolve this card.'; }
function draftTag(a) {
  var d = draftOf(a), p = a.slackPost;
  if (!d) return a.slackSkipped && !p ? '<span class="tag k-muted slack-rec not-posted" title="' + esc(skippedTip(a)) + '">' + ICON_SEND + '<span class="tag-t">' + esc(skippedText(a)) + '</span></span>' : '';
  if (draftSent(a)) return '<span class="tag k-good slack-rec sent" title="' + esc('Posted to Slack ' + dayhm(p.at) + ' by ' + draftBy(p.by, d.by) + '\n\n' + d.text) + '">' + ICON_SEND + slackLink(p.permalink, 'Sent to Slack ' + dayhm(p.at)) + '</span>';
  var why = notPosted(a);
  if (why) return '<span class="tag k-warn slack-rec not-posted" title="' + esc(draftTip(d, a)) + '">' + ICON_SEND + '<span class="tag-t">' + esc(why) + '</span></span>';
  return '';
}
function draftHtml(a, i) {
  var d = draftOf(a);
  if (!d) return '';
  return blockFold('draft', 'sdraft', '<div class="sdraft-h"><h5>Slack post<span class="h5n sdraft-by">' + esc(draftBy(d.by)) + ' · ' + esc(dayhm(d.at)) + '</span></h5>' +
    '<button type="button" class="btn sec small draft-copy" title="Copy the text, e.g. to send it to one person instead of the channel">Copy</button></div>',
    '<p class="sdraft-t">' + linkify(d.text) + '</p>' + (draftStatus(a) ? '<p class="sdraft-status muted">' + esc(draftStatus(a)) + '</p>' : '') + shotsHtml({screenshots: d.screenshots, startedAt: d.at}));
}
function numLink(a) {
  if (!a.num) return '';
  return '<a class="tag num-link" href="#c=' + esc(a.num) + '" title="' + esc('Card #' + a.num + ': opens it in the side panel; Copy link gives the link to send') + '">#' + esc(a.num) + '</a>';
}
var ASG_NOTE = {};
function asgHow(a, lead) {
  var how = a.assigned ? 'set by ' + draftBy(a.assigned.by) + ' ' + dayhm(a.assigned.at) : String(a.owner || '').indexOf('@') > 0 ? 'took the card' : a.ticket ? 'from the Jira ticket' : '';
  return how ? lead + how : '';
}
function asgTag(a) {
  return a.owner ? '<span class="tag plain asg-tag" title="' + esc('Assigned to ' + a.owner + asgHow(a, ' · ')) + '">@' + esc(ownerName(a.owner)) + '</span>' : '';
}
function bizLead(b) { return b && b.kind === 'info' ? 'Info' : 'Recommended'; }
function bizTags(a) { return bizTagList(a).join(''); }
function chipRow(list) {
  list = list.filter(Boolean);
  if (list.length <= 3) return list.join('');
  return list.slice(0, 3).join('') + '<button type="button" class="tag plain tag-more" aria-expanded="false" title="' + esc(tx('Show more')) + '">+' + (list.length - 3) + '</button><span class="tag-rest" hidden>' + list.slice(3).join('') + '</span>';
}
document.addEventListener('click', function (e) {
  var b = e.target.closest && e.target.closest('.tag-more');
  if (!b) return;
  var rest = b.nextElementSibling;
  if (rest && rest.classList.contains('tag-rest')) rest.hidden = false;
  b.setAttribute('aria-expanded', 'true');
  b.hidden = true;
});
document.addEventListener('click', function (e) {
  var b = e.target.closest && e.target.closest('.h-tog'), list = b && b.nextElementSibling;
  if (!list || !list.classList.contains('h-rows')) return;
  var full = list.classList.contains('h-clamp');
  list.classList.toggle('h-clamp', !full);
  b.setAttribute('aria-expanded', full ? 'true' : 'false');
  b.textContent = full ? 'Show less' : 'Show more';
  save(FOLD_KEY + 'hist', full ? '1' : '0');
});
function bizTagList(a) {
  return (a.tags || []).map(function (t) {
    var tip = tagName(t.id) + ' · tagged by ' + tagBy(t) + ' ' + dayhm(t.at) + (mapGet(TECH_TAGS, t.id) ? '\n\nTo fix this card, ' + mapGet(TECH_TAGS, t.id) : a.business && a.business.text ? '\n\n' + (a.business.why ? 'Why: ' + a.business.why + '\n' : '') + bizLead(a.business) + ': ' + a.business.text : '\n\nNo action written yet, so nothing goes to Teams');
    return '<span class="tag biz-tag ' + tagClass(t.id) + (mapGet(TECH_TAGS, t.id) ? ' tech-tag' : '') + '"' + (tagBuiltin(t.id) ? '' : ' data-no-tx') + ' title="' + esc(tip) + '">' + esc(tagName(t.id)) + '</span>';
  });
}
function bizHtml(a, i) {
  var b = a.business || {}, on = tagIds(a).filter(function (id) { return !mapGet(TECH_TAGS, id); }), off = a.tagsOff || [];
  var btns = Object.keys(TAG_NAMES).map(function (id) {
    var t = (a.tags || []).filter(function (x) { return x.id === id; })[0];
    var tip = t ? tagName(id) + ': tagged by ' + tagBy(t) + ' ' + dayhm(t.at) + '. Click to remove; the rules and the investigator then leave it off'
      : (mapGet(TECH_TAGS, id) ? 'Tag as ' + tagName(id) + ': ' + mapGet(TECH_TAGS, id) + '. The card goes in full, once, to a Teams channel whose route takes tag:' + id + '; it needs no sentence'
        : 'Tag for ' + tagName(id) + ': the card goes to its Teams channel once, when it has a business sentence') + (off.indexOf(id) >= 0 ? ' (someone removed this tag earlier)' : '');
    return '<button type="button" class="btn sec small op-btn biz-tb ' + tagClass(id) + '" data-tag="' + esc(id) + '" aria-pressed="' + (t ? 'true' : 'false') + '" data-tip="' + esc(tip) + '" title="' + esc(tip) + '">' + (tagBuiltin(id) ? esc(tagName(id)) : '<span data-no-tx>' + esc(tagName(id)) + '</span>') + '</button>';
  }).join('');
  var editTip = 'Write why it matters (Why, shown first), then what you recommend the business team does (Recommended) or what they only need to know (Info): plain language, no technical detail';
  var n = bizNote(a);
  return '<section class="biz"><div class="biz-h"><h5>Tags</h5><span class="biz-tbs">' + btns + '</span></div>' +
    '<details class="blk biz-note" data-fold="biz"' + foldAttr('biz') + '><summary class="chev"><div class="biz-nh"><h5>Business note' + (b.text ? '<span class="h5n biz-by">' + esc(tagBy(b)) + ' \u00b7 ' + esc(dayhm(b.at)) + '</span>' : '') + '</h5>' +
    '<button type="button" class="btn sec small op-btn biz-edit" data-tip="' + esc(editTip) + '" title="' + esc(editTip) + '"' + (n.button ? '' : ' hidden') + '>' + esc(n.button) + '</button></div></summary>' +
    '<p class="biz-why"' + (b.text && b.why ? '' : ' hidden') + '><b>Why:</b> ' + esc(b.why || '') + '</p>' +
    '<p class="biz-txt' + (b.text ? '' : ' muted') + (n.hint ? ' biz-hint' : '') + '"' + (b.text ? ' hidden' : '') + '>' + (b.text ? '<b>' + bizLead(b) + ':</b> ' + esc(b.text) : esc(n.empty)) + '</p>' +
    '<div class="reason biz-form" hidden><textarea id="biz-' + i + '" maxlength="500" rows="2" aria-label="What we recommend the business team does, for ' + esc(svcName(a) + ' ' + a.label) + '" placeholder="Recommended: a recommendation, e.g. we recommend changing the product page title back to Garden Chairs. Empty and Save removes it.">' + esc(b.text || '') + '</textarea>' +
    '<input type="text" class="biz-why-in" maxlength="300" aria-label="Why, in business terms" placeholder="Why, shown first: what users see or lose" value="' + esc(b.why || '') + '">' +
    '<select class="biz-kind" aria-label="Action or information" title="Recommended: we recommend the team changes something itself. Info: the team only needs to know, engineering fixes it."><option value="action"' + (b.kind === 'info' ? '' : ' selected') + '>Recommended: they act</option><option value="info"' + (b.kind === 'info' ? ' selected' : '') + '>Info: they only need to know</option></select>' +
    '<button type="button" class="btn small op-btn biz-save">Save</button><button type="button" class="btn sec small biz-cancel">Cancel</button></div></details></section>';
}
var BIZ_HINT = 'Tag a business team to write a note';
var BIZ_EMPTY = 'No action written yet: nothing goes to Teams until one is written.';
function bizTeams(a) { return tagIds(a).filter(function (id) { return !mapGet(TECH_TAGS, id); }); }
function bizNote(a) {
  var teams = bizTeams(a), text = a.business && a.business.text;
  if (!teams.length) return {button: '', hint: true, empty: BIZ_HINT};
  return {button: text ? 'Edit note' : 'Write note for ' + teams.map(tagName).join(', '), hint: false, empty: BIZ_EMPTY};
}
function bizNoteSync(a, box) {
  var n = bizNote(a), b = a.business, edit = box.querySelector('.biz-edit'), p = box.querySelector('.biz-txt'), w = box.querySelector('.biz-why');
  edit.textContent = n.button;
  edit.hidden = !n.button;
  if (!n.button) box.querySelector('.biz-form').hidden = true;
  if (b && b.text) p.innerHTML = '<b>' + bizLead(b) + ':</b> ' + esc(b.text); else p.textContent = n.empty;
  p.classList.toggle('muted', !(b && b.text));
  p.hidden = !!(b && b.text);
  p.classList.toggle('biz-hint', n.hint);
  w.innerHTML = '<b>Why:</b> ' + esc((b && b.why) || '');
  w.hidden = !(b && b.text && b.why);
}
var RULED_KIND = {known: 'Known noise', muted: 'Muted', progress: 'In progress'};
function ruledHtml(v) {
  var kind = RULED_KIND[v.kind] ? '<span>' + esc(RULED_KIND[v.kind]) + '</span>' : resKindHtml(resolutionOf({resolution: {kind: v.kind, ref: v.ref}}));
  var by = v.by ? ' ' + tx('by {0}').replace('{0}', function () { return '<span data-no-tx>' + esc(resWho(v.by)) + '</span>'; }) : '';
  var at = v.at ? ', <span data-no-tx>' + esc(dayMonth(new Date(v.at))) + '</span>' : '';
  return '<span class="seen-ruled" title="A person decided an earlier occurrence of this card; the investigator starts from it"><span>Ruled</span> ' + kind + by + at + '</span>';
}
function seenHtml(a) {
  var s = a.seenBefore;
  if (!s) return '';
  var parts = [];
  if (s.ruled && s.ruled.kind) parts.push(ruledHtml(s.ruled));
  if (s.count) {
    var r = outcomeHtml(s.outcome, s.resolution) && resolutionOf(s);
    var t = 'Seen before: ' + (s.count === 1 ? 'once' : s.count + ' times') + (s.lastAt ? ', last ' + daytime(s.lastAt) : '') + (s.outcome ? ', ' + (r ? 'resolved as' : SEEN_END[s.outcome] || s.outcome) : '');
    var ticket = s.ticket && !(r && r.ref === s.ticket) ? ' · ticket ' + jiraLinks(s.ticket) : '';
    parts.push(r ? '<span class="seen-how"><span>' + esc(t) + '</span> ' + resolutionHtml(r) + ticket + '</span>' : '<span>' + esc(t) + ticket + '</span>');
  }
  if (s.slack && s.slack.line && s.slack.at) parts.push('<span>' + esc('Asked in Slack ' + daytime(s.slack.at) + ': ' + s.slack.line) + '</span>');
  if (!parts.length) return '';
  return '<p class="seen-line" title="Earlier occurrences of this card, from the card history (kept for a year); the investigator reads them with past_cards before a deep dive">' + parts.join('') + '</p>';
}
function runLine(r) { return String(r.recap || '').split('\n').map(function (x) { return x.trim(); }).filter(Boolean)[0] || ''; }
function askRun(key) {
  var p = CARD_ASK[key], c = CARD_RUNS[key];
  if (!p || !c) return null;
  return (c.rows || []).filter(function (r) { return r.actionId === p.id; })[0] || null;
}
function askWaitHtml(key) {
  var p = CARD_ASK[key], i = window.INV_INFO || {};
  if (!p || askRun(key)) return '';
  var st = p.ended ? p.ended.status : p.expired ? 'expired' : 'waiting';
  var note = st === 'done' ? p.ended.result : st === 'failed' ? 'The request failed: ' + (p.ended.result || 'see History') : st === 'cancelled' ? 'Cancelled before the investigator took it.'
    : st === 'expired' ? 'No answer after 10 minutes. The investigator may be stopped or busy; open the card again later to look.'
    : i.stopped ? 'Asked by you · the investigator is stopped and picks it up once resumed'
    : i.cap && i.spentToday >= i.cap ? 'Asked by you · the investigator reached today’s ' + usdText(i.cap) + ' cap and picks it up after midnight (' + (SERVER_TZ || 'server time') + ')'
    : 'Asked by you · the investigator picks it up within about 2 minutes';
  var tag = {done: ['k-info', 'small talk'], failed: ['k-crit', 'failed'], cancelled: ['k-muted', 'cancelled'], expired: ['k-muted', 'no answer yet'], waiting: ['k-info', 'waiting']}[st];
  return '<li class="ask-wait' + (st === 'done' ? ' talk' : '') + '"><span class="rt">' + esc(dayhm(p.at)) + '</span><b>Page request</b><span class="tag ' + tag[0] + '">' + tag[1] + '</span>' +
    '<span class="rl">' + esc(p.text) + '</span><span class="ra">' + esc(note) + '</span></li>';
}
function askStatus(list) {
  Object.keys(CARD_ASK).forEach(function (key) {
    var p = CARD_ASK[key];
    var x = p.ended ? null : (list || []).filter(function (a) { return a.id === p.id; })[0];
    if (!x || (x.status !== 'failed' && x.status !== 'cancelled') || askRun(key)) return;
    p.ended = {status: x.status, result: x.result || ''};
    clearTimeout(p.timer);
    paintRuns(key);
  });
}
function shotSize(s, long) {
  return s.viewport + ' ' + s.width + ' × ' + s.height + (s.cut ? (long ? ', full page cut at ' + s.height + ' px' : ', cut') : '');
}
function shotBlocked(b) {
  var n = b ? (b.otherHosts || 0) + (b.api || 0) + (b.tracking || 0) : 0;
  return n ? n + ' request' + (n === 1 ? '' : 's') + ' blocked' : '';
}
function shotTip(s) {
  return [s.title || s.finalUrl || s.url, dayhmZone(s.at), shotSize(s), s.status ? 'status ' + s.status : '', shotBlocked(s.blocked), 'click to zoom'].filter(Boolean).join(' · ');
}
function shotMeta(s) {
  var b = s.blocked || {}, parts = [];
  if (b.otherHosts) parts.push(b.otherHosts + ' other host' + (b.otherHosts === 1 ? '' : 's'));
  if (b.api) parts.push(b.api + ' API call' + (b.api === 1 ? '' : 's'));
  if (b.tracking) parts.push(b.tracking + ' tracking');
  return [s.finalUrl || s.url, s.width ? shotSize(s, true) : '', s.status ? 'status ' + s.status : '', parts.length ? 'blocked: ' + parts.join(', ') : ''].filter(Boolean).join(' · ');
}
function shotById(id) { return SHOT_SEEN[id] || null; }
function cardShots(a) {
  var list = (a.screenshots || []).map(function (s) { return typeof s === 'string' ? {id: s} : s; }).filter(function (s) { return s && s.id; });
  var at = list.map(function (s) { return s.at || ''; }).sort().pop() || a.lastSeen || a.firstSeen;
  return list.length ? '<div class="card-shots">' + shotsHtml({screenshots: list, startedAt: at}) + '</div>' : '';
}
function shotsHtml(r, cls) {
  var list = (r.screenshots || []).filter(function (s) { return s && s.id; });
  if (!list.length) return '';
  if (r.startedAt && Date.now() - new Date(r.startedAt).getTime() > SHOT_KEEP_DAYS * 86400000) {
    return '<span class="shots gone">' + list.length + ' screenshot' + (list.length === 1 ? '' : 's') + ', expired after ' + SHOT_KEEP_DAYS + ' days</span>';
  }
  return '<span class="shots' + (cls ? ' ' + cls : '') + '">' + list.map(function (s) {
    SHOT_SEEN[s.id] = s;
    var src = '/api/screenshots/' + encodeURIComponent(s.id), tip = shotTip(s);
    return '<a class="shot' + (s.viewport === 'phone' ? ' phone' : '') + '" href="' + src + '" target="_blank" rel="noopener" data-shot="' + esc(s.id) + '" data-tip="' + esc(tip) + '" title="' + esc(tip) + '">' +
      '<img src="' + src + '" alt="' + esc('Screenshot of ' + (s.finalUrl || s.url) + ', ' + s.viewport) + '" loading="lazy"></a>';
  }).join('') + '</span>';
}
function runsBody(key) {
  var c = CARD_RUNS[key], wait = askWaitHtml(key);
  if (!c || !c.at) return '<p class="muted">Loading runs…</p>';
  if (c.failed && !wait) return '<p class="muted">Runs unavailable.</p>';
  if (!c.rows.length && !wait) return '<p class="muted">No investigator run on this card yet.</p>';
  return '<ul class="runs">' + wait + c.rows.map(function (r) {
    var thread = r.ask && slackThread(r.ask.thread) ? '<a class="thread" href="' + esc(r.ask.thread) + '" target="_blank" rel="noopener" title="The Slack thread this was asked in">Slack thread ↗</a>' : '';
    var page = r.trigger === 'ask';
    var line = page && r.ask ? String(r.ask.by || 'an operator').split('@')[0] + ': ' + r.ask.text : runLine(r);
    var answer = !page ? '' : '<span class="ra">' + (r.recap ? linkify(r.recap).replace(/\n/g, '<br>') : r.outcome === 'running' ? 'Working on it…' : '') + '</span>';
    return '<li' + (page ? ' class="page-ask"' : '') + '><span class="rt">' + esc(dayhm(r.startedAt)) + '</span><b>' + esc((RUN_TRIGGER[r.trigger] || 'Run') + (r.mode === 'shadow' ? ' · shadow' : '')) + '</b>' +
      '<span class="tag ' + (POD_OUT[r.outcome] || 'k-muted') + '">' + esc(r.outcome || '?') + '</span><span class="rl">' + esc(line) + '</span><span class="rlinks">' + thread +
      '<a class="record" href="/api/investigations/' + encodeURIComponent(r.id) + '" target="_blank" rel="noopener" data-json="Run record" title="The full run record: tool calls, writes, usage">Run record</a></span>' + answer + shotsHtml(r) + '</li>';
  }).join('') + '</ul>';
}
function runsCount(key) { var c = CARD_RUNS[key]; return c && c.at && !c.failed ? String(c.rows.length) : ''; }
function askBoxHtml(a, i) {
  var info = window.INV_INFO;
  if (!info || !info.mode || info.mode === 'off') return '';
  var s = ASK_TEXT[a.key] || {};
  return '<div class="reason card-ask"><input type="text" id="cask-' + i + '" class="op-in" maxlength="' + ASK_MAX + '" placeholder="Ask about this card" aria-label="' + esc('Ask the investigator about ' + svcName(a) + ' ' + a.label) + '" data-tip="' + esc(ASK_IN_TIP) + '" title="' + esc(ASK_IN_TIP) + '" value="' + esc(s.text || '') + '">' +
    '<button type="button" class="btn small op-btn ask-go" data-tip="' + esc(ASK_GO_TIP) + '" title="' + esc(ASK_GO_TIP) + '"' + (s.sending ? ' disabled' : '') + '>' + (s.sending ? 'Sending…' : 'Ask') + '</button>' +
    '<p class="cask-err" role="alert"' + (s.err ? '' : ' hidden') + '>' + esc(s.err || '') + '</p></div>';
}
function runsHtml(a, i) {
  return blockFold('runs', 'card-runs', '<h5>Runs on this card<span class="h5n">' + esc(runsCount(a.key)) + '</span></h5>', '<div class="runs-body">' + runsBody(a.key) + '</div>' + askBoxHtml(a, i));
}
function askBoxes(key) {
  return [].filter.call(document.querySelectorAll('#anoms article.inc'), function (c) { return c.dataset.key === key; }).map(function (c) { return c.querySelector('.card-ask'); }).filter(Boolean);
}
function askShow(key) {
  var s = ASK_TEXT[key] || {};
  askBoxes(key).forEach(function (box) {
    var go = box.querySelector('.ask-go'), err = box.querySelector('.cask-err');
    box.querySelector('input').value = s.text || '';
    go.disabled = !!s.sending;
    go.textContent = s.sending ? 'Sending…' : 'Ask';
    err.textContent = s.err || '';
    err.hidden = !s.err;
  });
}
function askSettle(key) {
  var p = CARD_ASK[key], r = askRun(key);
  if (!p || !r || r.outcome === 'running') return;
  clearTimeout(p.timer);
  delete CARD_ASK[key];
  loadInvestigations();
}
function askPoll(key) {
  var p = CARD_ASK[key];
  function tick() {
    if (CARD_ASK[key] !== p || p.ended) return;
    if (Date.now() >= p.until) { p.expired = true; paintRuns(key); return; }
    loadRuns(key, true);
    if (window.__skopaxActions) window.__skopaxActions();
    p.timer = setTimeout(tick, ASK_POLL_MS);
  }
  p.timer = setTimeout(tick, ASK_POLL_MS);
}
function chatAskError(e) {
  if (e && e.code === 401) return 'Log in to ask.';
  if (e && e.code === 403) return 'Asking needs the operator role.';
  return e && e.detail && [409, 413, 422, 429].indexOf(e.code) >= 0 ? e.detail : 'Not sent, try again.';
}
function askSend(card) {
  var key = card.dataset.key, box = card.querySelector('.card-ask');
  var go = box && box.querySelector('.ask-go');
  if (!go || go.disabled || go.getAttribute('aria-disabled') === 'true') return;
  var s = ASK_TEXT[key] || (ASK_TEXT[key] = {});
  s.text = box.querySelector('input').value;
  var q = s.text.trim();
  if (!q) { s.err = 'Type the question first.'; askShow(key); box.querySelector('input').focus(); return; }
  s.err = '';
  s.sending = true;
  askShow(key);
  window.__skopaxApi('POST', '/api/chats', {text: q, cards: [key]}).then(function (x) {
    delete ASK_TEXT[key];
    askShow(key);
    if (x && x.id) location.hash = '#t=chat/thread/' + encodeURIComponent(x.id);
  }, function (e) {
    s.sending = false;
    s.err = chatAskError(e);
    askShow(key);
  });
}
document.addEventListener('click', function (e) {
  var go = e.target.closest && e.target.closest('#anoms .card-ask .ask-go');
  if (go) askSend(go.closest('article.inc'));
});
document.addEventListener('keydown', function (e) {
  var i = e.key === 'Enter' && !e.isComposing && e.target.closest && e.target.closest('#anoms .card-ask input');
  if (!i) return;
  e.preventDefault();
  askSend(i.closest('article.inc'));
});
document.addEventListener('input', function (e) {
  var i = e.target.closest && e.target.closest('#anoms .card-ask input');
  if (!i) return;
  var key = i.closest('article.inc').dataset.key, s = ASK_TEXT[key] || (ASK_TEXT[key] = {});
  s.text = i.value;
  if (s.err) { s.err = ''; askShow(key); }
});
function paintRuns(key) {
  var root = document && document.getElementById('anoms');
  if (!root) return;
  root.querySelectorAll('article.inc').forEach(function (card) {
    if (card.dataset.key !== key) return;
    var box = card.querySelector('.card-runs');
    if (!box) return;
    box.querySelector('.h5n').textContent = runsCount(key);
    box.querySelector('.runs-body').innerHTML = runsBody(key);
  });
  if (CARD_TAB[key] === 'history') paintHist(key);
}
function loadRuns(key, force) {
  var c = CARD_RUNS[key];
  if (c && (c.loading || (!force && c.at && !c.failed && Date.now() - c.at < RUNS_TTL))) return;
  CARD_RUNS[key] = Object.assign({rows: []}, c || {}, {loading: true});
  function done(rows, failed) { CARD_RUNS[key] = {rows: rows, at: Date.now(), failed: failed}; askSettle(key); paintRuns(key); }
  fetch('/api/investigations?key=' + encodeURIComponent(key) + '&limit=' + RUNS_LIMIT, {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); }).then(function (rows) {
    done((Array.isArray(rows) ? rows : []).filter(function (r) { return (r.keys || []).indexOf(key) >= 0; }), false);
  }, function () { done([], true); });
}
function body(a, i) {
  var what = (bizSaid(a) && a.what ? '<p class="what">' + linkify(a.what) + '</p>' : '') + (a.knownCause ? '<p class="known"><span>Known cause</span> \u00b7 <span data-no-tx>' + esc(a.knownCause) + '</span></p>' : '') + cardShots(a);
  var code = codeOf(a).filter(function (c) { return !isFix(c); });
  var codeHtml = fixesOf(a).map(fixHtml).join('') + (code.length ? '<section><h5>Code</h5><ul class="code-refs">' + code.map(function (c) {
    return '<li><a class="code-file" href="' + esc(c.url) + '" target="_blank" rel="noopener" title="' + esc(c.label + '\n' + c.repo + ' @ ' + (c.sha || 'master')) + '">' + esc(c.label) + ' \u2197</a><span class="code-why"><span class="cn">' + esc(c.note) + '</span> <span class="repo">' + esc(c.repo) + '</span></span></li>';
  }).join('') + '</ul></section>' : '');
  var ppl = people(a);
  var pplHtml = ppl.length ? '<details class="resp"><summary class="chev"><h5>' + (a.owner ? 'Responsible<span class="h5n">' + esc(ownerName(a.owner)) + ' is the assignee' + (ppl.length > 1 ? ' · ' + (ppl.length - 1) + ' more from git, a lead not a verdict' : '') : 'Potential responsible<span class="h5n">' + ppl.length + (ppl.length === 1 ? ' person' : ' people') + ' · from git, a lead not a verdict') + '</span></h5></summary><ul class="people">' + ppl.map(function (p) {
    var r = p.refs[0], more = p.refs.slice(1);
    var t = String(r.url).startsWith('https://') ? '<a href="' + esc(r.url) + '" target="_blank" rel="noopener">' + esc(r.title) + ' ↗</a>' : esc(r.title);
    return '<li><b>' + esc(p.name) + '</b> <span>' + esc(r.what) + ' · ' + t + ' <span class="d">' + esc(r.date) + '</span>' +
      (more.length ? ' <span class="d" title="' + esc(more.map(function (m) { return m.what + ' · ' + m.title + ' · ' + m.date; }).join('\n')) + '">+' + more.length + ' more</span>' : '') + '</span></li>';
  }).join('') + '</ul></details>' : '';
  var note = a.note ? blockFold('dive', 'dive', '<h5>Investigation · ' + esc(dayhm(a.note.at)) + '</h5>', earlierLine(earlierNote(a)) + '<p data-no-tx>' + esc(a.note.text) + '</p>') : '';
  var analysis = clearNoteHtml(a) + followHtml(a) + draftHtml(a, i) + codeHtml + pplHtml + note + invHtml(a);
  if (!analysis && !a.recommend && a.live !== false) analysis = '<section><h5>Analysis</h5><p class="muted">Not assessed yet. Investigate queues one.</p></section>';
  analysis += runsHtml(a, i);
  var list = mergedOf(a);
  var kids = list.map(function (c) {
    var ck = (mapGet(SEV, c.sev) || SEV.info)[1];
    var said = c.business && c.business.text ? '<span class="kid-todo"><b>' + bizLead(c.business) + ':</b> ' + esc(c.business.text) + '</span>' : '';
    return '<li class="' + ck + '"><div class="k1">' + sev(c.sev) + '<b>' + esc(svcName(c)) + '</b><span>' + esc(c.label || '') + (c.sub ? ' \u00b7 ' + esc(c.sub) : '') + '</span>' + numLink(c) + pageLink(c) + (c.status === 'cleared' ? '<span class="tag plain">' + (eventCause(c) ? 'stopped after the event' : 'stopped firing') + '</span>' : '') + '</div>' +
      (c.what ? '<span class="kid-what">' + linkify(c.what) + '</span>' : '') + said +
      (c.now != null ? '<span class="kv">now <b>' + num(c.now, c.unit) + '</b> · 1 d ' + num(c.d1, c.unit) + ' · 7 d ' + num(c.d7, c.unit) + '</span>' : '') + linksHtml(c.links, 2) + '<span class="keyline">' + esc(c.key) + '</span></li>';
  }).join('');
  var lk = linksHtml(a.links);
  var ev = (lk ? '<section><h5>Open in</h5>' + lk + '</section>' : '') +
    (kids ? '<section><h5>Merged here · same cause (' + list.length + ')</h5><ul class="kids">' + kids + '</ul></section>' : '') +
    '<section><h5>Key</h5><span class="keyline">' + esc(a.key) + '</span></section>';
  return '<div class="inc-body"><div class="analysis">' + what + analysis + '</div><aside class="evidence">' + ev + '</aside></div>';
}
var TECH_OPEN_KEY = 'skopax.techOpen', FOLD_KEY = 'skopax.fold.';
function foldAttr(name) { return load(FOLD_KEY + name) === '1' ? ' open' : ''; }
function blockFold(name, cls, head, inner) {
  return '<details class="blk ' + cls + '" data-fold="' + name + '"' + foldAttr(name) + '><summary class="chev">' + head + '</summary>' + inner + '</details>';
}
document.addEventListener('toggle', function (e) {
  var d = e.target;
  if (d && d.dataset && d.dataset.fold) save(FOLD_KEY + d.dataset.fold, d.open ? '1' : '0');
}, true);
function lastGist(t, card) {
  t = String(t || '').replace(/[\u2600-\u27bf\ufe0f]|[\ud800-\udbff][\udc00-\udfff]/g, '').replace(/[*`~]/g, '').replace(/(^|\s)_+|_+(?=\s|$)/g, '$1').replace(/https?:\/\/\S+/g, '');
  var svc = card ? svcName(card) : '';
  if (svc && svc !== '?') t = t.replace(new RegExp('(^|[^\\w-])' + svc.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '(?![\\w-])', 'g'), '$1');
  var first = t.split(/[:;,](?:\s|$)|\n|\u00b7|\.(?:\s|$)/).map(function (x) { return x.replace(/\s+/g, ' ').replace(/^[\s\/,-]+|[\s\/,-]+$/g, ''); }).filter(Boolean)[0] || '';
  var words = first ? first.split(' ') : [];
  return words.slice(0, 6).join(' ') + (words.length > 6 ? '\u2026' : '');
}
function techFold(line, inner) {
  return '<details class="tech-fold"' + (load(TECH_OPEN_KEY) === '1' ? ' open' : '') + '><summary class="chev"><h5>Technical details</h5></summary>' + line + inner + '</details>';
}
function bizTodo(a) { return !a.recommend && a.business && a.business.text && a.business.kind !== 'info'; }
function bizSaid(a) { return !!(a.business && a.business.text && a.business.kind === 'info'); }
function threadHtml(a) {
  var t = a.threadSummary || {}, b = (t.bullets || []).filter(function (x) { return typeof x === 'string' && x.trim(); }).slice(0, 6);
  if (!b.length) return '';
  var meta = tx('updated {0} · {1} messages').replace('{0}', function () { return dayhm(t.at); }).replace('{1}', function () { return t.count || b.length; });
  var link = /^https:\/\//.test(String(t.permalink || '')) ? '<a class="thread-link" href="' + esc(t.permalink) + '" target="_blank" rel="noopener">Slack thread ↗</a>' : '';
  var li = function (x) { return '<li>' + esc(x) + '</li>'; };
  var rest = b.slice(2);
  var more = rest.length ? '<details class="thread-more" data-fold="thread"' + foldAttr('thread') + '><summary class="chev">' + esc(tx('Show {0} more').replace('{0}', rest.length)) + '</summary><ul class="thread-sum" data-no-tx>' + rest.map(li).join('') + '</ul></details>' : '';
  return '<section class="card-thread"><h5>From the Slack thread<span class="h5n" data-no-tx>' + esc(meta) + '</span>' + link + '</h5><ul class="thread-sum" data-no-tx>' + b.slice(0, 2).map(li).join('') + '</ul>' + more + '</section>';
}
function whatHtml(a) {
  if (bizSaid(a)) return '<section class="card-what"><h5>What happened</h5><p class="biz-said">' + esc(a.business.text) + '</p></section>';
  return a.what ? '<section class="card-what"><h5>What happened</h5><p class="what" data-no-tx>' + linkify(a.what) + '</p></section>' : '';
}
function olderThanFiring(then, a) {
  if (typeof then !== 'string' || !a || typeof a.firstSeen !== 'string') return null;
  var at = Date.parse(then), first = Date.parse(a.firstSeen);
  return isNaN(at) || isNaN(first) || at >= first ? null : then;
}
function earlierAssessment(a) {
  return a && ((a.suspects || []).length || a.recommend) ? olderThanFiring(a.assessedAt, a) : null;
}
function earlierNote(a) {
  return a && a.noteBy === 'pod' && a.note && typeof a.note === 'object' && String(a.note.text || '').trim() ? olderThanFiring(a.note.at, a) : null;
}
function earlierText(then) { return 'From an earlier firing, investigated ' + dayhm(then); }
function earlierLine(then) { return then ? '<div class="muted earlier">' + esc(earlierText(then)) + '</div>' : ''; }
function todoHtml(a, isOpen) {
  var t = a.recommend ? a.recommend : bizTodo(a) ? a.business.text : isOpen && a.gone ? goneText(a) : '';
  return t ? '<section class="card-todo"><h5>What to do</h5>' + (a.recommend ? earlierLine(earlierAssessment(a)) : '') + '<p' + (bizTodo(a) ? ' class="biz-said"' : '') + '>' + esc(t) + '</p></section>' : '';
}
function susHtml(a) {
  return (a.suspects || []).length ? '<section class="sus"><h5>Suspects</h5>' + earlierLine(earlierAssessment(a)) + '<ol>' + a.suspects.map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('') + '</ol></section>' : '';
}
function mergedOf(a) { return (KIDS[a.key] || []).length ? KIDS[a.key] : (Array.isArray(a.merged) ? a.merged.filter(function (c) { return c && c.key; }) : []); }
var ST_INV = {investigating: 'investigating', dived: 'investigated'};
function stWhen(word, iso) { var d = iso ? daytime(iso) : ''; return '<span>' + esc(word) + '</span>' + (d ? ' <span>' + esc(d) + '</span>' : ''); }
function stWaiting(a) { return (a.status === 'cleared' && cardSev(a.sev)) || (a.status === 'open' && a.triage === 'dived'); }
function cardState(a, panel) {
  var r = resolutionOf(a), ev = !!eventCause(a), parts;
  if (a.live === false) parts = [r ? resolutionHtml(r) : '<span>Closed</span>', a.lastSeen || a.clearedAt ? stWhen('last seen', a.lastSeen || a.clearedAt) : ''];
  else if (a.triage === 'handled') {
    var how = a.triagedBy === 'auto' ? null : r;
    parts = [how ? resolutionHtml(how) : '<span>Resolved</span>', a.status === 'cleared' ? stWhen(ev ? 'stopped after the event' : 'fixed', a.clearedAt) : stWhen('first seen', a.firstSeen)];
  } else {
    var since = a.status === 'cleared' ? stWhen(ev ? 'stopped after the event' : 'stopped', a.clearedAt) : stWhen('first seen', a.firstSeen);
    if (a.triage === 'progress') parts = ['<span>In progress</span>', a.ticket ? '<span data-no-tx>' + jiraLinks(a.ticket) + '</span>' : '', since];
    else if (a.muted) parts = ['<span>Muted</span>', since];
    else if (a.status === 'cleared' && !stWaiting(a)) parts = [stWhen(ev ? 'Stopped after the event' : 'Fixed', a.clearedAt)];
    else parts = ['<span>Open</span>', since, ST_INV[a.triage] ? '<span>' + ST_INV[a.triage] + '</span>' : '', stWaiting(a) ? '<span>waiting to be addressed</span>' : ''];
  }
  parts = parts.filter(Boolean);
  var full = parts.map(function (p) {
    var box = el('span', null, p), bits = [].map.call(box.children.length ? box.children : [box], function (c) { return c.hasAttribute('data-no-tx') ? c.textContent : tx(c.textContent); });
    return bits.join(' ');
  }).join(' \u00b7 ');
  var head = a.live !== false && a.status === 'cleared' && stWaiting(a) && a.triage !== 'progress' && !a.muted ? '<span>' + esc(clearedWord(a, true)) + '</span>' : parts[0];
  var who = a.owner && a.live !== false ? '<span data-no-tx>' + esc(stoppedWho(a)) + '</span>' : '';
  if (panel) {
    var badge = el('span', null, stateBadge(a)).textContent.trim(), first = el('span', null, head || '').textContent.trim();
    var rest = parts.slice(1);
    var bits = (first && first !== badge ? [head] : []).concat(rest).concat(who ? [who] : []);
    return bits.length ? '<p class="card-state" title="' + esc(full) + '">' + bits.join(' \u00b7 ') + '</p>' : '';
  }
  return '<p class="card-state" title="' + esc(full) + '">' + [head, who].filter(Boolean).join(' \u00b7 ') + '</p>';
}
var FOLLOW_KIND = {no_action: 'No action needed'};
var FOLLOW_RESULTS = {not_done: 'Not done yet', fixed: 'Looks fixed', no_action: 'Looks over', keep: 'Keep open', ticket: 'Ticket still open'};
function followOf(a) { return a.followUp && typeof a.followUp === 'object' ? a.followUp : null; }
function closingHtml(a) {
  var f = followOf(a);
  if (!f || !f.closeAt || a.live === false || a.triage === 'handled') return '';
  return '<p class="follow-close"><b>' + esc('Closes as ' + (FOLLOW_KIND[f.closeKind] || 'Fixed') + ' at ' + daytime(f.closeAt)) + '</b>' + (f.lastEvidence ? ' \u00b7 <span data-no-tx>' + esc(f.lastEvidence) + '</span>' : '') + '</p>';
}
function followHtml(a) {
  var f = followOf(a), parts = [];
  if (!f) return '';
  if (f.doneWhen) parts.push('<span>Done when</span> <span data-no-tx>' + esc(f.doneWhen) + '</span>');
  if (f.checkedAt) parts.push('<span>' + esc('Last check ' + daytime(f.checkedAt)) + '</span>' + (f.lastResult ? ': <span>' + esc(FOLLOW_RESULTS[f.lastResult] || f.lastResult) + '</span>' : '') + (f.lastEvidence ? ' \u00b7 <span data-no-tx>' + esc(f.lastEvidence) + '</span>' : ''));
  if (f.closeAt && a.triage !== 'handled') parts.push('<b>' + esc('Closes as ' + (FOLLOW_KIND[f.closeKind] || 'Fixed') + ' at ' + daytime(f.closeAt)) + '</b>');
  if (f.owner) parts.push('<span>Pending with</span> <span data-no-tx>' + esc(f.owner) + '</span>');
  if (f.keptBy) parts.push('<span>Kept open by</span> <span data-no-tx>' + esc(String(f.keptBy).split('@')[0]) + '</span>');
  if (f.gaveUp) parts.push('<span>Gave up</span>');
  return parts.length ? blockFold('follow', 'follow-up', '<h5>Follow-up check</h5>', '<p class="follow">' + parts.join(' \u00b7 ') + '</p>') : '';
}
function clearNoteHtml(a) {
  var c = a.clearNote;
  if (!c || typeof c !== 'object' || !c.text) return '';
  return blockFold('clear', 'clear-note', '<h5>Stopped firing<span class="h5n">' + esc(draftBy(c.by) + (c.at ? ' \u00b7 ' + dayhm(c.at) : '')) + '</span></h5>', '<p>' + esc(c.text) + '</p>');
}
function podBy() { return ' \u00b7 ' + tx('by {0}').replace('{0}', function () { return '<span data-no-tx>' + esc(tx(investigatorName())) + '</span>'; }); }
function cardTags(a, panel) {
  var t = [];
  if (a.triage === 'handled' && a.triagedBy !== 'auto') {
    var how = resolutionOf(a);
    t.push({row: 2, html: '<span class="tag tri-wrap ' + TRI.handled[1] + ' res-tag">' + (how ? resolutionHtml(how) : '<span>' + esc('Resolved') + (a.triagedBy === 'pod' ? podBy() : '') + '</span>') +
      (a.ticket && !(how && how.ref === a.ticket) ? ' · ' + jiraLinks(a.ticket) : '') + '</span>'});
  } else if (a.triage && TRI[a.triage]) t.push({row: 2, html: '<span class="tag tri-wrap ' + TRI[a.triage][1] + (a.triage === 'investigating' ? ' tri-inv">' + runIndHtml(runFor(a.key)) : '">') + esc(TRI[a.triage][0]) + (a.triagedBy === 'pod' ? podBy() : a.triagedBy === 'auto' ? ' · auto-resolved' : '') + (a.ticket ? ' · ' + jiraLinks(a.ticket) : '') + '</span>'});
  var d = draftTag(a);
  if (d) t.push({row: warnPosted(a) ? 1 : 0, html: d});
  if (a.src === 'qan' && a.kind) t.push({row: 0, html: a.kind === 'dwh' ? '<span class="tag plain" title="Not application traffic: a data-platform or reporting query. Info only, never pushed.">DWH / data</span>' : '<span class="tag plain" title="Application query traffic">App query</span>'});
  if (warnGone(a)) t.push({row: 1, html: '<span class="tag k-warn page-gone" title="' + esc(goneText(a)) + '">Page gone · ' + esc(a.gone.status) + '</span>'});
  var was = backTag(a);
  if (was) t.push({row: 1, html: was});
  var routed = (a.teamsPosts || []).filter(function (p) { return p && !p.into; });
  if (routed.length) t.push({row: 0, html: teamsTag(routed)});
  if (a.muted) t.push({row: 3, html: '<span class="tag k-muted">Muted</span>'});
  if (a.live === false) t.push({row: 4, html: '<span class="tag k-cleared past-tag">' + (resolutionOf(a) ? resKindHtml(resolutionOf(a)) : '<span>Closed</span>') + '</span>'});
  else if (a.status === 'cleared' && !panel) t.push({row: 4, html: '<span class="tag k-cleared">' + esc(clearedWord(a) + ' ' + daytime(a.clearedAt)) + '</span>'});
  if (mergedOf(a).length) t.push({row: 0, html: '<span class="tag plain">+' + mergedOf(a).length + ' merged</span>'});
  if (a.sevSet && a.sevSet.sev) t.push({row: 0, html: '<span class="tag plain sev-hand" title="' + esc('Severity set by hand by ' + draftBy(a.sevSet.by) + ' ' + dayhm(a.sevSet.at) + '; the signal says ' + (mapGet(SEV, a.sevAuto || a.sevSet.auto) || SEV.info)[0] + '. Change severity › Back to the signal undoes it') + '">Severity by hand</span>'});
  var lead = t.filter(function (x) { return x.row === 2; })[0];
  var rest = t.filter(function (x) { return x !== lead; }).map(function (x, n) { return [x.row === 1 ? 0 : 1, n, x.html]; }).sort(function (x, y) { return x[0] - y[0] || x[1] - y[1]; }).map(function (x) { return x[2]; });
  return {rest: rest.join(''), lead: lead ? lead.html : '', restList: rest};
}
function recurringTag(a) {
  if (!recurs(a)) return '';
  var tip = 'Fired ' + a.recurringCount + ' times in the last ' + (a.recurringDays || 7) + ' days (this one included) and no Jira ticket owns it; the investigator is asked to recommend one. Create task opens it.';
  return '<span class="tag k-warn recurring" title="' + esc(tip) + '">Recurring ×' + esc(a.recurringCount) + '</span>';
}
function clearedWord(a, short) {
  var base = eventCause(a) ? 'Stopped after the event' : 'Stopped firing';
  if (short || !stoppedLong(a)) return base;
  if (a.triage === 'progress') return base + ' \u00b7 ' + (a.owner ? stoppedWho(a) : 'someone') + ' is on it';
  return a.owner ? base + ' \u00b7 awaiting action \u00b7 assigned to ' + stoppedWho(a) : base + ' \u00b7 unassigned';
}
function backInfo(a) {
  var p = a.previousResolution;
  if (!p || typeof p !== 'object' || a.triage === 'handled') return null;
  if (p.kind === 'fixed' && a.cameBack) return {cls: 'k-high came-back', text: 'Came back after fix', ref: p.ref, tip: 'Fixed on ' + daytime(p.at) + ', then it fired again'};
  if (p.kind === 'handled') return {cls: 'plain was-noaction', text: 'Came back after No action needed', tip: 'Resolved as no action needed on ' + daytime(p.at) + ', then it fired again at ' + daytime(a.firstSeen)};
  return null;
}
function backTag(a) {
  var b = backInfo(a);
  return b ? '<span class="tag ' + b.cls + '" title="' + esc(b.tip) + '">' + b.text + (b.ref ? ' <span data-no-tx>' + esc(b.ref) + '</span>' : '') + '</span>' : '';
}
function warnPosted(a) { return !!notPosted(a) && draftLive(a); }
function warnGone(a) { return !!a.gone && a.status === 'open'; }
function cardWarns(a) {
  var w = [], b;
  if (warnPosted(a)) w.push({text: notPosted(a), tip: draftTip(draftOf(a), a)});
  if (warnGone(a)) w.push({text: 'Page gone \u00b7 ' + a.gone.status, base: 'Page gone', tail: ' \u00b7 ' + a.gone.status, tip: goneText(a)});
  if ((b = backInfo(a))) w.push({text: b.text + (b.ref ? ' ' + b.ref : ''), base: b.text, tail: b.ref ? ' ' + b.ref : '', tip: b.tip});
  return w;
}
function warnLabel(a) {
  var w = cardWarns(a);
  if (!w.length) return null;
  var texts = w.map(function (x) { return x.base ? tx(x.base) + x.tail : tx(x.text); });
  var label = w.length === 1 ? tx('Warning: {0}').replace('{0}', function () { return texts[0]; }) : tx('{0} warnings: {1}').replace('{0}', function () { return w.length; }).replace('{1}', function () { return texts.join(', '); });
  return {label: label, title: texts.join('\n') + '\n\n' + w.map(function (x) { return tx(x.tip); }).join('\n\n')};
}
function warnSr(a) {
  var m = warnLabel(a);
  return m ? '<span class="tile-warn-sr">' + esc(m.label) + '</span>, ' : '';
}
function warnMark(a) {
  var m = warnLabel(a);
  return m ? '<span class="warn-mark" role="img" aria-label="' + esc(m.label) + '" title="' + esc(m.title) + '">!</span>' : '';
}
function stoppedLong(a) { return a.status === 'cleared' && !a.muted && a.triage !== 'handled' && cardSev(a.sev); }
function stoppedWho(a) { return a.ownerName || (a.assigned && a.assigned.name) || ownerName(a.owner); }
function causeHtml(a) {
  var c = causeOf(a);
  return c ? '<p class="rec-line cause-line">Cause: ' + (c.kind === 'event' ? 'an event' : 'recurring') + ' \u00b7 <span data-no-tx>' + esc(c.what) + '</span></p>' : '';
}
function alreadyActiveText(a) {
  var m = a.alreadyActive;
  if (!m || typeof m !== 'object' || !m.source || !daytime(m.since)) return '';
  return 'Already active when ' + m.source + ' was connected (since ' + sinceWhen(m.since) + ')';
}
function sinceWhen(iso) {
  var d = new Date(iso);
  return dayMonth(d) + (d.getFullYear() !== new Date().getFullYear() ? ' ' + d.getFullYear() : '') + ' ' + hm(iso);
}
function alreadyActiveHtml(a) {
  var text = alreadyActiveText(a);
  return text ? '<p class="rec-line already-active">' + esc(text) + '</p>' : '';
}
function burstHtml(a) {
  var b = a.burst, at = b && typeof b === 'object' ? hm(b.start) : '';
  if (!at || !Array.isArray(b.services) || !b.services.length) return '';
  var text = b.services.length + ' services failing together since ' + at + (typeof b.cluster === 'string' && b.cluster ? ' (cluster ' + b.cluster + ')' : '');
  return '<p class="rec-line burst-line">' + esc(text) + '</p>';
}
function stateBadge(a) {
  if (a.live === false || a.muted || (a.status === 'cleared' && !a.triage)) return statusTag(a);
  if (a.triage === 'handled') return '<span class="spill k-cleared">Resolved</span>';
  return a.triage && TRI[a.triage] ? '<span class="spill">' + esc(TRI[a.triage][0]) + '</span>' : statusTag(a);
}
function statusTag(a) {
  if (a.live === false) return '<span class="spill k-cleared">Closed</span>';
  if (a.muted) return '<span class="spill k-muted">Muted</span>';
  if (a.status === 'cleared') return '<span class="spill k-cleared">' + clearedWord(a, true) + '</span>';
  return '<span class="spill">Open</span>';
}
function ageShort(iso) {
  var m = Math.round((Date.now() - Date.parse(iso)) / 60000);
  if (!(m >= 0)) return '';
  return m < 60 ? m + ' min' : m < 2880 ? Math.floor(m / 60) + ' h' : Math.floor(m / 1440) + ' d';
}
function cardWhen(a) { return a.status === 'cleared' ? 'first seen ' + daytime(a.firstSeen) : 'since ' + daytime(a.firstSeen) + (ago(a.firstSeen) ? ', ' + ago(a.firstSeen) : ''); }
function ageTick() {
  var root = document.getElementById('anoms');
  if (!root) return;
  var seen = function (n, text) { if (n.textContent !== text) n.textContent = text; };
  root.querySelectorAll('.tile').forEach(function (t) {
    var a = CARDS.filter(function (c) { return c.key === t.dataset.key; })[0], n = t.querySelector('.tile-age'), sr = t.querySelector('.tile-age-sr');
    if (a && n) seen(n, ageShort(a.firstSeen));
    if (a && sr) seen(sr, ageShort(a.firstSeen));
  });
  root.querySelectorAll('article.inc').forEach(function (c) {
    var a = CARDS.filter(function (x) { return x.key === c.dataset.key; })[0], w = c.querySelector('.inc-more .line .when'), n = c.querySelector('.c-age');
    if (a && w) seen(w, cardWhen(a));
    if (a && n) { seen(n, ageShort(a.firstSeen)); if (n.title !== cardWhen(a)) n.title = cardWhen(a); }
  });
}
setInterval(ageTick, 60000);
var LIST_COLS = ['#', 'Sev', 'Card', 'Status', 'Assignee', 'Age'];
function listHead() {
  return el('div', 'lhead', '<span class="lh-gap" aria-hidden="true"></span>' + LIST_COLS.map(function (c, n) { return '<span class="c c-' + ['num', 'sev', 'name', 'status', 'asg', 'age'][n] + '">' + esc(c) + '</span>'; }).join(''));
}
function cardOpen(card, on) {
  var b = card.querySelector('.inc-title .fold'), p = card.querySelector('.inc-more');
  if (!b || !p) return;
  card.classList.toggle('open', on);
  b.setAttribute('aria-expanded', on ? 'true' : 'false');
  p.hidden = !on;
  if (on) OPENK[card.dataset.key] = 1; else delete OPENK[card.dataset.key];
  if (on) loadRuns(card.dataset.key);
  if (on && CARD_TAB[card.dataset.key] === 'history') { setTimeout(function () { histOverflow(card.querySelector('.cd-hist')); }, 0); loadHist(card.dataset.key); }
}

function anomCard(a, i, panel) {
  var isDone = done(a), isOpen = a.status === 'open' && !a.muted && !isDone;
  var k = (mapGet(SEV, a.sev) || SEV.info)[1];
  var card = el('article', 'inc ' + k + (isOpen ? '' : ' calm'));
  card.dataset.key = a.key;
  var tags = cardTags(a, panel);
  var when = cardWhen(a);
  var ctx = [a.ns && a.ns !== '-' ? a.ns : '', a.sub || '', a.src || '', a.cluster ? 'instance ' + a.cluster : ''].filter(Boolean).join(' \u00b7 ');
  var spend = (window.INV_SPEND || {})[a.key];
  var usd = spend && spendOn() ? '<span class="usd" title="Investigator: ' + spend.n + (spend.n === 1 ? ' run, ' : ' runs, ') + usdText(spend.usd) + '">' + runSpendText(a.key) + '</span>' : '';
  var line = (a.src === 'airbyte' ? '<span>' + (a.sig === 'airbyte-long-run' ? 'running' : 'took') + ' <b>' + num(a.now, a.unit) + '</b></span><span>usual ' + num(a.d1, a.unit) + '</span>' :
    a.src === 'argo' ? '<span>for <b>' + num(a.now, a.unit) + '</b></span>' :
    '<span>now <b>' + num(a.now, a.unit) + '</b></span><span>1 d ' + num(a.d1, a.unit) + '</span><span>7 d ' + num(a.d7, a.unit) + '</span>') +
    '<span class="ch">' + esc(change(a)) + '</span><span class="when">' + esc(when) + '</span>' + (ctx ? '<span>' + esc(ctx) + '</span>' : '') + usd;
  var name = svcName(a) + ' / ' + (cardTitle(a, true) || a.label) + (cardTitle(a) ? ' \u00b7 ' + a.label : '');
  var lead = tags.lead;
  if (panel && lead && el('span', null, lead).textContent.trim() === el('span', null, stateBadge(a)).textContent.trim()) lead = '';
  var techTags = chipRow([lead, recurringTag(a)].concat(bizTagList(a)));
  card.innerHTML = '<div class="inc-head"><div class="inc-title">' +
    '<span class="c c-num">' + numLink(a) + '</span><span class="c c-sev">' + sev(a.sev) + '</span>' +
    '<span class="c c-name"><h4><button type="button" class="fold" aria-expanded="false" aria-controls="more-' + i + '" title="' + esc(name) + '"><span class="svc">' + esc(svcName(a)) + '</span><span class="sep">/</span><span class="sig">' + esc(cardTitle(a) || a.label) + '</span></button></h4>' + pageLink(a) + '</span>' +
    '<span class="c c-status">' + stateBadge(a) + (panel ? '' : warnMark(a)) + '</span><span class="c c-asg">' + asgTag(a) + '</span>' + (panel ? '' : '<span class="c c-age" title="' + esc(when) + '">' + esc(ageShort(a.firstSeen)) + '</span>') + '</div>' +
    runBanner(a.key) + '<div class="acts" data-i="' + i + '" data-key="' + esc(a.key) + '" hidden></div></div>' +
    '<div class="inc-more" id="more-' + i + '" hidden>' + tabsHtml(a, i) + '<div class="cd-details" role="tabpanel" id="cdp-d-' + i + '" aria-labelledby="cdt-d-' + i + '"' + (CARD_TAB[a.key] === 'history' ? ' hidden' : '') + '>' +
    cardState(a, panel) + closingHtml(a) + (tags.rest ? '<div class="inc-tags">' + chipRow(tags.restList) + '</div>' : '') + threadHtml(a) + whatHtml(a) + todoHtml(a, isOpen) + susHtml(a) + '<div class="last-act" hidden></div>' + bizHtml(a, i) +
    (a.muted ? '<section class="muted-why"><h5>Muted</h5><p class="reason-line">' + esc(a.muted) + '</p></section>' : '') +
    techFold('<div class="line">' + line + '</div>' + causeHtml(a) + alreadyActiveHtml(a) + burstHtml(a) + seenHtml(a) + (techTags ? '<div class="tech-tags">' + techTags + '</div>' : '') + '<div class="notif" data-i="' + i + '" data-key="' + esc(a.key) + '" hidden></div>', body(a, i)) + '</div>' + histPane(a, i) + '</div>';
  card.querySelector('.inc-title').addEventListener('click', function (e) {
    if (e.target.closest('a, input, select, textarea, label, button:not(.fold)')) return;
    var s = window.getSelection && window.getSelection();
    if (s && !s.isCollapsed && card.contains(s.anchorNode)) return;
    var on = !card.classList.contains('open');
    cardOpen(card, on);
    if (card.closest('.card-drawer')) return;
    if (on) cardUrl(a, true); else cardUrlOff(a.key);
  });
  card.querySelectorAll('.inc-tags .tag:not([title]):not(.tag-more), .tech-tags .tag:not([title]):not(.tag-more)').forEach(function (x) { x.title = x.textContent; });
  var tf = card.querySelector('.tech-fold');
  tf.addEventListener('toggle', function () { save(TECH_OPEN_KEY, tf.open ? '1' : '0'); });
  if (OPENK[a.key]) cardOpen(card, true);
  return card;
}
var CARD_TAB = {}, CARD_HIST = {}, HIST_TTL = 30000;
function tabsHtml(a, i) {
  var h = CARD_TAB[a.key] === 'history';
  var tab = function (id, label, on) { return '<button type="button" class="cd-tab" role="tab" id="cdt-' + id + '-' + i + '" aria-controls="cdp-' + id + '-' + i + '" aria-selected="' + on + '" tabindex="' + (on ? 0 : -1) + '" data-tab="' + (id === 'h' ? 'history' : 'details') + '">' + label + '</button>'; };
  return '<div class="cd-tabs" role="tablist" aria-label="' + esc('Card ' + (a.num ? '#' + a.num : svcName(a))) + '">' + tab('d', 'Details', !h) + tab('h', 'History', h) + '</div>';
}
function histPane(a, i) {
  var h = CARD_TAB[a.key] === 'history';
  return '<div class="cd-hist" role="tabpanel" id="cdp-h-' + i + '" aria-labelledby="cdt-h-' + i + '" tabindex="0"' + (h ? '' : ' hidden') + '>' + (h ? histBody(a) : '') + '</div>';
}
function histBody(a) {
  var c = CARD_HIST[a.key], runs = (CARD_RUNS[a.key] || {}).rows || [];
  if (!c || (c.loading && !c.data)) return cardHistoryHtml([], dayhm, 'loading');
  return cardHistoryHtml(cardHistoryRows(a, c.data || {}, runs, TAG_NAMES), daytime, c.failed ? 'failed' : '');
}
function paintHist(key) {
  var a = drawerCard(key);
  if (!a) return;
  document.querySelectorAll('#anoms article.inc').forEach(function (card) {
    if (card.dataset.key !== key) return;
    var p = card.querySelector('.cd-hist');
    if (p && !p.hidden) { p.innerHTML = histBody(a); histOverflow(p); }
  });
}
function histOverflow(box) {
  var list = box && box.querySelector('.h-rows'), tog = box && box.querySelector('.h-tog');
  if (!list || !tog) return;
  tog.hidden = list.classList.contains('h-clamp') && ![].some.call(list.querySelectorAll('.h-body'), function (b) { return b.scrollHeight > b.clientHeight + 1; });
}
function loadHist(key) {
  var c = CARD_HIST[key];
  if (c && (c.loading || (c.at && Date.now() - c.at < HIST_TTL))) return;
  CARD_HIST[key] = Object.assign({}, c || {}, {loading: true});
  function done(data, failed) { CARD_HIST[key] = {data: data, failed: failed, at: Date.now()}; paintHist(key); }
  fetch('/api/card-history?key=' + encodeURIComponent(key) + '&limit=100', {credentials: 'same-origin'}).then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
    .then(function (d) { done(d && typeof d === 'object' ? d : {}, false); }, function () { done({}, true); });
  loadRuns(key);
}
function cardTab(card, which, focus) {
  var key = card.dataset.key, h = which === 'history';
  if (h) CARD_TAB[key] = 'history'; else delete CARD_TAB[key];
  card.querySelectorAll('.cd-tabs .cd-tab').forEach(function (t) {
    var on = t.dataset.tab === which;
    t.setAttribute('aria-selected', String(on));
    t.tabIndex = on ? 0 : -1;
    if (on && focus) t.focus();
  });
  card.querySelector('.cd-details').hidden = h;
  var p = card.querySelector('.cd-hist');
  p.hidden = !h;
  if (h) { p.innerHTML = histBody(drawerCard(key) || {key: key}); histOverflow(p); loadHist(key); }
}
document.addEventListener('click', function (e) {
  var t = e.target.closest && e.target.closest('#anoms .cd-tab');
  if (t) cardTab(t.closest('article.inc'), t.dataset.tab, false);
});
document.addEventListener('keydown', function (e) {
  var t = e.target.closest && e.target.closest('#anoms .cd-tab');
  if (!t) return;
  var list = [].slice.call(t.parentNode.querySelectorAll('.cd-tab')), n = list.indexOf(t);
  var to = e.key === 'ArrowRight' ? (n + 1) % list.length : e.key === 'ArrowLeft' ? (n - 1 + list.length) % list.length : e.key === 'Home' ? 0 : e.key === 'End' ? list.length - 1 : -1;
  if (to < 0) return;
  e.preventDefault();
  cardTab(t.closest('article.inc'), list[to].dataset.tab, true);
});

function filterBase(f) {
  var out = [];
  function add(list) { list.forEach(function (a) { if (out.indexOf(a) < 0) out.push(a); }); }
  if (f === 'open') { add(open); add(stale); return out; }
  if (f === 'all') { [open, stale, inprog, taken, muted, cleared].forEach(add); return out; }
  if (f === 'investigating' || f === 'dived') return A.filter(function (a) { return a.triage === f; });
  if (f === 'svc') return svcF ? svcCards(svcF).list : [];
  return {stale: stale, progress: inprog, taken: taken, muted: muted, cleared: cleared, recurring: recurringL, archived: ARCHIVED, closed: []}[f] || A;
}
var VIEW_KEY = 'skopax-card-view';
var CARD_VIEW = load(VIEW_KEY) === 'list' ? 'list' : 'board';
var DRAWER = null;
var BOARD_SHOWN = 15, BOARD_STEP = 30, BOARD_FULL = {}, BOARD_FOCUS = null;
var DONE_TICK = '<svg class="bcol-tick" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><polyline points="20 6 9 17 4 12"/></svg>';
var BOARD_COLS = [['open', 'Open', 'firing, or stopped with nobody acting on it yet; critical first, firing before stopped'],
  ['progress', 'In progress', 'a ticket or hand-off is underway'], ['done', 'Done', 'action taken, or cleared with nothing to do'], ['muted', 'Muted', 'no pushes while the mute lasts']];
var COLUMN_STATES = ['open', 'progress', 'taken', 'muted', 'cleared', 'all'];
var OPEN_PINNED = false;
function openPinned() { return OPEN_PINNED && CARD_VIEW === 'board'; }
var BOARD_EMPTY = {open: 'Nothing open', progress: 'Nothing in progress yet', done: 'Nothing done yet', muted: 'Nothing muted'};
function boardAll() { return CARD_VIEW === 'board' && (filter === 'all' || (filter === 'open' && !OPEN_PINNED)); }
function viewFilter() { return boardAll() ? 'all' : filter; }
function boardColumn(a) {
  if (a.muted) return 'muted';
  if (a.triage === 'handled') return 'done';
  if (a.triage === 'progress') return 'progress';
  return a.status === 'open' || stale.indexOf(a) >= 0 ? 'open' : 'done';
}
function setCardView(v) {
  if (v === CARD_VIEW) return;
  CARD_VIEW = v;
  save(VIEW_KEY, v);
  DRAWER = null;
  markCardView();
  setFilter(filter);
}
function markCardView() {
  document.querySelectorAll('#card-view button[data-view]').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.view === CARD_VIEW)); });
  var root = document.getElementById('anoms');
  if (root) { root.classList.toggle('view-board', CARD_VIEW === 'board'); root.classList.toggle('view-list', CARD_VIEW !== 'board'); }
}
var TITLE_MAX = 90;
function cut(text, max) { text = String(text || '').replace(/\s+/g, ' ').trim(); return text.length > max ? text.slice(0, max - 1).replace(/\s+\S*$/, '') + '…' : text; }
function patternTitle(a, full) {
  var key = String(a.key || ''), tail = a.cluster ? '@' + a.cluster : '';
  var parts = (tail && key.slice(-tail.length) === tail ? key.slice(0, -tail.length) : key).split('|');
  if (parts[0] !== 'log' || parts.length < 4) return '';
  var t = parts.slice(3).join('|').replace(/\s*-\s*Request data:.*$/i, '').replace(/[:\s]*[{[].*$/, '').replace(/\bApi:\s*/g, '');
  var bare = t.replace(/\s*\([^()]*\)\s*$/, '');
  if (bare.replace(/[\s:.-]/g, '').length >= 3) t = bare;
  t = t.replace(/[\s:.-]+$/, '').replace(/\s+-\s+/g, ' · ');
  return full ? t : cut(t, TITLE_MAX);
}
function businessTitle(a, full) {
  var text = a.business && a.business.text;
  if (!text || a.business.kind !== 'info' || !tagIds(a).some(function (id) { return !mapGet(TECH_TAGS, id); })) return '';
  var first = String(text);
  if (a.svc && first.startsWith(a.svc)) first = first.slice(a.svc.length).replace(/^\s*(?::|-)\s*/i, '');
  return full ? first : cut(first, TITLE_MAX);
}
function svcLabel(a) { var s = svcName(a), l = svcReal(a.label); return l && l !== s ? s + ' \u00b7 ' + l : s; }
function cardTitle(a, full) { return businessTitle(a, full) || patternTitle(a, full) || ''; }
function tileBusy(key) { return cardHeld(key) || !!(window.__cardBusy && window.__cardBusy(key)); }
function tileDraggable(key) { return !(window.__boardLock ? window.__boardLock() : 'Log in to move cards') && !tileBusy(key); }
window.__tileBusy = tileBusy;
window.__tileDraggable = tileDraggable;
function tileRun(a) {
  if (a.triage !== 'investigating' || boardColumn(a) !== 'open') return '';
  return '<span class="tag ' + TRI.investigating[1] + ' tri-inv" title="' + esc('The investigator is on it') + '">' + runIndHtml(runFor(a.key)) + esc(TRI.investigating[0]) + '</span>';
}
function stoppedText(a) { return a.live !== false && a.status === 'cleared' ? clearedWord(a, true) + (a.clearedAt ? ' ' + daytime(a.clearedAt) : '') : ''; }
function stoppedShort(a) {
  var d = a.clearedAt ? new Date(a.clearedAt) : null;
  if (!d || isNaN(d)) return clearedWord(a, true);
  var when = d.toDateString() === new Date().toDateString() ? hm(a.clearedAt) : dayMonth(d), pack = txPack();
  return tx('Stopped {0}').replace('{0}', function () { return pack ? txNames(when, pack) : when; });
}
function stoppedMark(a) {
  var t = stoppedText(a);
  return t ? '<span class="tile-stopped" aria-hidden="true" title="' + esc(t) + '">' + esc(stoppedShort(a)) + '</span>' : '';
}
function stoppedSr(a) {
  var t = stoppedText(a);
  return t ? '<span class="tile-stopped-sr">' + esc(t) + '</span>, ' : '';
}
function tile(a) {
  var b = el('div', 'tile ' + (mapGet(SEV, a.sev) || SEV.info)[1]);
  b.dataset.key = a.key;
  var lock = window.__boardLock ? window.__boardLock() : 'Log in to move cards';
  b.draggable = tileDraggable(a.key);
  var where = a.cluster && !svcFromCluster(a) ? ' \u00b7 instance ' + a.cluster : '';
  var hint = svcName(a) + ' / ' + a.label + where + (a.num ? ' \u00b7 #' + a.num : '') + ' \u00b7 opens the card' + (lock ? '' : '; drag it to another column to change its status');
  var who = a.owner ? '<span class="tile-asg" role="img" aria-label="' + esc('Assignee: ' + ownerName(a.owner)) + '" title="' + esc('Assigned to ' + a.owner) + '">' + esc(ownerName(a.owner).split(/[._-]/).map(function (p) { return p.charAt(0); }).join('').slice(0, 2).toUpperCase()) + '</span>' : '';
  b.innerHTML = '<span class="tile-top">' + sev(a.sev) + (a.num ? '<span class="tile-num">#' + esc(a.num) + '</span>' : '') + warnMark(a) + stoppedMark(a) + '<span class="tile-age">' + esc(ageShort(a.firstSeen)) + '</span>' + who + '</span>' +
    '<button type="button" class="tile-open" aria-haspopup="dialog" title="' + esc(hint) + '"><span class="sr"><span>' + esc((mapGet(SEV, a.sev) || [a.sev])[0]) + '</span>, ' + (a.num ? '<span>#' + esc(a.num) + '</span>, ' : '') + '<span class="tile-age-sr">' + esc(ageShort(a.firstSeen)) + '</span>, ' + stoppedSr(a) + warnSr(a) + '</span>' + (cardTitle(a) ? '<span class="tile-svc tile-title">' + esc(cardTitle(a)) + '</span><span class="tile-sig">' + esc(svcLabel(a) + where) + '</span>'
      : '<span class="tile-svc">' + esc(svcName(a)) + '</span>' + (svcReal(a.label) && svcReal(a.label) !== svcName(a) ? '<span class="tile-sig">' + esc(a.label + where) + '</span>' : where ? '<span class="tile-sig">' + esc(where.slice(3)) + '</span>' : '')) + '</button>' +
    '<span class="tile-foot">' + tileRun(a) + bizTags(a) + (draftOf(a) && !draftSent(a) ? '<span class="tag k-act">Slack draft</span>' : '') + (recurs(a) ? '<span class="tag k-warn">Recurring</span>' : '') + '</span>';
  b.addEventListener('click', function () { openDrawer(a.key); cardUrl(a, true); });
  b.addEventListener('dragstart', function (e) {
    if (!b.draggable || tileBusy(a.key)) { e.preventDefault(); return; }
    DRAG = a;
    if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', a.key); }
    b.classList.add('dragging');
    document.querySelectorAll('#anoms .bcol').forEach(function (c) { c.classList.add(moveSteps(a, c.dataset.col) ? 'drop-ok' : 'drop-no'); });
  });
  b.addEventListener('dragend', dragDone);
  if (DRAWER === a.key) b.classList.add('on');
  if (cardHeld(a.key)) { b.classList.add('busy'); b.setAttribute('aria-busy', 'true'); }
  return b;
}
var TILES = {};
function cardSig(a) { return JSON.stringify(a) + '|' + RENDER_EPOCH + '|' + JSON.stringify(KIDS[a.key] || []); }
function tileFor(a, next) {
  var sig = cardSig(a) + '|' + (window.__boardLock ? window.__boardLock() : ''), held = TILES[a.key], node;
  if (held && held.sig === sig && !held.node.classList.contains('dragging')) node = held.node;
  else node = tile(a);
  next[a.key] = {sig: sig, node: node};
  node.classList.toggle('on', DRAWER === a.key);
  return node;
}
var DRAG = null;
function dragDone() {
  DRAG = null;
  document.querySelectorAll('#anoms .tile.dragging').forEach(function (t) { t.classList.remove('dragging'); });
  document.querySelectorAll('#anoms .bcol').forEach(function (c) { c.classList.remove('drop-ok', 'drop-no', 'drop-on'); });
}
function landsIn(a) {
  return a.status === 'open' || (a.status === 'cleared' && cardSev(a.sev)) ? 'open' : null;
}
function moveSteps(a, to) {
  var from = boardColumn(a), name = svcName(a) + ' ' + a.label, base = {target: a.key, key: a.key};
  if (!a || from === to) return null;
  var un = a.muted ? [Object.assign({type: 'unmute', label: 'Unmute ' + name}, base)] : [];
  if (to === 'open') return (a.muted || a.triage) && landsIn(a) === to ? [Object.assign({type: 'reopen', label: 'Reopen ' + name}, base)] : null;
  if (to === 'progress') return un.concat([Object.assign({type: 'take', label: 'Take ' + name}, base)]);
  if (to === 'done') return 'ask';
  if (to === 'muted') return !a.muted && (a.status === 'open' || stale.indexOf(a) >= 0) ? 'ask' : null;
  return null;
}
function movedTo(a, to) {
  if (to === 'progress') return Object.assign({}, a, {muted: false, triage: 'progress'});
  if (to === 'done') return Object.assign({}, a, {muted: false, triage: 'handled'});
  if (to === 'muted') return Object.assign({}, a, {muted: true});
  return Object.assign({}, a, {muted: false, triage: undefined});
}
function boardNote(text, bad) {
  var n = document.getElementById('board-note');
  if (!n) return;
  n.textContent = text;
  n.className = 'board-note' + (bad ? ' bad' : '');
}
async function dropOn(a, to) {
  var steps = moveSteps(a, to), name = (a.num ? '#' + a.num + ' ' : '') + svcName(a) + ' ' + a.label;
  if (!steps) return;
  if (steps === 'ask') {
    var got = to === 'done' ? await resolveDialog(a) : await muteDialog(a);
    if (!got || tileBusy(a.key)) return;
    steps = (to === 'done' && a.muted ? [{type: 'unmute', label: 'Unmute ' + svcName(a) + ' ' + a.label, target: a.key, key: a.key}] : []).concat([Object.assign({target: a.key, key: a.key}, got)]);
  }
  if (!window.__boardMove) return;
  var run = window.__boardMove(steps, movedTo(a, to));
  if (!run) return;
  boardNote('Moving ' + name + '…');
  try {
    var last = await run;
    if (last && last.status === 'failed') boardNote('Not moved: ' + (last.result || brandName() + ' refused it'), true);
    else { boardNote('Moved ' + name + ' to ' + BOARD_COLS.filter(function (c) { return c[0] === to; })[0][1] + '.'); offerUndo(a, to); }
  } catch (e) {
    boardNote('Not moved: ' + (e && e.code === 403 ? 'this account may not do that' : e && e.code === 401 ? 'log in first' : (e && e.detail) || 'try again'), true);
  }
}
function muteDialog(a) {
  return new Promise(function (resolve) {
    var name = svcName(a) + ' / ' + a.label;
    var wrap = el('div', 'modal-wrap mute-pick');
    wrap.innerHTML = '<div class="modal" role="dialog" aria-modal="true" aria-labelledby="mp-title"><h2 id="mp-title">Mute ' + esc(name) + '</h2>' +
      '<p>For how long? A mute stops pushes; the card stays on the page.</p><div class="mp-opts" role="radiogroup" aria-label="Mute for">' +
      '<label><input type="radio" name="mp" value="24" checked> 24 hours</label><label><input type="radio" name="mp" value="168"> 1 week</label>' +
      '<label><input type="radio" name="mp" value="known"> For good: known noise</label></div>' +
      '<input type="text" class="mp-why" maxlength="200" placeholder="Why this is expected (optional)" aria-label="Reason" hidden>' +
      '<div class="modal-acts"><button type="button" class="btn sec mp-no">Cancel</button><button type="button" class="btn mp-yes">Mute</button></div></div>';
    document.body.appendChild(wrap);
    var why = wrap.querySelector('.mp-why');
    function pick() { return (wrap.querySelector('input[name="mp"]:checked') || {}).value; }
    function close(v) { wrap.remove(); document.removeEventListener('keydown', onKey); resolve(v); }
    function onKey(e) { if (e.key === 'Escape') close(null); }
    wrap.querySelectorAll('input[name="mp"]').forEach(function (r) { r.addEventListener('change', function () { why.hidden = pick() !== 'known'; if (!why.hidden) why.focus(); }); });
    wrap.querySelector('.mp-no').addEventListener('click', function () { close(null); });
    wrap.addEventListener('click', function (e) { if (e.target === wrap) close(null); });
    wrap.querySelector('.mp-yes').addEventListener('click', function () {
      var v = pick();
      close(v === 'known' ? {type: 'known', reason: why.value.trim() || 'marked as known noise on the board', label: 'Known noise: ' + svcName(a) + ' ' + a.label}
        : {type: 'mute', hours: +v, label: 'Mute ' + svcName(a) + ' ' + a.label + (v === '24' ? ' for 24 h' : ' for 1 week')});
    });
    document.addEventListener('keydown', onKey);
    wrap.querySelector('input[name="mp"]:checked').focus();
  });
}
function resolveDialog(a) {
  return new Promise(function (resolve) {
    var name = svcName(a) + ' / ' + a.label, picked = 'fixed';
    var wrap = el('div', 'modal-wrap resolve-pick');
    wrap.innerHTML = '<div class="modal" role="dialog" aria-modal="true" aria-labelledby="rp-title"><h2 id="rp-title">Resolve ' + esc(name) + '</h2>' +
      '<p>How was it resolved?</p><div class="rp-opts"></div>' +
      '<input type="text" class="rp-why" maxlength="300" placeholder="' + RES_PLACEHOLDER_WHY + '" title="' + esc(RES_TITLE_WHY) + '" aria-label="Why it is resolved">' +
      '<input type="text" class="rp-dup" maxlength="200" placeholder="' + RES_PLACEHOLDER_DUP + '" title="' + esc(RES_TITLE_DUP) + '" aria-label="The card it duplicates" hidden>' +
      '<div class="modal-acts"><button type="button" class="btn sec rp-no">Cancel</button><button type="button" class="btn rp-yes">' + esc(RES_SUBMIT[picked]) + '</button></div></div>';
    document.body.appendChild(wrap);
    var why = wrap.querySelector('.rp-why'), dup = wrap.querySelector('.rp-dup');
    wrap.querySelector('.rp-opts').appendChild(resKindPicker(picked, function (k) {
      picked = k;
      wrap.querySelector('.rp-yes').textContent = tx(RES_SUBMIT[k]);
      why.hidden = k === 'duplicate';
      dup.hidden = k !== 'duplicate';
      dup.removeAttribute('aria-invalid');
      (k === 'duplicate' ? dup : why).focus();
    }));
    function close(v) { wrap.remove(); document.removeEventListener('keydown', onKey); resolve(v); }
    function onKey(e) { if (e.key === 'Escape') close(null); }
    wrap.querySelector('.rp-no').addEventListener('click', function () { close(null); });
    wrap.addEventListener('click', function (e) { if (e.target === wrap) close(null); });
    wrap.querySelector('.rp-yes').addEventListener('click', function () {
      var ref = dup.value.trim();
      if (picked === 'duplicate' && !ref) { dup.setAttribute('aria-invalid', 'true'); dup.focus(); return; }
      close(resolveBody(picked, why.value.trim(), ref, svcName(a) + ' ' + a.label));
    });
    document.addEventListener('keydown', onKey);
    wrap.querySelector('.res-kind[aria-pressed="true"]').focus();
  });
}
function wireDrop(col) {
  col.addEventListener('dragover', function (e) {
    if (!DRAG || !moveSteps(DRAG, col.dataset.col)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    col.classList.add('drop-on');
  });
  col.addEventListener('dragleave', function (e) { if (!col.contains(e.relatedTarget)) col.classList.remove('drop-on'); });
  col.addEventListener('drop', function (e) {
    e.preventDefault();
    var a = DRAG;
    dragDone();
    if (a && !tileBusy(a.key)) dropOn(a, col.dataset.col);
  });
}
var FB_SEARCH_AT = 8;
var FB_STATES = ['all', 'open', 'progress', 'taken', 'muted', 'cleared', 'investigating', 'dived', 'recurring', 'archived', 'closed'];
var FB_GROUPS = [{g: 'status', name: 'Status', one: true}, {g: 'sev', name: 'Severity', one: true}, {g: 'state', name: 'State', one: true}, {g: 'tags', name: 'Tags', search: 'Search tags'}, {g: 'who', name: 'Assignee', search: 'Search people'}, {g: 'type', name: 'Type'}];
var FB_CHEV = '<svg class="fb-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><polyline points="6 9 12 15 18 9"/></svg>';
var FB = {};
function fbGroupOf(p) { return isTagF(p) ? 'tags' : isSevF(p) ? 'sev' : isStateF(p) ? 'state' : isWhoF(p) ? (p === 'who:me' ? '' : 'who') : 'type'; }
var FB_DESC = 0;
function fbParts(g) { return fParts(typeF).filter(function (p) { return fbGroupOf(p) === g; }); }
function fbStatusOn() { return (filter !== 'open' || openPinned()) && filter !== 'svc' && !boardAll(); }
function fbItems(f) { return [].filter.call(f.m.querySelectorAll('.fb-i'), function (n) { return !n.hidden; }); }
function fbShow(f, on, back) {
  if (on) Object.keys(FB).forEach(function (g) { if (FB[g] !== f && !FB[g].pop.hidden) fbShow(FB[g], false); });
  if (on) { var r = f.b.getBoundingClientRect(); f.pop.classList.toggle('fb-end', r.left + r.width / 2 > (window.innerWidth || document.documentElement.clientWidth) / 2); }
  f.pop.hidden = !on;
  f.b.setAttribute('aria-expanded', on ? 'true' : 'false');
  if (!on && f.q && f.q.value) { f.q.value = ''; fbNarrow(f); }
  if (!on && back) f.b.focus();
}
function fbEnter(f, last, byKey) {
  fbShow(f, true);
  var all = fbItems(f);
  if (byKey && f.q && !f.q.hidden && !last) { f.q.focus(); return; }
  var picked = f.def.one ? all.filter(function (n) { return n.getAttribute('aria-checked') === 'true'; })[0] : null;
  var to = last ? all[all.length - 1] : picked || all[0];
  if (to) to.focus();
}
function fbNarrow(f) {
  if (!f.q) return;
  var want = f.q.hidden ? '' : foldCase(f.q.value.trim());
  [].forEach.call(f.m.querySelectorAll('.fb-i'), function (n) { n.hidden = !!want && foldCase(n._lbl.textContent).indexOf(want) < 0; });
}
function fbClear(g) {
  if (g === 'status') { OPEN_PINNED = false; setFilter('open'); return; }
  setType(fParts(typeF).filter(function (p) { return fbGroupOf(p) !== g; }).join('+'));
}
function fbClearAll() {
  typeF = fParts(typeF).filter(function (p) { return !fbGroupOf(p); }).join('+');
  searchQ = '';
  searchBack = '';
  OPEN_PINNED = false;
  var box = document.getElementById('card-search');
  if (box) box.value = '';
  setFilter('open');
}
function tipT(key) {
  var args = [].slice.call(arguments, 1), out = tx(key);
  args.forEach(function (a, i) { out = out.replace('{' + i + '}', function () { return a; }); });
  return out;
}
function filterTip(c) { return (c.tip ? tipT(c.tip, c.tipArg) + ' \u00b7 ' : '') + tipT(c.seg !== 'anom-chips' ? 'opens Board filtered to {0}, click again for all open' : 'opens Board filtered to {0}', tx(c.label)); }
function pickFilter(id) {
  OPEN_PINNED = false;
  var c = CH.filter(function (x) { return x.id === id; })[0];
  showTab('anoms');
  setFilter(c && c.id === filter && c.seg !== 'anom-chips' ? 'open' : id);
}
function fbPick(f, it) {
  if (f.def.g === 'sev' || f.def.g === 'state') {
    setType(it.dataset.type === f.def.g + ':all' ? fParts(typeF).filter(function (p) { return fbGroupOf(p) !== f.def.g; }).join('+') : toggledF(it.dataset.type));
    fbShow(f, false, true);
    return;
  }
  if (f.def.g !== 'status') { setType(toggledF(it.dataset.type)); return; }
  pickFilter(it.dataset.f);
  fbShow(f, false, true);
}
function fbBuild(def, box) {
  var wrap = el('div', 'fb-w' + (def.g === 'status' ? '' : ' fb-multi'));
  wrap.dataset.g = def.g;
  var b = el('button', 'fb-b', '<span class="fb-l" data-no-tx></span>' + FB_CHEV);
  b.type = 'button';
  b.id = 'fb-b-' + def.g;
  b.setAttribute('aria-haspopup', 'menu');
  b.setAttribute('aria-expanded', 'false');
  b.setAttribute('aria-controls', 'fb-m-' + def.g);
  var x = el('button', 'fb-x', '\u2715');
  x.type = 'button';
  x.hidden = true;
  x.setAttribute('data-no-tx', '');
  var pop = el('div', 'fb-pop');
  pop.hidden = true;
  var q = null;
  if (def.search) {
    q = el('input', 'fb-q');
    q.type = 'search';
    q.maxLength = 60;
    q.autocomplete = 'off';
    q.spellcheck = false;
    q.placeholder = def.search;
    q.setAttribute('aria-label', def.search);
    q.setAttribute('aria-controls', 'fb-m-' + def.g);
    q.hidden = true;
    pop.appendChild(q);
  }
  var m = el('div', 'fb-menu');
  m.id = 'fb-m-' + def.g;
  m.setAttribute('role', 'menu');
  m.setAttribute('aria-labelledby', b.id);
  pop.appendChild(m);
  wrap.append(b, x, pop);
  box.appendChild(wrap);
  var f = {def: def, wrap: wrap, b: b, x: x, pop: pop, q: q, m: m, items: Object.create(null)};
  b.addEventListener('click', function () { if (pop.hidden) fbEnter(f); else fbShow(f, false); });
  b.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && !pop.hidden) { e.preventDefault(); fbShow(f, false, true); }
    else if (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); fbEnter(f, e.key === 'ArrowUp', true); }
    else if (e.key === 'Escape' && !pop.hidden) { e.preventDefault(); e.stopPropagation(); fbShow(f, false, true); }
  });
  b.addEventListener('keyup', function (e) { if (e.key === ' ') e.preventDefault(); });
  x.addEventListener('click', function () { fbShow(f, false); fbClear(def.g); b.focus(); });
  if (q) q.addEventListener('input', function () { fbNarrow(f); });
  pop.addEventListener('keydown', function (e) {
    var all = fbItems(f), at = all.indexOf(document.activeElement), inQ = q && e.target === q;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); fbShow(f, false, true); }
    else if (e.key === 'Tab') fbShow(f, false);
    else if (inQ) { if (e.key === 'ArrowDown' && all.length) { e.preventDefault(); all[0].focus(); } }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (e.key === 'ArrowUp' && at === 0 && q && !q.hidden) q.focus();
      else if (all.length) all[e.key === 'ArrowDown' ? (at + 1) % all.length : (at <= 0 ? all.length - 1 : at - 1)].focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      if (all.length) all[e.key === 'Home' ? 0 : all.length - 1].focus();
    } else if ((e.key === 'Enter' || e.key === ' ') && at >= 0) {
      e.preventDefault();
      fbPick(f, all[at]);
    }
  });
  pop.addEventListener('keyup', function (e) { if (e.key === ' ' && e.target.closest('.fb-i')) e.preventDefault(); });
  m.addEventListener('click', function (e) {
    var it = e.target.closest('.fb-i');
    if (it) fbPick(f, it);
  });
  return f;
}
document.addEventListener('click', function (e) {
  Object.keys(FB).forEach(function (g) { if (!FB[g].pop.hidden && !FB[g].wrap.contains(e.target)) fbShow(FB[g], false); });
}, true);
(function () {
  var all = document.getElementById('fb-clear-all');
  if (all) all.addEventListener('click', fbClearAll);
})();
var FB_PHONE = '(max-width: 640px), (max-height: 500px) and (pointer: coarse)';
function fbSheet(on, quiet) {
  var wrap = document.getElementById('board-filters'), btn = document.getElementById('fb-sheet-btn'), sheet = document.getElementById('fb-sheet'), done = document.getElementById('fb-sheet-close');
  if (!wrap || !btn || !sheet) return;
  wrap.classList.toggle('fs-open', on);
  if (typeof scrollSync === 'function') scrollSync();
  btn.setAttribute('aria-expanded', on ? 'true' : 'false');
  if (on) { sheet.setAttribute('role', 'dialog'); sheet.setAttribute('aria-modal', 'true'); } else { sheet.setAttribute('role', 'group'); sheet.removeAttribute('aria-modal'); }
  if (on && done) done.focus();
  if (!on && !quiet) btn.focus();
}
function fbSheetStops() {
  return [].filter.call(document.querySelectorAll('#fb-sheet button, #fb-sheet input'), function (n) {
    return !n.disabled && !n.hidden && !n.closest('[hidden]') && n.getAttribute('tabindex') !== '-1';
  });
}
function fbSheetMark() {
  var n = document.querySelectorAll('#bf-lists .fb-w.on').length + document.querySelectorAll('#bf-main .qf-c[aria-pressed="true"]').length, badge = document.getElementById('fb-sheet-n');
  if (!badge) return;
  badge.textContent = n ? String(n) : '';
  badge.hidden = !n;
}
(function () {
  var btn = document.getElementById('fb-sheet-btn'), done = document.getElementById('fb-sheet-close'), scrim = document.getElementById('fb-scrim'), wrap = document.getElementById('board-filters'), sheet = document.getElementById('fb-sheet');
  if (!btn || !wrap || !sheet) return;
  var isOpen = function () { return wrap.classList.contains('fs-open'); };
  btn.addEventListener('click', function () { fbSheet(!isOpen()); });
  if (done) done.addEventListener('click', function () { fbSheet(false); });
  if (scrim) scrim.addEventListener('click', function () { fbSheet(false); });
  document.addEventListener('keydown', function (e) {
    if (!isOpen()) return;
    if (e.key === 'Escape') {
      if (Object.keys(FB).some(function (g) { return !FB[g].pop.hidden; })) return;
      var pal = document.getElementById('pal');
      if (e.defaultPrevented || (pal && !pal.hidden)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      fbSheet(false);
      return;
    }
    if (e.key !== 'Tab') return;
    var stops = fbSheetStops();
    if (!stops.length) return;
    var first = stops[0], last = stops[stops.length - 1], at = document.activeElement;
    if (!sheet.contains(at)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && at === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && at === last) { e.preventDefault(); first.focus(); }
  }, true);
  if (window.matchMedia) {
    var m = window.matchMedia(FB_PHONE);
    if (m && m.addEventListener) m.addEventListener('change', function () { if (!m.matches && isOpen()) fbSheet(false, true); });
  }
})();
function fbFill(f, parent, list, role, skip) {
  var keep = Object.create(null);
  list.forEach(function (e, i) {
    var it = f.items[e.id];
    if (!it) {
      it = el('button', 'fb-i');
      it.type = 'button';
      it.tabIndex = -1;
      it.setAttribute('role', role);
      if (f.def.g === 'status') it.dataset.f = e.id; else it.dataset.type = e.id;
      if (e.ini != null) it.appendChild(el('span', 'qf-av', esc(e.ini))).setAttribute('aria-hidden', 'true');
      if (e.dot) { it._dot = it.appendChild(el('span', 'fb-dot')); it._dot.setAttribute('aria-hidden', 'true'); }
      FB_DESC += 1;
      it._lbl = it.appendChild(el('span', 'lbl'));
      it._lbl.id = 'fb-l-' + FB_DESC;
      if (e.data) it._lbl.setAttribute('data-no-tx', '');
      it._count = it.appendChild(el('span', 'count'));
      it._count.id = 'fb-c-' + FB_DESC;
      it.setAttribute('aria-labelledby', it._lbl.id + ' ' + it._count.id);
      if (e.tip) {
        it._desc = it.appendChild(el('span', 'fb-d'));
        it._desc.id = 'fb-d-' + FB_DESC;
        it.setAttribute('aria-describedby', it._desc.id);
      }
      f.items[e.id] = it;
    }
    keep[e.id] = 1;
    var cls = 'fb-i' + (e.k ? ' ' + e.k : '') + (e.n ? '' : ' zero');
    if (it.className !== cls) it.className = cls;
    if (it._dot && it._dot.className !== 'fb-dot ' + e.dot) it._dot.className = 'fb-dot ' + e.dot;
    if (it._said !== e.label) { it._said = e.label; it._lbl.textContent = e.label; }
    if (it._n !== String(e.n)) { it._n = String(e.n); it._count.textContent = it._n; }
    var on = e.on != null ? e.on : role === 'menuitemradio' ? e.id === filter : hasF(e.id);
    it.setAttribute('aria-checked', on ? 'true' : 'false');
    if (e.tip && it.getAttribute('title') !== e.tip) it.title = e.tip;
    if (it._desc && it._desc.textContent !== e.tip) it._desc.textContent = e.tip;
    var at = parent.children[i + skip];
    if (at !== it) parent.insertBefore(it, at || null);
  });
  Object.keys(f.items).forEach(function (id) {
    var it = f.items[id];
    if (keep[id] || it.parentNode !== parent) return;
    it.remove();
    delete f.items[id];
  });
}
function fbSay(f, chosen, said) {
  var name = tx(f.def.name), lb = f.b.querySelector('.fb-l');
  var text = said || (!chosen.length ? name : chosen.length === 1 ? name + ': ' + chosen[0] : tx('{0} ({1})').replace('{0}', function () { return name; }).replace('{1}', chosen.length));
  if (lb.textContent !== text) lb.textContent = text;
  f.wrap.classList.toggle('on', chosen.length > 0);
  f.x.hidden = !chosen.length;
  var clear = tx('Clear {0} filter').replace('{0}', function () { return name; });
  f.x.setAttribute('aria-label', clear);
  f.x.title = clear;
  return chosen.length > 0;
}
function renderFilterLists(base) {
  var box = document.getElementById('bf-lists');
  if (!box) return;
  FB_GROUPS.forEach(function (def) { if (!FB[def.g]) FB[def.g] = fbBuild(def, box); });
  var had = document.activeElement, on = false, all = document.getElementById('fb-clear-all'), mine = !!had && (had === all || box.contains(had));
  var st = FB.status, cur = CH.filter(function (x) { return x.id === filter; })[0];
  fbFill(st, st.m, FB_STATES.filter(function (id) { return !(CARD_VIEW === 'board' && COLUMN_STATES.indexOf(id) >= 0); }).map(function (id) { return CH.filter(function (x) { return x.id === id; })[0]; }).filter(Boolean).map(function (c) {
    return {id: c.id, label: c.chip || c.label, n: c.n, k: c.k, tip: filterTip(c)};
  }), 'menuitemradio', 0);
  var shownCur = cur && cur.id !== 'svc' ? tx(cur.chip || cur.label) + (cur.n === '' ? '' : ' ' + cur.n) : '';
  on = fbSay(st, fbStatusOn() ? [shownCur] : [], shownCur && !boardAll() ? tx(st.def.name) + ': ' + shownCur : '') || on;
  var sevOf = fParts(typeF).filter(isSevF)[0] || '';
  fbFill(FB.sev, FB.sev.m, [{id: 'sev:all', label: 'All', n: base.length, tip: tx('cards of every severity'), on: !sevOf}].concat(CARD_SEVS.map(function (s) {
    return {id: 'sev:' + s, label: mapGet(SEV, s)[0], n: base.filter(function (a) { return a.sev === s; }).length, k: mapGet(SEV, s)[1], tip: tipT('cards of {0} severity', tx(mapGet(SEV, s)[0])), on: sevOf === 'sev:' + s};
  })), 'menuitemradio', 0);
  on = fbSay(FB.sev, sevOf ? [tx(typeName(sevOf))] : []) || on;
  var stOf = fParts(typeF).filter(isStateF)[0] || '';
  fbFill(FB.state, FB.state.m, [{id: 'state:all', label: 'All', n: base.length, tip: tx('cards whether firing or stopped'), on: !stOf},
    {id: 'state:firing', label: STATE_NAMES['state:firing'], n: base.filter(function (a) { return typeIs(a, 'state:firing'); }).length, tip: tx('cards that are still firing'), on: stOf === 'state:firing'},
    {id: 'state:stopped', label: STATE_NAMES['state:stopped'], n: base.filter(function (a) { return typeIs(a, 'state:stopped'); }).length, k: 'k-stopped', tip: tx('cards that stopped firing'), on: stOf === 'state:stopped'}], 'menuitemradio', 0);
  on = fbSay(FB.state, stOf ? [tx(typeName(stOf))] : []) || on;
  var n = Object.create(null);
  base.forEach(function (a) { tagIds(a).forEach(function (t) { n[t] = (n[t] || 0) + 1; }); });
  var tags = Object.keys(TAG_NAMES).map(function (id) {
    return {id: 'tag:' + id, label: tagName(id), data: !tagBuiltin(id), n: n[id] || 0, dot: tagClass(id).split(' ').filter(function (c) { return c.indexOf('th-') === 0; }).join(' '), tip: mapGet(TECH_TAGS, id) ? tipT('cards tagged {0}: {1} to fix them', tagName(id), tx(mapGet(TECH_TAGS, id))) : tipT('cards tagged {0}: they go to its Teams channel once they have a business sentence', tagName(id))};
  });
  if (tags.length) tags.push({id: UNTAGGED_F, label: 'Untagged', n: base.filter(function (a) { return !tagIds(a).length; }).length, tip: tx('cards with no tag')});
  fbFill(FB.tags, FB.tags.m, tags, 'menuitemcheckbox', 0);
  FB.tags.wrap.hidden = !tags.length;
  on = fbSay(FB.tags, fbParts('tags').map(function (p) { return p === UNTAGGED_F ? tx('Untagged') : tagName(p.slice(4)); })) || on;
  var people = whoPeople(base), known = whoPeople(A.concat(ARCHIVED));
  Object.keys(people).forEach(function (s) { if (!people[s].n && known[s]) people[s].name = known[s].name; });
  var who = [{id: 'who:any', label: WHO_CHIPS['who:any'], n: base.filter(function (a) { return typeIs(a, 'who:any'); }).length, tip: tx('cards with an assignee, whoever it is')},
    {id: 'who:none', label: WHO_CHIPS['who:none'], n: base.filter(function (a) { return typeIs(a, 'who:none'); }).length, tip: tx('cards with no assignee')}];
  Object.keys(people).sort(function (x, y) { return people[y].n - people[x].n || (x < y ? -1 : 1); }).forEach(function (s) {
    var p = people[s];
    who.push({id: 'who:u:' + s, label: p.name, n: p.n, ini: p.name.split(/[\s._-]+/).filter(Boolean).map(function (w) { return w.charAt(0); }).join('').slice(0, 2).toUpperCase(), tip: tipT('cards assigned to {0}', p.name)});
  });
  fbFill(FB.who, FB.who.m, who, 'menuitemcheckbox', 0);
  on = fbSay(FB.who, fbParts('who').map(function (p) { return isPersonF(p) ? (mapGet(people, p.slice(6)) || {name: p.slice(6)}).name : tx(mapGet(WHO_CHIPS, p) || typeName(p)); })) || on;
  var counts = Object.create(null);
  base.forEach(function (a) { var t = typeOf(a); counts[t] = (counts[t] || 0) + 1; });
  fbParts('type').forEach(function (p) { if (!counts[p]) counts[p] = 0; });
  var types = Object.keys(counts).sort(function (x, y) { return counts[y] - counts[x] || (typeName(x) < typeName(y) ? -1 : 1); });
  fbFill(FB.type, FB.type.m, types.map(function (t) { return {id: t, label: typeName(t), n: counts[t], tip: tipT(counts[t] === 1 ? '{0} {1} card (signal {2})' : '{0} {1} cards (signal {2})', counts[t], tx(typeName(t)), t)}; }), 'menuitemcheckbox', 0);
  FB.type.wrap.hidden = !types.length;
  on = fbSay(FB.type, fbParts('type').map(function (p) { return tx(typeName(p)); })) || on;
  [FB.tags, FB.who].forEach(function (f) {
    var many = Object.keys(f.items).length > FB_SEARCH_AT;
    if (f.q.hidden === many) { f.q.hidden = !many; if (!many) f.q.value = ''; }
    fbNarrow(f);
  });
  Object.keys(FB).forEach(function (g) { if (FB[g].wrap.hidden && !FB[g].pop.hidden) fbShow(FB[g], false); });
  all.hidden = !(on || !!searchQ);
  fbSheetMark();
  if (!mine) return;
  if (had.isConnected && !had.closest('[hidden]')) { if (had !== document.activeElement) had.focus(); return; }
  FB.status.b.focus();
}
function renderQuick() {
  var main = document.getElementById('bf-main');
  if (!main) return;
  var act = document.activeElement;
  var back = act && main.contains(act) && act.classList.contains('qf-c') ? '[data-type="' + act.dataset.type + '"]' : '';
  main.innerHTML = '';
  var base = filterBase(filter);
  if (ME_USER) {
    var mine = base.filter(function (a) { return typeIs(a, 'who:me'); }).length;
    var me = el('button', 'qf-c' + (mine ? '' : ' zero'), '<span class="lbl">Mine</span><span class="count">' + esc(mine) + '</span>');
    me.type = 'button'; me.dataset.type = 'who:me';
    me.setAttribute('aria-pressed', hasF('who:me') ? 'true' : 'false');
    me.title = 'cards assigned to you \u00b7 ' + (hasF('who:me') ? 'click again to drop this filter' : 'shows only them; combines with the other group');
    me.addEventListener('click', function () { setType(toggledF('who:me')); });
    main.appendChild(me);
  }
  renderFilterLists(base);
  if (back) { var again = main.querySelector(back); if (again) again.focus(); }
}
function boardFocus(board) {
  var f = BOARD_FOCUS, col = f && board.querySelector('.bcol[data-col="' + f.col + '"]');
  BOARD_FOCUS = null;
  if (!col) return;
  var hd = col.querySelector('.bcol-h'), to = null;
  if (f.kind === 'more') to = col.querySelector('.bcol-more-next');
  else [].some.call(col.querySelectorAll('.tile'), function (t) { if (t.dataset.key === f.key) { to = t.querySelector('.tile-open'); return true; } return false; });
  if (to) to.focus();
  if (f.kind === 'more' && hd && hd.scrollIntoView) hd.scrollIntoView({block: 'nearest'});
}
function renderBoard(root, groups) {
  var cards = [], nextTiles = {};
  groups.forEach(function (gr) { gr.list.forEach(function (a) { if (cards.indexOf(a) < 0) cards.push(a); }); });
  var board = el('div', 'board');
  BOARD_COLS.forEach(function (c) {
    var list = cards.filter(function (a) { return boardColumn(a) === c[0]; }).sort(function (x, y) {
      return bySevOrd(x, y) || (c[0] === 'open' ? (x.status === 'open' ? 0 : 1) - (y.status === 'open' ? 0 : 1) : 0) || String(y.lastSeen || y.firstSeen || '').localeCompare(String(x.lastSeen || x.firstSeen || ''));
    });
    var col = el('section', 'bcol bcol-' + c[0]);
    col.dataset.col = c[0];
    wireDrop(col);
    var hd = el('header', 'bcol-h', (c[0] === 'done' ? DONE_TICK : '') + '<h3>' + esc(c[1]) + '</h3><span class="count">' + list.length + '</span>');
    hd.title = c[2];
    col.appendChild(hd);
    var body = el('div', 'bcol-body');
    if (!list.length) body.appendChild(el('p', 'bcol-empty', esc(BOARD_EMPTY[c[0]])));
    if (list.length <= BOARD_SHOWN + 1) delete BOARD_FULL[c[0]];
    var all = list.length <= BOARD_SHOWN + 1, heldAt = list.findIndex(function (a) { return a.key === DRAWER; });
    var count = all ? list.length : Math.min(list.length, BOARD_FULL[c[0]] || BOARD_SHOWN);
    var extra = !all && heldAt >= count ? heldAt : -1;
    list.slice(0, count).forEach(function (a) { var n = tileFor(a, nextTiles); delete n.dataset.held; body.appendChild(n); });
    if (extra >= 0) { var tail = tileFor(list[extra], nextTiles); tail.dataset.held = '1'; body.appendChild(tail); }
    var left = list.length - count - (extra >= 0 ? 1 : 0), step = Math.min(BOARD_STEP, left);
    var more = null, fewer = null;
    if (left > 0) {
      var upto = count, firstNew = -1, added = 0;
      while (added < step && upto < list.length) { if (upto !== extra) { if (firstNew < 0) firstNew = upto; added++; } upto++; }
      more = el('button', 'bcol-more bcol-more-next', 'Show ' + step + ' more' + (step < left ? ' (' + left + ' left)' : ''));
      more.type = 'button';
      more.addEventListener('click', function () { BOARD_FOCUS = {col: c[0], kind: 'tile', key: list[firstNew].key}; BOARD_FULL[c[0]] = upto; setFilter(filter); });
      body.appendChild(more);
    }
    if (BOARD_FULL[c[0]] && count > BOARD_SHOWN) {
      fewer = el('button', 'bcol-more bcol-more-less', 'Show fewer');
      fewer.type = 'button';
      fewer.addEventListener('click', function () { BOARD_FOCUS = {col: c[0], kind: 'more'}; delete BOARD_FULL[c[0]]; setFilter(filter); });
      body.appendChild(fewer);
    }
    col.appendChild(body);
    board.appendChild(col);
  });
  root.appendChild(board);
  boardFocus(board);
  var note = el('p', 'board-note');
  note.id = 'board-note';
  note.setAttribute('aria-live', 'polite');
  root.insertBefore(note, board);
  boardTabs(root, board, note);
  TILES = nextTiles;
  if (DRAWER && cards.some(function (a) { return a.key === DRAWER; })) openDrawer(DRAWER, true);
  else if (!looseDrawer()) { DRAWER = null; var gone = drawerNode(root); if (gone) gone.remove(); }
}
var BOARD_AT = 'open', BOARD_Q = '(max-width: 640px), (max-height: 500px) and (pointer: coarse)';
function boardPhone() { try { return !!(window.matchMedia && window.matchMedia(BOARD_Q).matches); } catch (e) { return false; } }
function boardMark(board, bar) {
  var phone = boardPhone();
  [].forEach.call(board.children, function (c) {
    if (phone && c.dataset.col !== BOARD_AT) c.setAttribute('inert', ''); else c.removeAttribute('inert');
    if (phone) { c.setAttribute('aria-labelledby', 'bcol-t-' + c.dataset.col); c.tabIndex = -1; } else { c.removeAttribute('aria-labelledby'); c.removeAttribute('tabindex'); }
  });
  [].forEach.call(bar.children, function (b) {
    if (b.dataset.col !== BOARD_AT) { b.removeAttribute('aria-current'); return; }
    b.setAttribute('aria-current', 'true');
    if (phone && bar.firstElementChild) {
      var left = b.offsetLeft - bar.firstElementChild.offsetLeft, right = left + b.offsetWidth;
      if (left < bar.scrollLeft) bar.scrollLeft = left;
      else if (right > bar.scrollLeft + bar.clientWidth) bar.scrollLeft = right - bar.clientWidth;
    }
  });
}
function boardSync(focus) {
  var board = document.querySelector('#anoms .board'), bar = document.querySelector('#anoms .board-tabs');
  if (!board || !bar) return;
  boardMark(board, bar);
  var col = board.querySelector('.bcol[data-col="' + BOARD_AT + '"]');
  if (!col || !boardPhone()) return;
  board.scrollLeft = col.offsetLeft - board.firstElementChild.offsetLeft;
  if (focus) col.focus({preventScroll: true});
}
function boardTabs(root, board, note) {
  var bar = el('div', 'board-tabs');
  bar.setAttribute('role', 'group');
  bar.setAttribute('aria-label', 'Board columns');
  [].forEach.call(board.children, function (col) {
    var h = col.querySelector('.bcol-h h3');
    h.id = 'bcol-t-' + col.dataset.col;
    var b = el('button', 'board-tab', esc(h.textContent) + '<span class="count">' + esc(col.querySelector('.bcol-h .count').textContent) + '</span>');
    b.type = 'button';
    b.dataset.col = col.dataset.col;
    b.addEventListener('click', function () { BOARD_AT = col.dataset.col; boardSync(true); });
    bar.appendChild(b);
  });
  board.addEventListener('scroll', function () {
    if (!boardPhone() || !board.firstElementChild) return;
    var x = board.scrollLeft + board.firstElementChild.offsetLeft, best = null;
    [].forEach.call(board.children, function (c) { if (!best || Math.abs(c.offsetLeft - x) < Math.abs(best.offsetLeft - x)) best = c; });
    if (best && best.dataset.col !== BOARD_AT) { BOARD_AT = best.dataset.col; boardMark(board, bar); }
  }, {passive: true});
  root.insertBefore(bar, note);
  boardSync(false);
}
function boardSearchHint() {
  var f = document.getElementById('card-search');
  if (f) f.setAttribute('placeholder', boardPhone() ? 'Search cards' : 'Search cards: number, service, text, assignee, ticket');
}
(function () {
  var mq = null;
  try { mq = window.matchMedia ? window.matchMedia(BOARD_Q) : null; } catch (e) { mq = null; }
  var change = function () { boardSync(false); boardSearchHint(); };
  if (mq && mq.addEventListener) mq.addEventListener('change', change);
  else if (mq && mq.addListener) mq.addListener(change);
  boardSearchHint();
  var panel = document.getElementById('panel-anoms');
  if (panel && window.MutationObserver) new MutationObserver(function () { if (!panel.hidden) boardSync(false); }).observe(panel, {attributes: true, attributeFilter: ['hidden']});
})();
var DRAWER_WIDE_KEY = 'skopax.drawer.wide';
var ICON_EXPAND = '<svg class="cd-x-i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><polyline points="11 17 6 12 11 7"/><polyline points="18 17 13 12 18 7"/></svg>';
var ICON_SHRINK = '<svg class="cd-x-i" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><polyline points="13 17 18 12 13 7"/><polyline points="6 17 11 12 6 7"/></svg>';
function drawerWide(wrap, on) {
  var b = wrap.querySelector('.cd-expand'), label = on ? 'Shrink' : 'Expand', hint = on ? 'Shrink the card to the narrow view' : 'Expand the card to the wide view';
  wrap.classList.toggle('wide', on);
  b.innerHTML = (on ? ICON_SHRINK : ICON_EXPAND) + '<span class="cd-x-l"></span>';
  b.querySelector('.cd-x-l').textContent = label;
  b.setAttribute('aria-label', hint);
  b.title = hint;
  b.setAttribute('aria-pressed', on ? 'true' : 'false');
}
function drawerNode(root) { return [].filter.call(root.children, function (c) { return c.classList.contains('card-drawer'); })[0] || null; }
var LOOSE = null;
function drawerCard(key) {
  return CARDS.filter(function (x) { return x.key === key; })[0] || (LOOSE && LOOSE.key === key ? LOOSE : null);
}
function looseDrawer() { return !!(LOOSE && DRAWER && LOOSE.key === DRAWER); }
function openDrawer(key, quiet) {
  var a = CARDS.filter(function (x) { return x.key === key; })[0];
  if (!a) return;
  LOOSE = null;
  showDrawer(a, quiet);
}
function openDrawerCard(c, quiet) {
  if (!c || !c.key) return;
  var a = CARDS.filter(function (x) { return x.key === c.key; })[0];
  if (a && CARD_VIEW === 'board' && filter !== 'closed') { openDrawer(a.key, quiet); return; }
  LOOSE = a || (c.label ? c : Object.assign({}, c, {label: c.num ? 'Card #' + c.num : c.key}));
  showDrawer(LOOSE, quiet);
}
function cardIndex(a) { var i = CARDS.indexOf(a); return i >= 0 ? i : 'n' + (a.num || 0); }
function showDrawer(a, quiet) {
  var key = a.key, root = document.getElementById('anoms');
  if (!root) return;
  if (DRAWER !== key) linkMoved();
  DRAWER = key;
  var old = drawerNode(root);
  if (old && old.dataset.key === key) { refreshDrawer(old, a, root); return; }
  if (old) old.remove();
  var wrap = el('div', 'card-drawer');
  wrap.dataset.key = key;
  wrap.dataset.sig = cardSig(a);
  wrap.setAttribute('role', 'dialog');
  wrap.setAttribute('aria-modal', 'true');
  wrap.setAttribute('aria-label', svcName(a) + ' / ' + a.label);
  wrap.innerHTML = '<div class="cd-backdrop"></div><div class="cd-panel"><div class="cd-bar"><button type="button" class="btn sec small cd-expand"></button><span class="cd-t">' + (a.num ? 'Card #' + esc(a.num) : 'Card') + '</span>' +
    '<button type="button" class="btn sec small cd-close">Close</button></div></div>';
  var card = drawerArticle(a);
  wrap.querySelector('.cd-panel').appendChild(card);
  root.appendChild(wrap);
  if (typeof scrollSync === 'function') scrollSync();
  cardOpen(card, true);
  root.querySelectorAll('.tile').forEach(function (t) { t.classList.toggle('on', t.dataset.key === key); });
  drawerWide(wrap, load(DRAWER_WIDE_KEY) === '1');
  wrap.querySelector('.cd-expand').addEventListener('click', function () {
    var on = !wrap.classList.contains('wide');
    drawerWide(wrap, on);
    save(DRAWER_WIDE_KEY, on ? '1' : '0');
  });
  wrap.querySelector('.cd-backdrop').addEventListener('click', closeDrawer);
  wrap.querySelector('.cd-close').addEventListener('click', closeDrawer);
  wrap.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.stopPropagation(); closeDrawer(); } });
  if (!quiet) wrap.querySelector('.cd-close').focus();
  if (window.__skopaxRender) window.__skopaxRender();
}
function refreshDrawer(wrap, a, root) {
  root.querySelectorAll('.tile').forEach(function (t) { t.classList.toggle('on', t.dataset.key === a.key); });
  var sig = cardSig(a);
  if (wrap.dataset.sig === sig) return;
  var panel = wrap.querySelector('.cd-panel'), at = panel.scrollTop, held = panel.querySelector('article.inc');
  var card = drawerArticle(a);
  if (held) panel.replaceChild(card, held); else panel.appendChild(card);
  cardOpen(card, true);
  wrap.dataset.sig = sig;
  wrap.setAttribute('aria-label', svcName(a) + ' / ' + a.label);
  panel.scrollTop = at;
  if (window.__skopaxRender) window.__skopaxRender();
}
function drawerArticle(a) {
  var card = anomCard(a, cardIndex(a), true);
  if (CARDS.indexOf(a) < 0) { closedActs(a, card); looseLast(a, card); }
  return card;
}
var CARD_MORE = {};
function menuNote(b, text) { if (b && b.closest && b.closest('.card-more-box')) noticeToast(text); }
function menuShown(n) { return !n.hidden && !n.classList.contains('ro-gone'); }
function menuSeps(list) {
  var seps = [].filter.call(list.children, function (n) { return n.getAttribute('role') === 'separator'; });
  seps.forEach(function (sep) {
    var before = false, after = false, n;
    for (n = sep.previousElementSibling; n; n = n.previousElementSibling) if (n.getAttribute('role') === 'menuitem' && menuShown(n)) { before = true; break; }
    for (n = sep.nextElementSibling; n && n.getAttribute('role') !== 'separator'; n = n.nextElementSibling) if (menuShown(n)) { after = true; break; }
    sep.hidden = !(before && after);
  });
}
function menuTips(list) {
  [].forEach.call(list.querySelectorAll('[role="menuitem"]'), function (it) {
    var t = it.getAttribute('title');
    if (t != null) it.removeAttribute('title');
    var why = it.dataset.locked ? t : '';
    var text = why || it.dataset.sub || '';
    if (!text) { it.removeAttribute('data-subtitle'); return; }
    var said = why ? text : tx(text);
    if (it.getAttribute('data-subtitle') !== said) it.setAttribute('data-subtitle', said);
  });
}
function menuItems(list) { return [].filter.call(list.querySelectorAll('[role="menuitem"]'), function (n) { return menuShown(n) && !n.disabled; }); }
function cardMenu(list, more, on, back) {
  list.hidden = !on;
  more.setAttribute('aria-expanded', on ? 'true' : 'false');
  if (on) CARD_MORE[list.dataset.key] = 1; else delete CARD_MORE[list.dataset.key];
  if (!on && back) more.focus();
}
document.addEventListener('click', function (e) {
  if (!e.target.isConnected) return;
  document.querySelectorAll('.cm-wrap > .card-more-box:not([hidden])').forEach(function (m) {
    var w = m.parentNode;
    if (!w.contains(e.target)) cardMenu(m, w.querySelector('.card-more'), false);
  });
});
function cardMore(a, box) {
  var wrap = el('span', 'cm-wrap'), more = el('button', 'btn sec free card-more', 'More'), list = el('div', 'card-more-box');
  more.type = 'button';
  list.id = 'card-more-' + box.dataset.i;
  list.dataset.key = a.key;
  list.setAttribute('role', 'menu');
  list.setAttribute('aria-label', 'More actions');
  more.setAttribute('aria-controls', list.id);
  more.setAttribute('aria-haspopup', 'menu');
  more.title = 'More actions: status moves, Investigate, Jira, channels and the link';
  wrap.append(more, list);
  function open(on) {
    if (on) { menuSeps(list); menuTips(list); }
    cardMenu(list, more, on);
    var first = on && menuItems(list)[0];
    if (first) first.focus();
  }
  more.addEventListener('click', function () { open(list.hidden); });
  more.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      var all = menuItems(list);
      if (list.hidden) open(true);
      else if (all.length) all[e.key === 'ArrowDown' ? 0 : all.length - 1].focus();
    }
    else if (e.key === 'Escape' && !list.hidden) { e.preventDefault(); e.stopPropagation(); cardMenu(list, more, false, true); }
  });
  list.addEventListener('keydown', function (e) {
    var all = menuItems(list), at = all.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (all.length) all[e.key === 'ArrowDown' ? (at + 1) % all.length : (at <= 0 ? all.length - 1 : at - 1)].focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      if (all.length) all[e.key === 'Home' ? 0 : all.length - 1].focus();
    } else if (e.key === 'Enter' && at >= 0) {
      e.preventDefault();
      all[at].click();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      cardMenu(list, more, false, true);
    } else if (e.key === 'Tab') cardMenu(list, more, false);
  });
  list.addEventListener('click', function (e) {
    var it = e.target.closest('[role="menuitem"]');
    if (!it || it.dataset.confirm) return;
    var f = document.activeElement;
    cardMenu(list, more, false, !f || f === document.body || list.contains(f));
  });
  function fill(groups) {
    groups.map(function (g) { return g.filter(Boolean); }).filter(function (g) { return g.length; }).forEach(function (g, n) {
      if (n) { var sep = el('div', 'cm-sep'); sep.setAttribute('role', 'separator'); list.append(sep); }
      g.forEach(function (it) { it.setAttribute('role', 'menuitem'); it.tabIndex = -1; list.append(it); });
    });
  }
  cardMenu(list, more, !!CARD_MORE[a.key]);
  return {wrap: wrap, button: more, box: list, fill: fill};
}
function copyTip(a) { return a.num ? 'Copy the link to card #' + a.num + ': it opens the Board with this card open' : 'Copy a link that opens this anomaly'; }
function closedActs(a, card) {
  var box = card.querySelector('.acts'), nb = card.querySelector('.notif');
  if (nb) nb.remove();
  if (!box) return;
  box.dataset.wired = '1';
  box.hidden = false;
  box.classList.add('acts-closed', 'acts-grouped', 'acts-panel');
  var main = el('div', 'card-main'), more = cardMore(a, box), fu = followOf(a), status = [], tail = [];
  box.appendChild(loginHint(a));
  if (a.num) {
    var chat = el('a', 'btn sec chat-btn', 'Ask AI');
    chat.href = '/#t=chat/new/' + encodeURIComponent(a.num);
    chat.title = 'Opens a new private chat with this card attached: ask why it fired, what the investigation found, who should look';
    main.appendChild(chat);
  }
  if (a.live && a.num && (a.muted || a.triage)) {
    var re = el('button', 'btn sec op-btn op-only', 'Reopen');
    re.type = 'button';
    re.hidden = !(window.__skopaxOperator && window.__skopaxOperator());
    re.title = 'Reopen: back to Open, like a drag to the Open column';
    re.addEventListener('click', function () { if (re.getAttribute('aria-disabled') !== 'true') looseAct(a, re, 'reopen', 'Reopen '); });
    status.push(re);
  }
  if (a.live && a.num && fu && fu.closeAt && a.triage !== 'handled') {
    var keep = el('button', 'btn sec op-btn keep-open', 'Keep open');
    keep.type = 'button';
    keep.title = KEEP_TIP;
    keep.addEventListener('click', function () { if (keep.getAttribute('aria-disabled') !== 'true') looseAct(a, keep, 'keep', 'Keep open '); });
    status.push(keep);
  }
  if (a.num) {
    var copy = el('button', 'btn sec free', ICON_LINK + 'Copy link');
    copy.type = 'button';
    copy.title = copyTip(a);
    copy.addEventListener('click', function () { copyUrl(location.origin + '/c/' + a.num, copy); });
    tail.push(copy);
  }
  more.fill([status, tail]);
  if (main.children.length) box.appendChild(main);
  if (more.box.children.length) box.append(more.wrap);
}
function looseLast(a, card) {
  var la = card.querySelector('.last-act'), html = a.last && window.__skopaxLastLine ? window.__skopaxLastLine(a.last, a) : '';
  if (!la) return;
  la.innerHTML = html;
  la.hidden = !html;
}
function paintLooseLast() {
  var a = looseDrawer() ? LOOSE : null, root = document.getElementById('anoms'), w = a && root ? drawerNode(root) : null;
  var card = w && w.querySelector('article.inc');
  if (card) looseLast(a, card);
}
var KEEP_TIP = 'Keep open: the card stays open until someone closes it';
function loginHint(a) {
  var h = el('p', 'login-hint ro-line');
  h.dataset.roNote = 'cards';
  h.dataset.next = a.num ? '/c/' + a.num : location.pathname + location.search;
  h.hidden = true;
  return h;
}
function looseAct(a, b, type, lead) {
  var api = window.__skopaxApi;
  if (!api) return;
  var run = cardRun(a.key, function () { return api('POST', '/api/actions', {type: type, key: a.key, target: a.key, label: lead + svcName(a) + ' ' + a.label}); });
  if (!run) return;
  b.disabled = true;
  run.then(function () {
    return api('GET', '/api/cards/' + encodeURIComponent(a.num)).catch(function () { return null; });
  }).then(function (c) {
    b.disabled = false;
    if (c && c.key && DRAWER === a.key) { LOOSE = c; var root = document.getElementById('anoms'), w = root && drawerNode(root); if (w) refreshDrawer(w, c, root); }
  }, function (e) {
    b.disabled = false;
    if (!e || (e.code !== 401 && e.code !== 403)) b.textContent = 'Not saved, try again';
  });
}
function linkMoved() { if (typeof LINK_ASK === 'number') LINK_ASK++; }
function closeDrawer() {
  var root = document.getElementById('anoms'), key = DRAWER;
  linkMoved();
  DRAWER = null;
  LOOSE = null;
  var d = root && root.querySelector('.card-drawer');
  if (d) d.remove();
  if (key) delete OPENK[key];
  cardUrlOff(key);
  var t = root && [].filter.call(root.querySelectorAll('.tile'), function (x) { return x.dataset.key === key; })[0];
  if (root) root.querySelectorAll('.tile.on').forEach(function (x) { x.classList.remove('on'); });
  if (t && t.dataset.held) {
    var colEl = t.closest('.bcol'), prev = t.previousElementSibling;
    BOARD_FOCUS = {col: colEl && colEl.dataset.col, kind: prev && prev.classList.contains('tile') ? 'tile' : 'more', key: prev && prev.dataset.key};
    setFilter(filter);
    return;
  }
  if (t) (t.querySelector('.tile-open') || t).focus();
}
var CARD_URL = null;
function cardHash(a) { return a.num ? '#c=' + a.num : '#a=' + linkKey(a.key); }
function cardShown(key) { return CARD_VIEW === 'board' ? DRAWER === key : !!OPENK[key]; }
function cardUrlHeld() { return !!CARD_URL && curTab === 'anoms' && CARD_URL.path === tabPath(curTab) && cardShown(CARD_URL.key); }
function cardUrl(a, push) {
  var same = CARD_URL && CARD_URL.key === a.key;
  CARD_URL = {key: a.key, path: tabPath(curTab)};
  if (same && push) return;
  history[push ? 'pushState' : 'replaceState'](null, '', location.pathname + location.search + cardHash(a));
}
function cardUrlOff(key) {
  if (CARD_URL && (!key || CARD_URL.key === key)) tabUrl();
}
function tabUrl() {
  CARD_URL = null;
  history.replaceState(null, '', location.pathname + location.search + '#t=' + tabPath(curTab || 'anoms'));
}
function dropCard() {
  var key = CARD_URL && CARD_URL.key;
  if (!key) return;
  CARD_URL = null;
  delete OPENK[key];
  if (DRAWER === key) { closeDrawer(); return; }
  [].forEach.call(document.querySelectorAll('#anoms article.inc'), function (c) {
    if (c.dataset.key !== key || c.closest('.card-drawer')) return;
    c.classList.remove('linked');
    cardOpen(c, false);
  });
}
var SHOWN_KEYS = null, HIDE_WATCH = {}, TOAST_MS = 8000, TOAST_MAX = 3, HIDE_WATCH_MS = 15000;
function watchHide(key) { if (SHOWN_KEYS && SHOWN_KEYS[key]) HIDE_WATCH[key] = Date.now(); }
function hideCheck() {
  var now = Date.now();
  Object.keys(HIDE_WATCH).forEach(function (k) {
    if (now - HIDE_WATCH[k] > HIDE_WATCH_MS) { delete HIDE_WATCH[k]; return; }
    if (!SHOWN_KEYS || SHOWN_KEYS[k]) return;
    delete HIDE_WATCH[k];
    hiddenToast(k);
  });
}
function toastBox() {
  var box = document.getElementById('toasts');
  if (box) return box;
  box = el('div', 'toasts');
  box.id = 'toasts';
  box.setAttribute('role', 'status');
  box.setAttribute('aria-live', 'polite');
  document.body.appendChild(box);
  return box;
}
function cardInFlight(a) {
  return !!(a.owner || a.assigned || a.ticket || (['progress', 'handled'].indexOf(a.triage) >= 0 && ['pod', 'auto'].indexOf(a.triagedBy) < 0));
}
function noticeToast(text) {
  var box = toastBox();
  var t = el('div', 'toast', '<span class="toast-t"></span><span class="toast-acts"><button type="button" class="toast-x" aria-label="Dismiss" title="Dismiss">\u00d7</button></span>');
  t.querySelector('.toast-t').textContent = text;
  var timer = setTimeout(function () { t.remove(); }, TOAST_MS);
  t.querySelector('.toast-x').addEventListener('click', function () { clearTimeout(timer); t.remove(); });
  box.appendChild(t);
  while (box.children.length > TOAST_MAX) box.firstChild.remove();
  return t;
}
function stayToast(a) {
  var name = a.num ? '#' + a.num : svcName(a) + ' / ' + a.label;
  return noticeToast(name + ' stays on the board while it has an owner, a ticket or work in progress; it moves to Information when none of those remain');
}
function holdToast(t) {
  var left = TOAST_MS, started = Date.now(), timer = null, held = 0;
  function gone() { clearTimeout(timer); t.remove(); }
  function run() { started = Date.now(); clearTimeout(timer); timer = setTimeout(gone, left); }
  function hold() { if (held++) return; clearTimeout(timer); left = Math.max(0, left - (Date.now() - started)); }
  function free() { if (held && --held === 0) run(); }
  t.addEventListener('mouseenter', hold);
  t.addEventListener('mouseleave', free);
  t.addEventListener('focusin', hold);
  t.addEventListener('focusout', function (e) { if (!t.contains(e.relatedTarget)) free(); });
  t.querySelector('.toast-x').addEventListener('click', gone);
  var box = toastBox();
  box.appendChild(t);
  while (box.children.length > TOAST_MAX) box.firstChild.remove();
  run();
  return gone;
}
function hiddenToast(key) {
  var a = CARDS.filter(function (x) { return x.key === key; })[0];
  var col = a && BOARD_COLS.filter(function (c) { return c[0] === boardColumn(a); })[0];
  var name = a && a.num ? '#' + a.num : a ? svcName(a) + ' / ' + a.label : key;
  var t = el('div', 'toast', '<span class="toast-t">' + esc(name + ' moved to ' + (col ? col[1] : 'Closed') + ' \u00b7 hidden by the current filter') + '</span>' +
    '<span class="toast-acts"><button type="button" class="btn sec small toast-view">View card</button><button type="button" class="btn sec small toast-clear">Clear filter</button>' +
    '<button type="button" class="toast-x" aria-label="Dismiss" title="Dismiss">\u00d7</button></span>');
  var gone = holdToast(t);
  t.querySelector('.toast-view').addEventListener('click', function () {
    gone();
    if (CARD_VIEW === 'board' && a) { openDrawer(key); cardUrl(a, true); }
    else if (a && a.num) { openDrawerCard(a); cardUrl(a, true); }
    else if (a) { clearCardFilters(); setFilter('all'); OPENK[key] = 1; renderAnoms(); }
  });
  t.querySelector('.toast-clear').addEventListener('click', function () { gone(); clearCardFilters(); setFilter(a ? 'all' : 'closed'); });
  return t;
}
var RES_SUBMIT = {fixed: 'Resolve as fixed', handled: 'Resolve as no action needed', duplicate: 'Resolve as a duplicate'};
function actToast(text, label, cls, onClick) {
  var t = el('div', 'toast', '<span class="toast-t"></span><span class="toast-acts"><button type="button" class="btn sec small ' + cls + '">' + esc(tx(label)) + '</button>' +
    '<button type="button" class="toast-x" aria-label="Dismiss" title="Dismiss">\u00d7</button></span>');
  t.querySelector('.toast-t').textContent = text;
  var gone = holdToast(t), b = t.querySelector('.' + cls);
  b.addEventListener('click', function () { onClick(t, gone, b); });
  return t;
}
function toastName(a) { return a.num ? '#' + a.num : svcName(a) + ' / ' + a.label; }
function liveCard(key) { return CARDS.filter(function (x) { return x.key === key; })[0] || null; }
function offerUndo(a, to) {
  var col = BOARD_COLS.filter(function (c) { return c[0] === to; })[0];
  if (!a || !col || to === 'open') return null;
  var text = tipT('{0} moved to {1}', toastName(a), tx(col[1]));
  if (to !== 'muted') {
    return actToast(text, 'Open card', 'toast-open', function (t, gone) {
      gone();
      if (!liveCard(a.key)) return;
      if (CARD_VIEW === 'board') { openDrawer(a.key); cardUrl(liveCard(a.key), true); } else openDrawerCard(a);
    });
  }
  if (!window.__skopaxApi || boardColumn(a) === 'muted') return null;
  return actToast(text, 'Undo', 'toast-undo', function (t, gone, b) {
    var cur = liveCard(a.key);
    if (!cur || boardColumn(cur) !== 'muted') {
      gone();
      noticeToast(tipT('{0} changed since; nothing undone', toastName(a)));
      return;
    }
    var run = cardRun(a.key, function () { return window.__skopaxApi('POST', '/api/actions', {type: 'unmute', target: a.key, key: a.key, label: 'Unmute ' + svcName(a) + ' ' + a.label}); });
    if (!run) return;
    b.disabled = true;
    run.then(function () { gone(); }, function () {
      b.disabled = false;
      t.querySelector('.toast-t').textContent = tipT('Could not undo {0}; try again', toastName(a));
    });
  });
}
function clearCardFilters() {
  typeF = '';
  svcF = null;
  searchQ = '';
  searchBack = '';
  var box = document.getElementById('card-search');
  if (box) box.value = '';
}
function renderAnoms() {
  SHOWN_KEYS = null;
  paintAnoms();
  holdPaint();
  hideCheck();
}
function paintAnoms() {
  var root = document.getElementById('anoms'), panel = document.getElementById('panel-anoms');
  var keep = DRAWER && ((CARD_VIEW === 'board' && filter !== 'closed') || looseDrawer()) ? drawerNode(root) : null;
  [].slice.call(root.children).forEach(function (c) { if (c !== keep) c.remove(); });
  if (root.firstChild && !keep) root.textContent = '';
  if (keep && looseDrawer()) refreshDrawer(keep, drawerCard(DRAWER), root);
  if (panel) panel.classList.toggle('closed-on', filter === 'closed');
  renderQuick();
  if (filter === 'closed') {
    renderClosed(root);
    shownN = CLOSED.data ? CLOSED.data.total : 0;
    return;
  }
  markCardView();
  var groups = [], vf = viewFilter();
  function g(id, title, hint, k, list, empty) {
    if (typeF) {
      list = typed(list);
      if (!list.length && (id === 'open' || empty)) empty = 'No ' + (id === 'open' ? 'open ' : '') + typeName(typeF) + ' cards here' + (vf === 'open' ? ': All shows the stopped, muted and cleared ones too.' : '.');
    }
    if (searchQ) {
      list = searched(list);
      empty = null;
    }
    if (list.length || (!searchQ && id === 'open') || empty) groups.push({id: id, title: title, hint: hint, k: k, list: list, empty: empty});
  }
  if (vf === 'open' || vf === 'all') g('open', 'Open', 'critical first; a card that stopped firing or was investigated stays here until someone takes, resolves or mutes it, and its tags say which', mapGet(SEV, worst)[1], openAll());
  if (vf === 'progress' || vf === 'all') g('progress', TRI.progress[0], 'a ticket or hand-off is underway; pushes again only if it doubles or gets worse. A card with a Jira ticket stays until the ticket closes, one with free text drops off 24 hours after it cleared', TRI.progress[1], inprog);
  if (vf === 'taken' || vf === 'all') g('taken', 'Done', 'no action needed; pushes again only if it doubles or gets worse, and comes back under Open when it stops and fires again. Drops off 24 hours after it cleared or was resolved, whichever is later', 'k-good', taken);
  if (vf === 'muted' || vf === 'all') g('muted', 'Muted', 'no pushes while the mute lasts, open or already cleared; unmute to get them again', 'k-muted', muted);
  if (vf === 'cleared' || vf === 'all') g('cleared', 'Stopped firing \u00b7 no action needed', 'the signal went back to normal and nothing needs doing (info or muted); drops off 24 hours after it cleared', 'k-cleared', vf === 'all' ? cleared.filter(function (a) { return muted.indexOf(a) < 0; }) : cleared);
  if (filter === 'archived') g('archived', 'Archived', 'cards that are not firing (or are muted) and had no change for ' + archiveHours() + ' hours (Settings \u203a Cards & Tickets \u203a General, Archive after); they show nowhere else', 'k-cleared', ARCHIVED, 'Nothing archived.');
  if (filter === 'recurring') g('recurring', 'Recurring', 'cards that keep coming back with no Jira ticket on them, whatever their status: open a ticket with Create task, or Take one that exists', 'k-warn', recurringL, 'No recurring cards.');
  if (TRI[filter] && (filter === 'investigating' || filter === 'dived')) g(filter, TRI[filter][0], 'open, muted and cleared', TRI[filter][1], A.filter(function (a) { return a.triage === filter; }));
  if (filter === 'svc' && svcF) {
    var sc = svcCards(svcF);
    g('svc', svcF.svc + ' \u00b7 ' + sc.tier, 'the cards behind this service\u2019s status on Services: the open ones, or when none is open, the ones already stopped, done or muted', sc.k, sc.list, 'Nothing on ' + svcF.svc + ' any more: its cards cleared and dropped off.');
  }
  shownN = groups.reduce(function (n, gr) { return n + gr.list.length; }, 0);
  SHOWN_KEYS = {};
  groups.forEach(function (gr) { gr.list.forEach(function (x) { SHOWN_KEYS[x.key] = 1; }); });
  var found = document.getElementById('card-search-n');
  if (found) found.textContent = searchQ ? (shownN ? shownN + (shownN === 1 ? ' card' : ' cards') + ' found in every list' : 'No card matches') : '';
  if (CARD_VIEW === 'board') { renderBoard(root, groups); runDots(root); return; }
  groups.forEach(function (gr) {
    var sec = el('section', 'grp ' + gr.k);
    var hd = el('header', 'grp-h', '<h3>' + esc(gr.title) + '</h3><span class="count">' + gr.list.length + '</span>');
    if (gr.hint) hd.title = gr.hint;
    sec.appendChild(hd);
    if (!gr.list.length) sec.appendChild(el('div', 'card empty-card', '<span class="ok" aria-hidden="true">✓</span><span>' + esc(gr.empty || 'Nothing open.') + '</span>'));
    else sec.appendChild(listHead());
    var parts = !typeF && gr.list.length >= TYPE_SPLIT ? typeGroups(gr.list) : [];
    if (parts.length > 1) parts.forEach(function (p) { sec.appendChild(typeGroup(gr.id, p)); });
    else gr.list.forEach(function (a) { sec.appendChild(anomCard(a, CARDS.indexOf(a))); });
    root.appendChild(sec);
  });
}
var TYPE_SPLIT = 8, TYPE_FOLD_AT = 4, TFOLD_KEY = 'skopax-type-fold';
var TFOLD = (function () { try { return JSON.parse(load(TFOLD_KEY) || '{}') || {}; } catch (e) { return {}; } })();
function typeGroups(list) {
  var by = Object.create(null), order = [];
  list.forEach(function (a) {
    var t = typeOf(a);
    if (!by[t]) { by[t] = []; order.push(t); }
    by[t].push(a);
  });
  var rank = function (list) { return Math.min.apply(null, list.map(function (a) { return a.sev in SEV_ORD ? SEV_ORD[a.sev] : 4; })); };
  return order.map(function (t, i) { return {type: t, list: by[t], rank: rank(by[t]), i: i}; })
    .sort(function (x, y) { return x.rank - y.rank || x.i - y.i; });
}
function typeGroup(groupId, p) {
  var id = groupId + ':' + p.type, d = el('details', 'tgrp');
  d.dataset.fold = id;
  var crit = p.list.filter(function (a) { return a.sev === 'crit'; }).length, high = p.list.filter(function (a) { return a.sev === 'high'; }).length;
  d.appendChild(el('summary', 'tgrp-h chev', '<span class="tgrp-n">' + esc(typeName(p.type)) + '</span><span class="count">' + p.list.length + '</span>' +
    (crit ? '<span class="tag k-crit">' + crit + ' critical</span>' : '') + (high ? '<span class="tag k-high">' + high + ' high</span>' : '')));
  var body = el('div', 'tgrp-body');
  p.list.forEach(function (a) { body.appendChild(anomCard(a, CARDS.indexOf(a))); });
  d.appendChild(body);
  var kept = TFOLD[id], expanded = p.list.some(function (a) { return OPENK[a.key]; });
  d.open = expanded || (kept != null ? kept === 1 : p.list.length < TYPE_FOLD_AT);
  d.addEventListener('toggle', function () {
    TFOLD[id] = d.open ? 1 : 0;
    save(TFOLD_KEY, JSON.stringify(TFOLD));
  });
  return d;
}
(function () {
  var v = document.getElementById('card-view');
  if (v) v.addEventListener('click', function (e) { var b = e.target.closest('button[data-view]'); if (b) setCardView(b.dataset.view); });
})();
