const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const B=require('../web/pr-badge.js');

const pr=(lifecycle,extra={})=>({ref:'acme/billing#41',url:'https://github.com/acme/billing/pull/41',state:'OPEN',failed:[],lifecycle,...extra});

test('merged, draft, changes-requested and failing-check badges',()=>{
  assert.equal(B.describe(pr('merged',{state:'MERGED'})).text,'#41 merged');
  assert.equal(B.describe(pr('draft')).text,'#41 draft');
  assert.equal(B.describe(pr('changes_requested')).text,'#41 changes requested');
  const failing=B.describe(pr('checks_failed',{failed:['test','lint']}));
  assert.equal(failing.text,'#41 checks failed (2)');
  assert.equal(failing.tone,'bad');
  assert.match(failing.title,/failing: test, lint/);
});

test('unknown or missing PR gives no badge and a non-http url is dropped',()=>{
  assert.equal(B.describe(null),null);
  assert.equal(B.describe(pr('something_new')),null);
  assert.equal(B.describe(pr('ready',{url:'javascript:alert(1)'})).url,'');
});

test('every lifecycle the watcher can emit has a badge',()=>{
  const src=fs.readFileSync(path.join(__dirname,'..','devbox','messaging','pr_watcher.py'),'utf8');
  for(const s of ['draft','ready','checks_failed','changes_requested','approved','merge_ready','merged','closed']){
    assert.ok(src.includes('"'+s+'"'),s+' emitted by watcher');
    assert.ok(B.describe(pr(s)),s+' has a badge');
  }
});
