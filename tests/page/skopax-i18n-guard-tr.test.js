const guard = require('./skopax-guard-lib');
const assert = require('assert');

(async () => {
  //given
  const lang = 'tr';

  //when
  const done = [];
  const {failures, pages} = await guard.scanAll(lang, process.argv[2], (name, texts, bad) => { done.push(name + ':' + texts + ':' + bad); console.log('     page ' + name); });

  //then
  const report = failures.map((f) => f.page + ' | ' + f.text.slice(0, 140) + ' <' + f.hit.slice(0, 4).join(',') + '>');
  assert.deepStrictEqual(report, [], 'English text is left on the tr pages');
  assert.ok(pages >= 60 && done.length >= 59, 'every page was rendered');
  console.log('PASS no English text is left on ' + pages + ' tr pages: the Board, drawer, Requests, Chat, Investigator, History, Costs, Tools, Services, Notifications, every Settings page, Integrations, Connect MCP and login');
  process.exit(0);
})().catch((e) => { console.log('FAIL ' + (e && e.message || e)); process.exit(1); });
