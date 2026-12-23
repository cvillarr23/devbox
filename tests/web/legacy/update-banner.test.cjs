const {test}=require('node:test');
const assert=require('node:assert/strict');
const U=require('../../../app/web/legacy/update-banner.js');

const summary=(extra={})=>({current:'0.3.0',available:true,kind:'docker',
  latest:{version:'0.3.1',notes:'## Fixes',url:'https://github.com/cvillarr23/devbox/releases/tag/v0.3.1',verified:true},
  instructions:{text:'The container cannot replace its own image.',commands:['docker compose pull && docker compose up -d'],
    work_profile:['curl …','docker compose pull && docker compose up -d'],checkout:['git checkout v0.3.1']},...extra});

test('no banner without an update',()=>{
  assert.equal(U.describe(null),null);
  assert.equal(U.describe(summary({available:false})),null);
});

test('a Docker install gets each way to pull the release',()=>{
  const d=U.describe(summary());
  assert.equal(d.title,'devbox v0.3.1 is available');
  assert.match(d.detail,/^This is v0\.3\.0\. The container/);
  assert.deepEqual(d.groups.map(g=>g.label),['','Work profile (Docker Desktop), from ~/devbox-work','From a checkout']);
  assert.equal(d.warning,'');
});

test('Kubernetes has nothing to run and an unsigned native release is flagged',()=>{
  assert.deepEqual(U.describe(summary({kind:'kubernetes',instructions:{text:'Managed by Argo CD',commands:[]}})).groups,[]);
  const native=summary({kind:'native',instructions:{text:'Update now',commands:['scripts/install-macos.sh --version 0.3.1']}});
  native.latest.verified=false;
  assert.match(U.describe(native).warning,/never installed automatically/);
});

test('only an https release link is kept',()=>{
  const s=summary();s.latest.url='javascript:alert(1)';
  assert.equal(U.describe(s).url,'');
});

// Just enough DOM for render(): elements with children, text and attributes.
function fakeRoot(stored={}) {
  const make=(tag)=>({tag,children:[],textContent:'',className:'',hidden:false,
    append(...c){this.children.push(...c);},replaceChildren(){this.children=[];}});
  return {document:{createElement:make},localStorage:{getItem:k=>stored[k]??null,setItem:(k,v)=>{stored[k]=v;}},make};
}
const texts=(e)=>[e.textContent,...e.children.flatMap(texts)].filter(Boolean);

test('render shows the title, commands and notes, and Later hides this version',()=>{
  const stored={};
  const root=fakeRoot(stored),box=root.make('section');
  Object.assign(globalThis,{document:root.document,localStorage:root.localStorage});
  U.render(box,U.describe(summary()));
  assert.equal(box.hidden,false);
  const all=texts(box);
  assert.ok(all.includes('devbox v0.3.1 is available')&&all.includes('Release notes')&&all.includes('## Fixes'));
  assert.ok(all.includes('docker compose pull && docker compose up -d'));
  const later=box.children[0].children.find(c=>c.textContent==='Later');
  later.onclick();
  assert.equal(JSON.parse(stored['devbox.update.dismissed']).version,'0.3.1');
  U.render(box,U.describe(summary()));
  assert.equal(box.hidden,true);
  U.render(box,null);
  assert.equal(box.hidden,true);
});

test('Later on a patch keeps that minor quiet for a week, not a new minor',()=>{
  const day=24*3600*1000,at=1e12,rec=JSON.stringify({version:'0.3.1',at});
  assert.equal(U.dismissedFor(rec,'0.3.1',at+30*day),true);
  assert.equal(U.dismissedFor(rec,'0.3.4',at+day),true);
  assert.equal(U.dismissedFor(rec,'0.3.4',at+8*day),false);
  assert.equal(U.dismissedFor(rec,'0.4.0',at+day),false);
  assert.equal(U.dismissedFor('0.3.1','0.3.1',at),true);  // a bare version, stored before the week
  assert.equal(U.dismissedFor('0.3.1','0.3.2',at),false);
  assert.equal(U.dismissedFor('','0.3.2',at),false);
});

test('a native install gets Update now instead of commands, and a failed update stays shown',()=>{
  const native=U.describe(summary({kind:'native',safe:{ok:false,reason:'pm is working'},
    instructions:{text:'Update now runs the installer',commands:['scripts/install-macos.sh --version 0.3.1']}}));
  assert.equal(native.canUpdate,true);
  assert.deepEqual(native.groups,[]);
  assert.equal(native.safe,'pm is working');
  const rolled=U.describe({available:false,last_result:{state:'rolled_back',from:'v0.3.0',to:'v0.3.1',error:'no /healthz'}});
  assert.match(rolled.result,/did not start, so devbox went back to v0\.3\.0: no \/healthz/);
  assert.equal(U.describe({available:false,last_result:{state:'ok',from:'v0.3.0',to:'v0.3.1'}}),null);
  assert.equal(U.describe(summary({running:true})).title,'Updating devbox…');
});

test('Update now asks again when busy, then forces',async()=>{
  const root=fakeRoot(),box=root.make('section'),posts=[];
  const answers=[[409,{error:'busy',reason:'pm is working'}],[202,{started:'0.3.1'}]];
  Object.assign(globalThis,{document:root.document,localStorage:root.localStorage,
    fetch:async(url,opts)=>{posts.push([url,JSON.parse(opts.body)]);const [status,body]=answers.shift();return {status,ok:status<300,json:async()=>body};}});
  U.render(box,U.describe(summary({kind:'native',instructions:{text:'x',commands:[]}})));
  const row=box.children.find(c=>c.className==='update-commands');
  const [now,status]=row.children;
  await now.onclick();
  assert.match(status.textContent,/^Not now: pm is working\./);
  await status.children[0].onclick();
  assert.deepEqual(posts,[['/api/updates/apply',{}],['/api/updates/apply',{force:true}]]);
  assert.match(status.textContent,/^Updating/);
});

test('Settings > Updates lists this release, the latest, helpers and the last update',()=>{
  const S=require('../../../app/web/pages/settings/settings-updates.js');
  const rows=S.rows({current:'0.3.0',kind:'native',latest:{version:'0.3.1'},checked_at:null,error:'GitHub answered 403',
    helpers:{mac:'0.2.10'},last_result:{to:'v0.3.0',state:'rolled_back'}});
  assert.deepEqual(rows,[['This devbox','v0.3.0 (native)'],['Latest release','v0.3.1'],['Last check','not yet (GitHub answered 403)'],
    ['Helper on mac','v0.2.10'],['Last update','v0.3.0: rolled back']]);
});
