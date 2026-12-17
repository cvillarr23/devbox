const {test}=require('node:test');
const assert=require('node:assert/strict');
const U=require('../web/update-banner.js');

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
  assert.equal(stored['devbox.update.dismissed'],'0.3.1');
  U.render(box,U.describe(summary()));
  assert.equal(box.hidden,true);
  U.render(box,null);
  assert.equal(box.hidden,true);
});
