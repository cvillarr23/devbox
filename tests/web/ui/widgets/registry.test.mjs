import {test, beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const registry = await ui('widgets/registry.js');

const session = {name: 'ui-1', title: 'A title', state: 'working'};

beforeEach(() => {
  registry.reset();
  registry.clearErrors();
});

test('every overridable component has contract 1', () => {
  assert.deepEqual(registry.contracts, {
    'session-card': 1,
    'widget-shell': 1,
    'status-badge': 1,
    'pr-badge': 1,
    'attention-reason': 1,
    'step-track': 1,
  });
});

test('without an override the default renders', () => {
  assert.match(render(h(registry.get('session-card'), {session})), /A title/);
});

test('an override with the core contract major renders instead of the default', () => {
  assert.equal(
    registry.override('session-card', {contract: '1.3', component: ({session: s}) => h('b', null, 'custom ' + s.name)}),
    true,
  );
  assert.equal(render(h(registry.get('session-card'), {session})), '<b>custom ui-1</b>');
});

test('an override for another contract major is refused and recorded', () => {
  assert.equal(registry.override('pr-badge', {contract: 2, component: () => h('b', null, 'x')}), false);
  assert.doesNotMatch(render(h(registry.get('pr-badge'), {pr: {repo: 'acme/web', n: 1, state: 'open'}})), /<b>x/);
  assert.match(registry.errors()[0].message, /contract 2, core is 1/);
});

test('an unknown name is refused', () => {
  assert.equal(registry.override('topbar', {contract: 1, component: () => null}), false);
  assert.throws(() => registry.get('topbar'));
});

test('an override that throws falls back to the default and is recorded', () => {
  registry.override('status-badge', {
    contract: 1,
    source: 'broken-plugin',
    component: () => {
      throw new TypeError('boom');
    },
  });
  assert.match(render(h(registry.get('status-badge'), {state: 'waiting'})), /Needs you/);
  assert.deepEqual(
    registry.errors().map((e) => [e.name, e.source, e.message]),
    [['status-badge', 'broken-plugin', 'boom']],
  );
});

test('a replacement override gets a fresh try after the previous one threw', () => {
  registry.override('status-badge', {
    contract: 1,
    component: () => {
      throw new Error('boom');
    },
  });
  const C = registry.get('status-badge');
  assert.match(render(h(C, {state: 'idle'})), /Idle/);
  registry.override('status-badge', {contract: 1, component: () => h('b', null, 'fixed')});
  assert.equal(render(h(C, {state: 'idle'})), '<b>fixed</b>');
});

test('get returns the same component each time, so an override added later shows', () => {
  const C = registry.get('widget-shell');
  assert.equal(registry.get('widget-shell'), C);
  registry.override('widget-shell', {contract: 1, component: ({title}) => h('i', null, title)});
  assert.equal(render(h(C, {title: 'T'})), '<i>T</i>');
});
