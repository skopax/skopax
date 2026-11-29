const guard = require('./skopax-guard-lib');
const kit = require('./skopax-guard-kit');
const assert = require('assert');

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const texts = (doc, sel, attr) => [...doc.querySelectorAll(sel)].map((e) => (attr ? e.getAttribute(attr) || '' : e.textContent).trim());

const CHECKS = [
  {hash: '#t=svcs', sel: '.svc', want: ['admin']},
  {hash: '#t=svcs', sel: '.ns', want: ['Operators \u00b7 Open']},
  {hash: '#c=101', sel: '.card-todo p', want: ['Open', 'Operators']},
  {hash: '#c=101', sel: '.sus li', want: ['Open']},
  {hash: '#t=reqs', sel: '.req-q', want: ['Open']},
  {hash: '#t=reqs', sel: '.req-q', attr: 'title', want: ['Open']},
  {hash: '#c=101', sel: '.biz-tag', want: ['Open'], built: true},
  {hash: '#c=101', sel: '.biz-tb', want: ['Open'], built: true},
  {hash: '#t=anoms', sel: '.fb-i .lbl', want: ['Open'], built: true, tagsMenu: true},
  {hash: '#c=101', sel: '.biz-tag', attr: 'title', startsWith: 'Open'},
  {hash: '#c=101', sel: '#cd-note p, .cd-details p[data-no-tx]', want: ['admin']},
  {hash: '#t=settings/cards-tags', sel: '.adm-n b', want: ['Open'], built: true},
  {hash: '#t=settings/access-people', sel: '.acc-name', want: ['Operators', 'Open']},
  {hash: '#t=settings/integrations', sel: '.int-tile .int-name', want: ['Open']},
];

(async () => {
  guard.setTemplate(process.argv[2]);
  for (const lang of ['de', 'tr']) {
    const {pack} = kit.packOf(lang);
    for (const c of CHECKS) {
      //given
      const t = await guard.boot({lang, pack, role: 'admin', hash: c.hash, variant: 'userdata'});
      await wait(200);

      //when
      const got = texts(t.doc, c.sel, c.attr);

      //then
      if (c.startsWith) assert.ok(got.some((g) => g.startsWith(c.startsWith)), lang + ' ' + c.sel + ' ' + c.attr + ' starts with ' + c.startsWith + ', got ' + JSON.stringify(got));
      if (c.built) assert.ok(got.includes(pack.Developer) && !got.includes('Developer'), lang + ' ' + c.hash + ' ' + c.sel + ' translates the built-in Developer tag, got ' + JSON.stringify(got));
      (c.want || []).forEach((w) => assert.ok(got.includes(w), lang + ' ' + c.hash + ' ' + c.sel + ' shows ' + JSON.stringify(w) + ' as it is, got ' + JSON.stringify(got)));
      t.close();
    }
  }
  console.log('PASS a service named admin, a card titled Open, a person named Operators and a built " \u00b7 " string stay unchanged in de and tr');
  process.exit(0);
})().catch((e) => { console.log('FAIL ' + (e && e.message || e)); process.exit(1); });
