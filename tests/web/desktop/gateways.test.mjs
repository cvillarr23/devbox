// The desktop app's gateway texts and dialogs. The Rust core has its own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/gateways/${name}`, import.meta.url).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const model = await load('gateways-model.js');
const {AddGatewayView} = await load('add-gateway.js');
const {GatewayList, menuItems} = await load('gateway-list.js');

const gateway = (changes) => ({
  id: 'one',
  label: 'Work',
  address: 'https://devbox.example.com/',
  auth: 'token',
  insecure: false,
  remembered: true,
  status: {kind: 'connected'},
  version: '0.32.92',
  canAct: true,
  needsUpdate: null,
  sessions: 2,
  ...changes,
});
const list = (gateways, problem = null) =>
  render(html`
    <${GatewayList} overview=${{gateways, problem}} onOpen=${() => {}} />
  `);
const dialog = (props) =>
  render(html`
    <${AddGatewayView} address="devbox.example.com" label="" token="" found=${null} problem="" ...${props} />
  `);
const found = (signIn, insecure = false) => ({address: 'https://devbox.example.com/', signIn, insecure});

test('every problem of the core has its own sentence', () => {
  const text = (problem) => model.problemText(problem);
  assert.match(text({kind: 'unauthorized'}), /^Unauthorized/);
  assert.match(text({kind: 'not-a-gateway'}), /no devbox gateway/);
  assert.match(text({kind: 'redirected', host: 'sso.example.com'}), /login page on sso\.example\.com/);
  assert.match(text({kind: 'too-old', needs: '0.32.89'}), /0\.32\.89 or later/);
  assert.match(text({kind: 'already-added', label: 'Work'}), /as Work/);
  assert.match(text('invalid args'), /invalid args/);
  assert.match(text(new Error('no core')), /no core/);
});

test('each status has a text, and only a refused token asks to sign in', () => {
  const status = (status, changes) => model.statusOf(gateway({status, ...changes}));
  assert.equal(status({kind: 'connected'}).text, 'Connected · 2 sessions');
  assert.equal(status({kind: 'connected'}, {sessions: 1}).text, 'Connected · 1 session');
  assert.equal(status({kind: 'reconnecting'}).text, 'Reconnecting');
  const offline = status({kind: 'offline', since: 1766000000, problem: {kind: 'network', reason: 'refused'}});
  assert.match(offline.text, /^Offline since .*\d/);
  assert.match(offline.detail, /refused/);
  assert.match(status({kind: 'too-old', needs: '0.32.89'}).detail, /0\.32\.89/);
  for (const why of [{kind: 'unauthorized'}, {kind: 'no-token'}, {kind: 'keychain', reason: 'denied'}]) {
    const again = status({kind: 'sign-in-again', why});
    assert.equal(again.text, 'Sign in again');
    assert.ok(again.canSignIn && again.detail);
  }
  const proxy = status({kind: 'sign-in-again', why: {kind: 'unauthorized'}}, {auth: 'proxy'});
  assert.ok(!proxy.canSignIn);
});

test('a gateway that works has notices only for what it lacks', () => {
  assert.deepEqual(model.noticesOf(gateway()), []);
  assert.match(model.noticesOf(gateway({insecure: true}))[0], /unencrypted/);
  assert.match(model.noticesOf(gateway({remembered: false}))[0], /until you quit/);
  assert.match(model.noticesOf(gateway({canAct: false}))[0], /can’t answer them: .*Cloudflare Access/);
  assert.match(model.noticesOf(gateway({needsUpdate: '0.32.89'}))[0], /0\.32\.89/);
});

test('only macOS is said to ask again after an update', () => {
  assert.match(model.keychainHint('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'), /Always Allow/);
  assert.doesNotMatch(model.keychainHint('Mozilla/5.0 (X11; Linux x86_64)'), /Always Allow/);
});

test('the dialog asks for the address first, then for what the gateway accepts', () => {
  const first = dialog();
  assert.ok(first.includes('Check') && !first.includes('type="password"'));
  const token = dialog({found: found('token')});
  assert.ok(token.includes('type="password"') && !token.includes('unencrypted'));
  assert.ok(dialog({found: found('token', true)}).includes('unencrypted'));
  const proxy = dialog({found: found('proxy')});
  assert.ok(proxy.includes(model.PROXY) && !proxy.includes('type="password"'));
  const access = dialog({found: found('access')});
  assert.ok(access.includes(model.ACCESS) && !access.includes('type="password"'));
  assert.match(access, /<button[^>]*type="submit"[^>]*disabled/);
});

test('a problem shows at the field it is about', () => {
  assert.match(dialog({problem: 'No gateway.'}), /id="gateway-address-msg">No gateway\./);
  assert.match(dialog({found: found('token'), problem: 'Unauthorized.'}), /id="gateway-token-msg">Unauthorized\./);
  assert.match(dialog({found: found('proxy'), problem: 'Offline.'}), /role="alert">Offline\./);
});

test('the list shows each gateway with its own state', () => {
  const again = {kind: 'sign-in-again', why: {kind: 'unauthorized'}};
  const page = list([gateway(), gateway({id: 'two', label: 'Home', status: again})]);
  assert.ok(page.includes('Connected · 2 sessions'));
  assert.equal(page.match(/<button[^>]*>\s*Sign in again/g).length, 1);
  assert.ok(page.includes('Actions for Home'));
});

test('a list that can not be read is an error, without a way to add to it', () => {
  const page = list([], {kind: 'file', reason: 'expected a value'});
  assert.ok(page.includes('expected a value') && !page.includes('Add gateway'));
});

test('only a connected gateway offers New session, as the first entry', () => {
  const connected = menuItems(gateway());
  assert.deepEqual(
    connected.map((item) => item.id ?? item),
    ['new-session', 'sign-in', '-', 'remove'],
  );
  const offline = menuItems(gateway({status: {kind: 'offline', since: 1, problem: {kind: 'network', reason: 'x'}}}));
  assert.equal(
    offline.some((item) => item.id === 'new-session'),
    false,
  );
});

test('a gateway with a browser offers to open it', () => {
  const ids = (hasBrowser, more) => menuItems(gateway(more), hasBrowser).map((item) => item.id ?? item);
  assert.deepEqual(ids(true), ['new-session', 'browser', 'sign-in', '-', 'remove']);
  assert.ok(!ids(false).includes('browser'));
  const offline = {status: {kind: 'offline', since: 1, problem: {kind: 'network', reason: 'x'}}};
  assert.ok(!ids(true, offline).includes('browser'));
});
