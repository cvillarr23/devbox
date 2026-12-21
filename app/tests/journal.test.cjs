const {test}=require('node:test');
const assert=require('node:assert/strict');
const J=require('../web/journal.js');

const agent={session:'ui-369',pane:'0',uid:'u1'};
const entry=(id,type,at,extra={})=>({id,type,at,v:1,added_by:agent,...extra});
const entries=[
  entry('j1','progress',100,{text:'Store done'}),
  entry('j2','fix',200,{text:'Item-level PATCH',problem:'Ticks raced the add',pr:'o/r#412'}),
  entry('j3','note',300,{text:'from the dashboard',added_by:{session:'user'}}),
  entry('j4','pr',400,{text:'Journal widget',pr:'o/r#413',state:'merged',added_by:{session:'auto'}}),
  entry('j5','command',500,{command:'node --test app/tests',output:'14 passing'}),
];

test('filter keeps the chosen types, newest first',()=>{
  assert.deepEqual(J.filter(entries).map(e=>e.id),['j5','j4','j3','j2','j1']);
  assert.deepEqual(J.filter(entries,{types:['fix','progress']}).map(e=>e.id),['j2','j1']);
});

test('the author filter tells agents, the user and devbox apart',()=>{
  assert.deepEqual(J.filter(entries,{author:'user'}).map(e=>e.id),['j3']);
  assert.deepEqual(J.filter(entries,{author:'auto'}).map(e=>e.id),['j4']);
  assert.deepEqual(J.filter(entries,{author:'agent'}).map(e=>e.id),['j5','j2','j1']);
  assert.deepEqual(entries.map(J.authorLabel),['ui-369:0','ui-369:0','you','devbox','ui-369:0']);
});

test('search matches every word across text, problem, command, PR and author',()=>{
  assert.deepEqual(J.filter(entries,{query:'raced patch'}).map(e=>e.id),['j2']);
  assert.deepEqual(J.filter(entries,{query:'node'}).map(e=>e.id),['j5']);
  assert.deepEqual(J.filter(entries,{query:'#413'}).map(e=>e.id),['j4']);
  assert.deepEqual(J.filter(entries,{query:'ui-369:0 store'}).map(e=>e.id),['j1']);
  assert.deepEqual(J.filter(entries,{query:'  '}).length,5);
});

test('chips offer the types present in list order, and keep a selected one with no entries',()=>{
  assert.deepEqual(J.chipTypes(entries),['note','command','pr','fix','progress']);
  assert.deepEqual(J.chipTypes([],['decision']),['decision']);
});

test('curated and subtree reads ask for the subtree, curated only its outcome types',()=>{
  assert.equal(J.scopePath('mine'),'/widgets/journal');
  assert.equal(J.scopePath('curated'),'/widgets/journal?scope=subtree&limit=300&type=decision,pr,release,fix,blocker,handoff');
  assert.equal(J.scopePath('subtree'),'/widgets/journal?scope=subtree&limit=300');
});

test('merge shows own entries once, untagged, with the descendants tagged, oldest first',()=>{
  const own=[entry('j1','note',100),entry('j3','decision',300)];
  const tree=[{...entry('j3','decision',300),session:'pm',depth:0},{...entry('j7','fix',200),session:'ui',depth:1}];
  assert.deepEqual(J.merge(own,tree).map(e=>[e.session,e.id]),[[null,'j1'],['ui','j7'],[null,'j3']]);
});

test('the tree signature follows each journal rev and leaves shells out',()=>{
  const nodes={pm:{children:['ui','sh'],widget_revs:{journal:3}},ui:{children:[],widget_revs:{journal:7}},sh:{kind:'shell',children:[]}};
  assert.equal(J.treeRevs(nodes,'pm'),'pm:3,ui:7');
  assert.equal(J.treeRevs(nodes,'gone'),'');
});

test('an old Agent log notes section becomes read-only progress entries, newest first',()=>{
  const now=new Date(2026,11,21,12,0).getTime()/1000;
  const notes='# Notes\n\n## Agent log\n- 12-21 09:41 Store ops landed\n- 12-31 23:00 Last year\nnot a log line\n\n## Scratch\n- 12-21 10:00 not in the log';
  const log=J.legacyAgentLog(notes,now);
  assert.deepEqual(log.map(e=>[e.type,e.text,e.legacy]),[['progress','Last year',true],['progress','Store ops landed',true]]);
  assert.equal(new Date(log[0].at*1000).getFullYear(),2025);
  assert.equal(new Date(log[1].at*1000).getHours(),9);
  assert.equal(J.authorLabel(log[0]),'notes');
  assert.deepEqual(J.legacyAgentLog('## Notes\n- 12-21 09:41 x',now),[]);
});

test('a fix headline reads problem → fix; a PR without text falls back to its number',()=>{
  assert.equal(J.headline(entries[1]),'Ticks raced the add → Item-level PATCH');
  assert.equal(J.headline(entry('j9','pr',1,{pr:'o/r#7'})),'#7');
  assert.equal(J.headline(entry('j9','note',1,{text:'\n\nfirst\nsecond'})),'first');
  assert.equal(J.prNumber('cvillarr23/devbox#412'),'#412');
  assert.equal(J.headline(entry('j9','decision',1,{text:'Edits are **append-only**; see [the spike](https://x.dev) and `a.js`'})),
    'Edits are append-only; see the spike and a.js');
});

test('the add form puts a URL in link and a command in command; a non-http link stays text',()=>{
  assert.deepEqual(J.addFields('link',' https://x.dev '),{type:'link',link:'https://x.dev'});
  assert.deepEqual(J.addFields('link','javascript:alert(1)'),{type:'link',text:'javascript:alert(1)'});
  assert.deepEqual(J.addFields('command','make test'),{type:'command',command:'make test'});
  assert.deepEqual(J.addFields('decision','Use A'),{type:'decision',text:'Use A'});
  assert.equal(J.safeUrl('javascript:alert(1)'),'');
});

test('times show HH:MM today and MM-DD before',()=>{
  const now=new Date(2026,11,21,12,0).getTime()/1000;
  assert.equal(J.when(new Date(2026,11,21,9,5).getTime()/1000,now),'09:05');
  assert.equal(J.when(new Date(2026,11,20,9,5).getTime()/1000,now),'12-20');
  assert.equal(J.when(undefined,now),'');
});

test('the curated and agent type lists match the store',()=>{
  assert.deepEqual(J.CURATED,['decision','pr','release','fix','blocker','handoff']);
  assert.deepEqual(J.AGENT,['plan','progress','blocker','question','handoff']);
});
