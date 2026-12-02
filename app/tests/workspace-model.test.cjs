const {test}=require('node:test');
const assert=require('node:assert/strict');
const M=require('../web/workspace-model.js');

const node=(name,state,children=[],extra={})=>({name,state,children,prompts:[],unread:0,pr:null,...extra});
const snap=(nodes,rev=1)=>({rev,root:'pm',nodes:Object.fromEntries(nodes.map(n=>[n.name,n])),ended:[]});

test('a snapshot replaces the state and a patch replaces whole nodes',()=>{
  let s=M.reduce(null,'snapshot',snap([node('pm','idle',['a']),node('a','working')]));
  s=M.reduce(s,'patch',{rev:2,nodes:{a:node('a','waiting')}});
  assert.equal(s.nodes.a.state,'waiting');
  assert.equal(s.rev,2);
  assert.equal(M.reduce(s,'patch',{rev:1,nodes:{a:node('a','idle')}}),s,'an older patch is ignored');
});

test('a null patch removes the node and lists it as ended',()=>{
  let s=M.reduce(null,'snapshot',snap([node('pm','idle',['a']),node('a','done')]));
  s=M.reduce(s,'patch',{rev:2,nodes:{a:null}});
  assert.equal(s.nodes.a,undefined);
  assert.deepEqual(s.ended.map(n=>n.name),['a']);
});

test('rail rows hide grandchildren but still aggregate them',()=>{
  const s=snap([node('pm','idle',['a','b']),node('a','working',['a1','a2']),node('a1','waiting',[],{prompts:[{id:'0-1'}]}),
    node('a2','working'),node('b','done')]);
  const rows=M.railRows(s,new Set());
  assert.deepEqual(rows.map(r=>r.name),['a','b']);
  assert.equal(rows[0].descendants,2);
  assert.equal(rows[0].aggregate,'1 waiting, 1 working');
  assert.equal(rows[0].aggregateState,'waiting');
  assert.equal(M.promptCount(s.nodes,'pm'),1,'a collapsed prompt is still counted');
  const open=M.railRows(s,new Set(['a']));
  assert.deepEqual(open.map(r=>[r.name,r.depth]),[['a',0],['a1',1],['a2',1],['b',0]]);
});

test('a parent loop does not hang the rail or the aggregate',()=>{
  const s=snap([node('pm','idle',['a']),node('a','idle',['pm'])]);
  assert.deepEqual(M.railRows(s,new Set(['a'])).map(r=>r.name),['a']);
  assert.ok(M.aggregate(s.nodes,'pm'));
});

test('selection must be a child in the tree',()=>{
  const s=snap([node('pm','idle',['a']),node('a','idle')]);
  assert.ok(M.selectable(s,'a'));
  assert.ok(!M.selectable(s,'pm'));
  assert.ok(!M.selectable(s,'gone'));
});

test('the default PR label reads whatever the node holds',()=>{
  assert.equal(M.prLabel(null),null);
  assert.equal(M.prLabel({ref:'o/r#41',url:'https://github.com/o/r/pull/41',state:'OPEN'}).text,'#41 open');
  assert.equal(M.prLabel({ref:'o/r#41',url:'javascript:alert(1)',lifecycle:'merged'}).url,'');
});

test('cards: question, plan and permission models',()=>{
  const q=M.cardModel({type:'question',question:{questions:[{header:'H',question:'Which?',multiSelect:true,options:[{label:'A',description:'d'},{label:'B'}]}]}});
  assert.equal(q.questions[0].options[1].digit,2);
  assert.equal(q.questions[0].multi,true);
  const p=M.cardModel({type:'plan',plan:{text:'# T'},choices:[{id:'yes',label:'Approve'}]});
  assert.equal(p.plan,'# T');
  assert.equal(p.choices[0].digit,1);
  const c=M.cardModel({type:'permission',permission:{tool:'Bash',input:{command:'ls'}}});
  assert.equal(c.command,'ls');
  assert.equal(M.cardModel({type:'input',context:'x'.repeat(5000)}).context.length,2048);
});

test('markdown keeps no raw HTML and only http(s) links',()=>{
  const blocks=M.parseMarkdown('# Title\n\n<script>alert(1)</script> and **bold** `code`\n\n- one\n- [ok](https://e.com) [bad](javascript:alert(1))\n\n```\n<b>x</b>\n```');
  assert.equal(blocks[0].t,'h');
  const para=blocks[1].inline;
  assert.equal(para[0].t,'text');
  assert.match(para[0].text,/<script>/,'HTML stays text');
  assert.ok(para.some(i=>i.t==='strong'));
  const items=blocks[2].items;
  assert.equal(items[1][0].t,'link');
  assert.equal(items[1][0].href,'https://e.com');
  assert.ok(items[1].every(i=>i.t!=='link'||i.href.startsWith('https://')),'the javascript: link became text');
  assert.equal(blocks[3].t,'pre');
  assert.equal(blocks[3].text,'<b>x</b>');
});

test('scratch shells are not children: no rail row, no aggregate, no prompt count',()=>{
  const s=snap([node('pm','idle',['a','pm-sh1']),node('a','working'),node('pm-sh1','idle',[],{kind:'shell',prompts:[{id:'x'}]})]);
  assert.deepEqual(M.railRows(s,new Set()).map(r=>r.name),['a']);
  assert.equal(M.aggregateText(M.aggregate(s.nodes,'pm')),'1 working');
  assert.equal(M.promptCount(s.nodes,'pm'),0);
  assert.deepEqual(M.shells(s).map(n=>n.name),['pm-sh1']);
});

test('the newest page a child opened in the shared browser',()=>{
  assert.equal(M.lastRemoteOpen(snap([node('pm','idle',['a','b']),node('a','idle',[],{last_remote_open:5}),node('b','idle',[],{last_remote_open:9})])),9);
  assert.equal(M.lastRemoteOpen(snap([node('pm','idle')])),0);
});

test('the New child form sends only what was filled in and refuses what spawn refuses',()=>{
  assert.deepEqual(M.spawnBody('pm',{agent:'claude',prompt:'  '}),{parent:'pm',agent:'claude'});
  assert.deepEqual(M.spawnBody('pm',{name:' kid ',agent:'codex',model:'gpt-x',worktree:'feat/x',prompt:'go'}),
    {parent:'pm',name:'kid',agent:'codex',model:'gpt-x',worktree:'feat/x',prompt:'go'});
  assert.throws(()=>M.spawnBody('pm',{name:'bad name'}),/letters/);
  assert.throws(()=>M.spawnBody('pm',{agent:'codex',permission_mode:'plan'}),/claude/);
  assert.throws(()=>M.spawnBody('pm',{worktree:'a',cwd:'/b'}),/not both/);
  assert.equal(M.spawnBody('pm',{permission_mode:'plan'}).permission_mode,'plan');
});

test('Type here is offered unless another view holds the lease, and cards lock for everyone while it is held',()=>{
  const n=(extra)=>({name:'a',kind:'',connection:'connected',typing:false,...extra});
  assert.deepEqual(M.typing(n(),false),{canType:true,locked:false,note:''});
  const other=M.typing(n({typing:true}),false);
  assert.equal(other.canType,false);assert.equal(other.locked,true);assert.match(other.note,/another view/);
  const mine=M.typing(n({typing:true}),true);
  assert.equal(mine.canType,true);assert.equal(mine.locked,true);assert.match(mine.note,/You are typing/);
  assert.equal(M.typing(n({connection:'disconnected'}),false).canType,false);
  assert.equal(M.typing(n({kind:'shell'}),false).canType,false);
});
