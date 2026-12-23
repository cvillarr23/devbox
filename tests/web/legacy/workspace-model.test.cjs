const {test}=require('node:test');
const assert=require('node:assert/strict');
const M=require('../../../app/web/legacy/workspace-model.js');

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

test('prompt cards pause only while someone else types, and the chip says who',()=>{
  const n=(by)=>({name:'a',typing:by.length>0,typing_by:by});
  assert.deepEqual(M.typing(n([]),'me',false),{mine:false,locked:false,chip:'',note:''});
  const mine=M.typing(n([]),'me',true);  // this tab's own lease shows before the tree carries it
  assert.equal(mine.mine,true);assert.equal(mine.locked,false);assert.equal(mine.chip,'⌨ typing');
  assert.equal(M.typing(n(['me']),'me',false).chip,'');  // released here: the tree catches up later
  const other=M.typing(n(['them']),'me',false);
  assert.equal(other.locked,true);assert.equal(other.chip,'⌨ typing elsewhere');assert.match(other.note,/another view/);
  const both=M.typing(n(['me','them']),'me',true);
  assert.equal(both.mine,true);assert.equal(both.locked,true);assert.equal(both.chip,'⌨ typing');
  assert.equal(M.typing(undefined,'me',false).locked,false);
});

test('the typing lease: a key takes it, keys renew it at most every 5 s, 10 s idle or a blur drop it',()=>{
  const L=M.typingLease;
  let r=L(undefined,'tick',0);
  assert.deepEqual([r.send,r.wakeAt],[null,null]);  // focus or a tick alone never takes it
  r=L(undefined,'key',1000);
  assert.deepEqual([r.send,r.wakeAt],['take',11000]);
  r=L(r.state,'key',3000);
  assert.deepEqual([r.send,r.wakeAt],[null,13000]);  // within the renew window: no request
  r=L(r.state,'key',6000);
  assert.deepEqual([r.send,r.wakeAt],['take',16000]);  // 5 s since the last send: renewed
  r=L(r.state,'tick',15999);
  assert.deepEqual([r.send,r.wakeAt],[null,16000]);
  r=L(r.state,'tick',16000);
  assert.deepEqual([r.send,r.wakeAt,r.state.holding],['release',null,false]);
  r=L(r.state,'tick',17000);
  assert.equal(r.send,null);  // released once
  r=L(r.state,'key',20000);
  assert.equal(r.send,'take');  // the next key takes it again at once
  const blur=L(r.state,'blur',21000);
  assert.deepEqual([blur.send,blur.state.holding],['release',false]);
  assert.equal(L(blur.state,'blur',22000).send,null);
  const failed=L(r.state,'failed',20100);
  assert.deepEqual([failed.send,failed.state.holding],['release',false]);  // it may have landed anyway
  assert.equal(L(failed.state,'key',20200).send,'take');  // a failed take is retried on the next key
  assert.ok(M.TYPING_RENEW+M.TYPING_IDLE<=15000);  // the server's lease (TYPING_LEASE) outlives an idle renewal
});

test('confirmation tiers follow the design table',()=>{
  const perm={type:'permission',permission:{suggestions:[{type:'addRules',rules:[{toolName:'Bash',ruleContent:'npm install:*'}],destination:'localSettings'}]}};
  assert.equal(M.confirmTier(perm,'yes').confirm,null);
  assert.equal(M.confirmTier(perm,'no').confirm,null);
  assert.match(M.confirmTier(perm,'always').confirm,/Bash `npm install:\*`/);
  assert.equal(M.confirmTier(perm,'no_note').needsText,true);
  const plan={type:'plan'};
  const manual=M.confirmTier(plan,'yes_manual'),auto=M.confirmTier(plan,'yes_auto');
  assert.ok(manual.needsScrollEnd&&manual.confirm&&!manual.second);
  assert.ok(auto.needsScrollEnd&&auto.confirm&&auto.second);
  assert.deepEqual([M.confirmTier(plan,'feedback').needsText,M.confirmTier(plan,'feedback').needsScrollEnd],[true,false]);
  assert.match(M.confirmTier({type:'trust',trust:{path:'/work/x'}},'trust').confirm,/\/work\/x/);
  assert.equal(M.confirmTier({type:'trust'},'exit').confirm,null);
});

test('answer bodies: one call carries every question',()=>{
  const qs=[{question:'Fruit?',multi:true},{question:'Size?',multi:false}];
  assert.deepEqual(M.questionBody(qs,[['a','b'],{text:'medium'}]),{answers:{'Fruit?':['a','b'],'Size?':{text:'medium'}}});
  assert.deepEqual(M.answerBody({type:'permission'},'yes'),{choice:'yes'});
  assert.deepEqual(M.answerBody({type:'plan'},'feedback','change x'),{choice:'feedback',text:'change x'});
  assert.deepEqual(M.answerBody({type:'input'},null,'hi'),{text:'hi'});
});

test('answer outcomes: stale swaps the prompt, busy names the cause',()=>{
  assert.equal(M.answerOutcome(200,{}).kind,'done');
  const cur={id:'0-2'};
  const st=M.answerOutcome(409,{error:'stale',prompt:cur});
  assert.equal(st.kind,'stale');assert.equal(st.prompt,cur);
  assert.match(M.answerOutcome(423,{reason:'answering'}).message,/another tab/i);
  assert.match(M.answerOutcome(423,{reason:'user typing'}).message,/typing/i);
  assert.equal(M.answerOutcome(503,{}).kind,'offline');
  assert.equal(M.answerOutcome(501,{}).kind,'old');
  assert.equal(M.answerOutcome(403,{}).message,'Could not send the answer (HTTP 403).');  // a plain-text refusal
  assert.equal(M.answerOutcome(500,{error:'boom'}).message,'boom');
});

test('a plan counts as scrolled only when laid out',()=>{
  assert.equal(M.atScrollEnd({connected:true,clientHeight:0,scrollTop:0,scrollHeight:0}),false);
  assert.equal(M.atScrollEnd({connected:false,clientHeight:100,scrollTop:0,scrollHeight:100}),false);
  assert.equal(M.atScrollEnd({connected:true,clientHeight:100,scrollTop:0,scrollHeight:300}),false);
  assert.equal(M.atScrollEnd({connected:true,clientHeight:100,scrollTop:200,scrollHeight:300}),true);
});

test('a stale answer that names a screen mismatch says so',()=>{
  assert.match(M.answerOutcome(409,{reason:"'Yes, and' is not on screen",prompt:{id:'0-5'}}).message,/screen didn.t match.*Yes, and/);
  assert.match(M.answerOutcome(409,{reason:'prompt changed',prompt:null}).message,/prompt changed/);
});

test('message threads list the PM first, then unread children',()=>{
  const s=snap([node('pm','idle',['a','b']),node('a','idle',[],{title:'alpha'}),node('b','idle',[],{title:'beta',unread:2})]);
  assert.deepEqual(M.messageThreads(s).map(t=>[t.name,t.unread]),[['pm',0],['b',2],['a',0]]);
});

test('message bodies target the PM, a child or all children, and thread rows label the user',()=>{
  assert.deepEqual(M.messageBody('pm','pm','update','hi',''),{to:'pm',kind:'update',body:'hi'});
  assert.deepEqual(M.messageBody('children','pm','review','x','urgent'),{to:'children',kind:'review',body:'x',urgency:'urgent'});
  const rows=M.threadRows([{from:{session:'user'},kind:'update',at:1,read_at:null,body:'a'},{from:{session:'pm'},kind:'question',at:2,read_at:3,body:'b'}],'pm');
  assert.deepEqual(rows.map(r=>[r.label,r.read]),[['You','unread'],['PM','read']]);
});

test('terminalHref opens the mobile client on a phone and links back to the PM', () => {
  assert.equal(M.terminalHref('billing-api', 'pm-x', true), '/view/billing-api?display=mobile&from=pm-x');
  assert.equal(M.terminalHref('a b', 'pm', false), '/view/a%20b?from=pm');
});

test('activeTab maps the workspace mode onto the bottom tabs', () => {
  assert.equal(M.activeTab('prompts', false), 'prompts');
  assert.equal(M.activeTab('pm', false), 'terminal');
  assert.equal(M.activeTab('child', false), 'children');
  assert.equal(M.activeTab('board', false), 'board');
  assert.equal(M.activeTab('prompts', true), 'children');
});

test('workItemLabel reads only the generic fields',()=>{
  assert.equal(M.workItemLabel(null),null);
  const l=M.workItemLabel({provider:'fake',key:'o/r#12',title:'Fix',state:'open',url:'javascript:x'});
  assert.equal(l.text,'#12 Fix');assert.equal(l.url,'');
  assert.equal(M.workItemLabel({provider:'jira',key:'ABC-1',url:'https://j/ABC-1'}).text,'ABC-1');
});

test('the frame cache keeps the most recently viewed children up to the cap',()=>{
  let r=M.frameTouch([],'a',2);
  r=M.frameTouch(r.order,'b',2);
  assert.deepEqual(r,{order:['a','b'],evicted:[]});
  r=M.frameTouch(r.order,'a',2);
  assert.deepEqual(r.order,['b','a'],'a re-viewed child moves to the end');
  r=M.frameTouch(r.order,'c',2);
  assert.deepEqual(r,{order:['a','c'],evicted:['b']});
  assert.equal(M.FRAME_CAP,8);
});

test('frames of ended, disconnected and shell children are dropped',()=>{
  const s=snap([node('pm','idle',['a','b','sh']),node('a','working',[],{connection:'connected'}),
    node('b','idle',[],{connection:'disconnected'}),node('sh','idle',[],{kind:'shell',connection:'connected'})]);
  assert.deepEqual(M.framePrune(['gone','a','b'],s),{order:['a'],evicted:['gone','b']});
  assert.ok(M.frameKeep(s,'a'));
  assert.ok(!M.frameKeep(s,'sh'));
  assert.ok(!M.frameKeep(s,'pm'),'the PM has its own terminal');
});

test('prewarm loads the PM\'s connected children in rail order within the cap',()=>{
  const c={connection:'connected'};
  const s=snap([node('pm','idle',['a','b','c','d','sh']),node('a','working',['a1'],c),node('a1','idle',[],c),node('b','idle',[],c),
    node('c','idle',[],{connection:'disconnected'}),node('d','idle',[],c),node('sh','idle',[],{kind:'shell',connection:'connected'})]);
  assert.deepEqual(M.framePrewarm(s,['b']),['a','d'],'grandchildren, shells and disconnected children are skipped');
  assert.deepEqual(M.framePrewarm(s,['b'],2),['a']);
  assert.deepEqual(M.framePrewarm(s,['b','x'],2),[]);
});

test('only the selected, shown frame is visible, and it is live',()=>{
  const v=(name,o)=>M.frameView(name,{selected:'a',shown:true,...o});
  assert.equal(v('a'),'live');
  assert.equal(v('b'),'hidden');
  assert.equal(v('a',{shown:false}),'hidden');
});

test('the frame slot height follows the pane, not what sits above it',()=>{
  assert.equal(M.frameSlotHeight(800),M.frameSlotHeight(800));
  assert.equal(M.frameSlotHeight(800,100),700);
  assert.equal(M.frameSlotHeight(50),192);
  assert.equal(M.frameSlotHeight(undefined),192);
});

test('the slot reserve covers the chrome above the terminal, grows only, and restarts with the pane height',()=>{
  // Header 130 + frame note 38 = 168 above the slot, plus 40 of cards that scroll instead, plus 8 padding.
  let r = M.slotReserve(800, 208, 40, 8, null);
  assert.deepEqual(r, {height:800, reserve:176});
  assert.equal(M.frameSlotHeight(800, r.reserve), 624);  // the whole terminal fits: 176 + 624 = 800
  r = M.slotReserve(800, 150, 0, 8, r);                  // a shorter header on the next child: no refit
  assert.equal(r.reserve, 176);
  r = M.slotReserve(800, 260, 0, 8, r);                  // a taller one grows it
  assert.equal(r.reserve, 268);
  r = M.slotReserve(700, 150, 0, 8, r);                  // a new pane height starts over
  assert.deepEqual(r, {height:700, reserve:158});
  assert.equal(M.slotReserve(800, 10, 0, 0, null).reserve, 96);  // never below the old fixed reserve
  assert.equal(M.slotReserve(800, 100.2, 0, 0, null).reserve, 101);
});

test('maximized, the host fills its parent and the mode decides when it holds',()=>{
  assert.deepEqual(M.maxHostBox({width:1200,height:700}),{left:0,top:0,width:1200,height:700});
  assert.deepEqual(M.maxHostBox({width:-5,height:undefined}),{left:0,top:0,width:0,height:0});
  assert.deepEqual(M.maxHostBox(null),{left:0,top:0,width:0,height:0});
  const child={kind:'session'};
  assert.equal(M.maxActive(true,'child',child,false),true);
  assert.equal(M.maxActive(false,'child',child,false),false);
  assert.equal(M.maxActive(true,'messages',child,false),false,'leaving child mode un-maximizes');
  assert.equal(M.maxActive(true,'child',child,true),false,'not on a phone');
  assert.equal(M.maxActive(true,'child',{kind:'shell'},false),false,'a shell has no frame');
  assert.equal(M.maxActive(true,'child',undefined,false),false);
});

test('prompt cards: auto follows the client mode, on and off force it',()=>{
  assert.equal(M.cardsEnabled('auto','desktop'),false);
  assert.equal(M.cardsEnabled('auto','mobile'),true);
  assert.equal(M.cardsEnabled('on','desktop'),true);
  assert.equal(M.cardsEnabled('off','mobile'),false);
});
test('prompt cards: an unknown or missing preference behaves as auto',()=>{
  assert.equal(M.cardsEnabled(undefined,'mobile'),true);
  assert.equal(M.cardsEnabled('bogus','desktop'),false);
  assert.equal(M.cardsEnabled('auto',undefined),false);
});

test('markdown: HTML and unsafe links in headings, tables and tasks stay text',()=>{
  const b=M.parseMarkdown('## <img src=x onerror=1>\n\n- [ ] [bad](javascript:1) <b>x</b>\n\n| <i>h</i> | [ok](http://e.com) |\n|:--|--:|\n| [bad](data:x) | `c` |');
  assert.match(b[0].inline[0].text,/<img/);
  assert.equal(b[1].items[0][0].t,'text');
  assert.ok(b[1].items[0].every(i=>i.t!=='link'));
  assert.equal(b[2].t,'table');
  assert.match(b[2].head[0][0].text,/<i>/);
  assert.equal(b[2].head[1][0].href,'http://e.com');
  assert.ok(b[2].rows[0][0].every(i=>i.t!=='link'));
  assert.equal(b[2].rows[0][1][0].t,'code');
});

test('markdown: task lists, plain lists, rules and a pipe without a rule row',()=>{
  const b=M.parseMarkdown('- [ ] a\n- [x] b\n- [X] c\n- plain\n- [] not a task\n\n---\n\na | b\nno table');
  const l=b[0];
  assert.deepEqual(l.tasks.map(t=>t&&t.checked),[false,true,true,null,null]);
  assert.deepEqual(l.tasks[1],{checked:true,line:1,label:'b'});
  assert.equal(b[1].t,'hr');
  assert.equal(b[2].t,'p');
});

test('markdown: code blocks keep their text and ordered lists stay ordered',()=>{
  const b=M.parseMarkdown('1. one\n2) two\n\n```sh\necho "<hi>" # `x`\n  indented\n```\n```\nunclosed');
  assert.equal(b[0].ordered,true);
  assert.equal(b[0].items.length,2);
  assert.equal(b[1].text,'echo "<hi>" # `x`\n  indented');
  assert.equal(b[2].text,'unclosed');
});

test('ticking a box changes only that line, and survives an appended or moved file',()=>{
  const src='# N\n- [ ] one\n- [ ] two\n';
  assert.equal(M.setTask(src,2,'two',true),'# N\n- [ ] one\n- [x] two\n');
  assert.equal(M.setTask('- [x] a\r\n- [ ] b\r\n',1,'b',true),'- [x] a\r\n- [x] b\r\n');
  assert.equal(M.setTask(src,1,'one',false),src,'unticking an unticked box is a no-op');
  const raced=src+'- [ ] agent line\nnotes from an agent\n';
  assert.equal(M.setTask(raced,2,'two',true),'# N\n- [ ] one\n- [x] two\n- [ ] agent line\nnotes from an agent\n');
  const moved='agent note\n\n'+src;
  assert.equal(M.setTask(moved,2,'two',true),'agent note\n\n# N\n- [ ] one\n- [x] two\n');
  assert.equal(M.setTask('# N\n- [ ] one\n',2,'two',true),null,'a task an agent removed is not recreated');
});

test('a task-looking line in a code block is not ticked in its place',()=>{
  const src='- [ ] one\n```\n- [ ] two\n```\n';
  assert.equal(M.setTask(src,0,'two',true),null,'only the example is left, so the task is gone');
  assert.equal(M.setTask('- [ ] two\n```\n- [ ] two\n```\n',3,'two',true),'- [x] two\n```\n- [ ] two\n```\n');
});

test('prList gives every PR of a node, falling back to its one pr',()=>{
  const a={ref:'acme/web#1'},b={ref:'acme/api#2'};
  assert.deepEqual(M.prList({prs:[a,b],pr:a}),[a,b]);
  assert.deepEqual(M.prList({pr:a}),[a]);
  assert.deepEqual(M.prList({prs:[],pr:null}),[]);
  assert.deepEqual(M.prList(null),[]);
});

test('an answer to a replacement prompt keeps its state under the replacement, not the first card',()=>{
  const keyFor=(p)=>'kid/'+p.id;
  const p3={id:'p3'};
  // answered p2 (shown on p1's card): it was sent, and that belongs to p2
  const done=M.afterAnswer({kind:'done',message:''},'kid/p1','kid/p2',keyFor);
  assert.deepEqual([done.statusKey,done.status,done.redirect,done.gone],['kid/p2',{sent:true},null,false]);
  // p2 was itself stale: the error belongs to p3, p1's card now shows p3, and p2's draft is dropped
  const stale=M.afterAnswer({kind:'stale',message:'changed',prompt:p3},'kid/p1','kid/p2',keyFor);
  assert.deepEqual([stale.statusKey,stale.status,stale.redirect,stale.dropDraft],['kid/p3',{error:'changed'},p3,'kid/p2']);
  // nothing asked now: the card goes
  const none=M.afterAnswer({kind:'stale',message:'changed',prompt:null},'kid/p1','kid/p2',keyFor);
  assert.equal(none.gone,true);
  assert.equal(M.afterAnswer({kind:'error',message:'x'},'kid/p1','kid/p2',keyFor).statusKey,'kid/p2');
});
