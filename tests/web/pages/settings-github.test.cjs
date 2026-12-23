const {test}=require('node:test');
const assert=require('node:assert/strict');
const G=require('../../../app/web/pages/settings/settings-github.js');

test('rows name the account and its scopes, or say no one is logged in',()=>{
  assert.deepEqual(G.rows({host:'github.com',logged_in:true,user:'octo',scopes:'repo, workflow',token_source:'/home/u/.config/gh/hosts.yml',env_token:''}),
    [['Account','octo'],['Host','github.com'],['Scopes','repo, workflow'],['Token stored in','/home/u/.config/gh/hosts.yml']]);
  assert.deepEqual(G.rows({host:'github.com',logged_in:false,env_token:''}),[['Account','Not logged in'],['Host','github.com']]);
});

test('a token in the gateway environment is named and locks the buttons with a note',()=>{
  const s={host:'github.com',logged_in:true,user:'octo',scopes:'repo',token_source:'GH_TOKEN',env_token:'GH_TOKEN'};
  assert.deepEqual(G.rows(s).at(-1),['Token from',"GH_TOKEN in the gateway's environment"]);
  assert.match(G.envNote(s),/^GH_TOKEN is set in the gateway's environment, and it wins/);
  assert.equal(G.envNote({env_token:''}),'');
});

test('each login state has its note',()=>{
  assert.equal(G.loginNote({state:'idle'}),null);
  assert.equal(G.loginNote(undefined),null);
  assert.match(G.loginNote({state:'pending',expires_in:840}).text,/valid for 14 more min/);
  assert.equal(G.loginNote({state:'done'}).ok,true);
  for(const state of ['expired','denied','cancelled'])assert.equal(G.loginNote({state}).err,true);
  assert.equal(G.loginNote({state:'failed',error:'HTTP 502'}).text,'Login failed: HTTP 502');
});
