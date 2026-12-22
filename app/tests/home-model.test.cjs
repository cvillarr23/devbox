const {test}=require('node:test');
const assert=require('node:assert/strict');
const M=require('../web/home-model.js');
global.devboxCards=require('../web/session-cards.js');

const NOW=Date.parse('2026-01-01T12:00:00Z');
const entry=(extra={})=>({name:'ui-1',title:'Fix the filter',status:'working',last_activity_at:NOW/1000-300,needs_open:0,pr_list:[],todo:{done:0,total:0},blockers:0,...extra});

test('a session becomes the card props: title, work item, todo, age and PRs',()=>{
  const c=M.cardSession(entry({
    todo:{done:2,total:5},blockers:1,
    work_item_shown:{provider:'github',key:'acme/web#12',url:'https://github.com/acme/web/issues/12'},
    pr_list:[{ref:'acme/web#40',lifecycle:'checks_failed',url:'https://github.com/acme/web/pull/40'}]}),[],NOW);
  assert.deepEqual(c.todo,[2,5]);
  assert.equal(c.blocked,true);
  assert.equal(c.age,'5m');
  assert.deepEqual(c.wi,{kind:'github',ref:'#12',url:'https://github.com/acme/web/issues/12'});
  assert.deepEqual(c.prs,[{repo:'acme/web',n:40,state:'open',checks:'fail',url:'https://github.com/acme/web/pull/40'}]);
});

test('PR lifecycle maps to a state and a checks result; a bad ref or url is dropped',()=>{
  const pr=(lifecycle,extra)=>M.cardPr({ref:'acme/api#7',lifecycle,...extra});
  assert.equal(pr('draft').state,'draft');
  assert.equal(pr('merged').state,'merged');
  assert.equal(pr('closed').state,'closed');
  assert.equal(pr('merge_ready').checks,'pass');
  assert.equal(pr('ready').checks,'pending');
  assert.equal(pr('closed').checks,undefined);
  assert.equal(pr('ready',{url:'javascript:alert(1)'}).url,undefined);
  assert.equal(M.cardPr({ref:'not a ref',lifecycle:'ready'}),null);
});

test('a Jira item keeps its key; no key means no work item',()=>{
  assert.equal(M.cardWorkItem({provider:'jira',key:'JIRA-214'}).kind,'jira');
  assert.equal(M.cardWorkItem({provider:'jira',key:'JIRA-214'}).ref,'JIRA-214');
  assert.equal(M.cardWorkItem(null),undefined);
});

test('needs counts the session and everything below it',()=>{
  const all=[entry({name:'pm',needs_open:1}),entry({name:'kid',parent:'pm',needs_open:2})];
  assert.equal(M.cardSession(all[0],all,NOW).needs,3);
  assert.equal(M.cardSession(entry({name:'solo'}),[],NOW).needs,undefined);
});

test('hostile text stays text: the model passes it through unparsed',()=>{
  const evil='<img src=x onerror=alert(1)>';
  assert.equal(M.cardSession(entry({title:evil}),[],NOW).title,evil);
});

test('buckets put what needs the user first and drop empty groups',()=>{
  const groups=M.buckets([entry({name:'a',status:'idle'}),entry({name:'b',status:'working'}),entry({name:'c',status:'idle',needs_open:1})]);
  assert.deepEqual(groups.map(([t,items])=>[t,items.map(s=>s.name)]),[['Needs you',['c']],['Working',['b']],['Idle and done',['a']]]);
  assert.deepEqual(M.buckets([entry({status:'idle'})]).map(g=>g[0]),['Idle and done']);
});

test('the filter matches title, name, work item and repository',()=>{
  const s=entry({work_item_shown:{key:'JIRA-214'},repositories:[{name:'acme/web'}]});
  for(const q of ['filter','ui-1','jira-214','acme/web',''])assert.ok(M.matches(s,q),q);
  assert.ok(!M.matches(s,'nothing'));
});

test('age is short and never negative',()=>{
  assert.equal(M.age(NOW/1000+60,NOW),'now');
  assert.equal(M.age(NOW/1000-7200,NOW),'2h');
  assert.equal(M.age(NOW/1000-86400*3,NOW),'3d');
  assert.equal(M.age(null,NOW),undefined);
});
