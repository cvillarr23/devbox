const {test}=require('node:test');
const assert=require('node:assert/strict');
const N=require('../web/needs.js');

const item=(session,id,extra={})=>({session,id,v:1,text:id,kind:'do',state:'open',...extra});

test('open items sharing a key are one row, in list order, closed items left out',()=>{
  const rows=N.rows([item('core','n1',{key:'bao:espn'}),item('ui','n1'),item('ui','n2',{key:'bao:espn'}),item('ui','n3',{state:'done'})]);
  assert.deepEqual(rows.map(r=>[r.id,r.items.length,r.sessions]),[['core/n1',2,['core','ui']],['ui/n1',1,['ui']]]);
});

test('a single session read is tagged with that session',()=>{
  const [row]=N.rows([{id:'n1',text:'a',state:'open'}],'worker');
  assert.equal(row.items[0].session,'worker');
  assert.equal(row.kind,'do');
});

test('decide rows come apart from do and check',()=>{
  const {decide,work}=N.sections(N.rows([item('a','n1',{kind:'decide'}),item('a','n2',{kind:'check'}),item('a','n3')]));
  assert.deepEqual(decide.map(r=>r.id),['a/n1']);
  assert.deepEqual(work.map(r=>r.id),['a/n2','a/n3']);
});

test('a tick sets the state of every item in the row, by owning session, without base_v',()=>{
  const [row]=N.rows([item('core','n1',{key:'k'}),item('ui','n4',{key:'k'})]);
  assert.deepEqual(N.stateOps(row.items,'done'),{
    core:[{op:'update',id:'n1',fields:{state:'done'}}],ui:[{op:'update',id:'n4',fields:{state:'done'}}]});
});

test('merging gives both rows one key: an existing one, else one made from the first item',()=>{
  const [a,b]=N.rows([item('core','n1'),item('ui','n2',{key:'bao:x'})]);
  assert.deepEqual(N.mergeOps(a,b),{key:'bao:x',ops:{core:[{op:'update',id:'n1',fields:{key:'bao:x'}}]}});
  const [c,d]=N.rows([item('core','n1'),item('ui','n2')]);
  assert.equal(N.mergeOps(c,d).key,'merge:core/n1');
  assert.equal(Object.keys(N.mergeOps(c,d).ops).length,2);
});

test('moves step over closed items and stop at the ends',()=>{
  const items=[item('s','n1'),item('s','n2',{state:'done'}),item('s','n3'),item('s','n4')];
  assert.deepEqual(N.moveOp(items,'n3',-1),{op:'move',id:'n3',before:'n1'});
  assert.deepEqual(N.moveOp(items,'n1',1),{op:'move',id:'n1',before:'n4'});
  assert.deepEqual(N.moveOp(items,'n3',1),{op:'move',id:'n3'});
  assert.equal(N.moveOp(items,'n1',-1),null);
  assert.equal(N.moveOp(items,'n4',1),null);
});

test('closed items newest first',()=>{
  const out=N.closed([item('s','n1',{state:'done',done_at:5}),item('s','n2',{state:'dismissed',done_at:9}),item('s','n3')]);
  assert.deepEqual(out.map(i=>i.id),['n2','n1']);
});

test('tree counts and revs cover the root and every descendant once',()=>{
  const nodes={pm:{needs_open:1,children:['a','b'],widget_revs:{needs:2}},a:{needs_open:2,children:['a1']},a1:{needs_open:3,children:['a']},b:{children:[]}};
  assert.equal(N.treeCount(nodes,'pm'),6);
  assert.equal(N.treeRevs(nodes,'pm'),'pm:2,a:0,a1:0,b:0');
  assert.equal(N.countText(2,5),'2 prompts · 5 items');
  assert.equal(N.countText(0,1),'1 item');
});

test('only http(s) links are kept',()=>{
  assert.equal(N.safeUrl('javascript:alert(1)'),'');
  assert.equal(N.safeUrl('https://x.test/a'),'https://x.test/a');
});
