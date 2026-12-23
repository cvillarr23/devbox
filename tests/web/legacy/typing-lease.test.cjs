const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const M=require('../../../app/web/legacy/workspace-model.js');
const {create}=require('../../../app/web/legacy/typing-lease.js');

const setup=()=>{
  const calls=[];
  const fetch=async(url,init)=>{calls.push({url,body:JSON.parse(init.body)});return {ok:true};};
  const leases=create({holder:'tab-1',via:'pm',model:M,fetch});
  return {calls,leases};
};

test('a key takes the lease on that session and a blur drops it',async()=>{
  const {calls,leases}=setup();
  await leases.event('pm','key');
  assert.equal(leases.holding('pm'),true);
  await leases.event('pm','blur');
  assert.equal(leases.holding('pm'),false);
  assert.deepEqual(calls.map(c=>c.url),['/api/sessions/pm/typing','/api/sessions/pm/typing/release']);
  assert.deepEqual(calls[0].body,{holder:'tab-1',via:'pm'});
});

test('one holder serves several sessions, each with its own lease',async()=>{
  const {calls,leases}=setup();
  await leases.event('pm','key');
  await leases.event('child','key');
  await leases.event('pm','blur');
  assert.equal(leases.holding('child'),true);
  leases.releaseAll();
  await new Promise(r=>setImmediate(r));
  assert.deepEqual(calls.map(c=>c.url.replace('/api/sessions/','')),['pm/typing','child/typing','pm/typing/release','child/typing/release','child/typing/release'],'released at once, and again behind any pending take');
  assert.equal(leases.holding('child'),false);
  await leases.event('child','key');
  assert.equal(calls.at(-1).url,'/api/sessions/child/typing','a restored page takes the lease again on its first key');
});

test('the lease reports when it starts and stops being held',async()=>{
  const {leases}=setup();
  const seen=[];
  leases.onChange=(s)=>seen.push(s+':'+leases.holding(s));
  await leases.event('pm','key');
  await leases.event('pm','key');
  await leases.event('pm','blur');
  assert.deepEqual(seen,['pm:true','pm:false']);
});

test('a failed take is released again',async()=>{
  const calls=[];
  const leases=create({holder:'h',model:M,fetch:async(url)=>{calls.push(url);return {ok:false};}});
  await leases.event('pm','key');
  await new Promise(r=>setImmediate(r));
  assert.equal(leases.holding('pm'),false);
  assert.equal(calls.at(-1),'/api/sessions/pm/typing/release');
});

test('the full session page wires its own terminal to the lease',()=>{
  assert.match(fs.readFileSync(path.join(__dirname,'../../../app/web/pages/view.html'),'utf8'),/typing-lease\.js/);
  const html=fs.readFileSync(path.join(__dirname,'../../../app/web/pages/view.js'),'utf8');
  assert.match(html,/leases\.watchFrame\(NAME, term\)/);
  assert.match(html,/pagehide.*leases\.releaseAll/);
  assert.match(html,/term, leases,/);  // the PM workspace shares the same holder
  assert.match(html,/via: NAME/);  // the take is audited on the PM's log too
});
