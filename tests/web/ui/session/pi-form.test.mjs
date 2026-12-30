// Pi in the New session form and the harness list it reads: choices, controls, retries and stale replies.
import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';
import {installDom} from '../../pages/_dom.mjs';

const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {NewSessionModal} = await ui('session/new-session.js');
const {useHarnesses} = await ui('session/provider-fields.js');
const P = await ui('session/provider-model.js');

options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 4; turn++) await new Promise((r) => setImmediate(r));
};
const WAIT_MS = 5000;
async function waitFor(check, what) {
  const deadline = Date.now() + WAIT_MS;
  while (!check()) {
    if (Date.now() >= deadline) throw new Error(`timed out after ${WAIT_MS} ms waiting for ${what}`);
    await new Promise((r) => setImmediate(r));
  }
}

const ENVS = [{name: 'local', type: 'local', default: true, config: {}}];
const PROVIDERS = {providers: [{id: 'team', config: {label: 'Team', anthropic_url: 'https://team.example.com'}}]};
const HARNESSES = P.HARNESSES.map((h) => ({...h, available: true}));
const PI_MODELS = {
  models: [{id: 'openrouter/model-a', context: 200000}],
  billing: 'per_token',
  source: 'pi',
  free_text: false,
};

function byId(root, id) {
  return root.all((e) => e.getAttribute('id') === id)[0];
}
function button(root, name) {
  return root.all((e) => e.localName === 'button' && e.textContent.trim() === name)[0];
}
function optionTexts(root, id) {
  return byId(root, id)
    .all((e) => e.localName === 'option')
    .map((e) => e.textContent);
}
function emit(el, name) {
  const key = Object.keys(el.listeners).find((k) => k.toLowerCase() === name);
  if (!key) throw new Error('no ' + name + ' listener');
  el.emit(key);
}

async function openModal({harnesses = HARNESSES, failHarnesses = () => false} = {}) {
  const root = installDom('https://devbox.example.com/', 'app');
  const urls = [];
  const created = [];
  const calls = {
    fetchJson: async (url) => {
      urls.push(url);
      if (url.startsWith('/api/environments')) return ENVS;
      if (url.startsWith('/api/providers?')) return PROVIDERS;
      if (url.startsWith('/api/harnesses')) {
        if (failHarnesses(urls.filter((u) => u.startsWith('/api/harnesses')).length)) throw new Error('offline');
        return {environment: 'local', harnesses};
      }
      if (url.startsWith('/api/providers/pi/models')) return PI_MODELS;
      return {models: [], free_text: true};
    },
    createSession: async (body) => {
      created.push(body);
      return {gateway: 'g1', uid: 'u-new'};
    },
  };
  render(
    html`
      <${NewSessionModal} showPrompt=${true} calls=${calls} onClose=${() => {}} onCreated=${() => {}} />
    `,
    root,
  );
  await waitFor(() => urls.some((u) => u.startsWith('/api/harnesses')), 'the form to request harnesses');
  await settled();
  return {root, urls, created, close: () => render(null, root)};
}

test('Pi is offered when the target supports it and shows only its login, model and thinking controls', async () => {
  const form = await openModal();
  const {root, urls, created} = form;
  await waitFor(() => button(root, 'Pi'), 'the Pi agent choice');
  button(root, 'Pi').emit('click');
  await settled();
  await waitFor(() => urls.some((u) => u.includes('/api/providers/pi/models?agent=pi')), 'the Pi model list');
  await waitFor(() => byId(root, 'new-provider'), 'the Pi provider field');
  assert.match(root.textContent, /Starts Pi in a fresh session\./);
  assert.equal(byId(root, 'new-provider').value, 'pi');
  assert.deepEqual(optionTexts(root, 'new-provider'), ['Pi login']);
  assert.deepEqual(optionTexts(root, 'new-effort'), [
    'default',
    'off',
    'minimal',
    'low',
    'medium',
    'high',
    'xhigh',
    'max',
  ]);
  assert.equal(byId(root, 'new-mode'), undefined);
  assert.equal(byId(root, 'new-permission'), undefined);

  const name = byId(root, 'new-name');
  name.value = 'web';
  emit(name, 'input');
  const model = byId(root, 'new-model');
  model.value = 'openrouter/model-a';
  emit(model, 'input');
  await settled();
  emit(root.all((e) => e.localName === 'form')[0], 'submit');
  await waitFor(() => created.length === 1, 'the create request');
  assert.deepEqual(created[0], {
    path: '/api/spawn',
    body: {name: 'web', environment: 'local', agent: 'pi', model: 'openrouter/model-a'},
  });
  form.close();
});

test('Pi is hidden when the target reports it unavailable', async () => {
  const unavailable = HARNESSES.map((h) =>
    h.id === 'pi' ? {...h, available: false, problem: 'Pi is not installed'} : h,
  );
  const form = await openModal({harnesses: unavailable});
  await settled();
  assert.equal(button(form.root, 'Pi'), undefined);
  assert.ok(button(form.root, 'Claude'));
  assert.ok(button(form.root, 'Codex'));
  form.close();
});

test('a harness load failure shows an error with a retry that reads the choices again', async () => {
  const form = await openModal({failHarnesses: (call) => call === 1});
  await waitFor(() => /Could not read the agent choices: offline/.test(form.root.textContent), 'the harness error');
  const retry = form.root.all(
    (e) => e.localName === 'button' && e.getAttribute('aria-label') === 'Retry reading the agent choices',
  )[0];
  assert.ok(retry, 'the retry button has an accessible name');
  retry.emit('click');
  await waitFor(
    () => button(form.root, 'Pi') && !/Could not read the agent choices/.test(form.root.textContent),
    'the harness choices after retry',
  );
  form.close();
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return {promise, resolve, reject};
}

function Probe({environment, fetchJson}) {
  const {harnesses, error, retry} = useHarnesses(environment, fetchJson);
  const text = harnesses ? harnesses.map((h) => h.label).join(',') : error || 'loading';
  return html`
    <div>
      <div id="probe">${text}</div>
      <button id="retry" type="button" onClick=${retry}>retry</button>
    </div>
  `;
}

test('a late harness reply for an old environment is dropped', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  const replies = [deferred(), deferred()];
  const urls = [];
  const fetchJson = (url) => {
    urls.push(url);
    return replies[urls.length - 1].promise;
  };
  render(
    html`
      <${Probe} environment="local" fetchJson=${fetchJson} />
    `,
    root,
  );
  render(
    html`
      <${Probe} environment="box" fetchJson=${fetchJson} />
    `,
    root,
  );
  await waitFor(() => urls.length === 2, 'both environment requests');
  assert.deepEqual(urls, ['/api/harnesses?environment=local', '/api/harnesses?environment=box']);
  replies[1].resolve({harnesses: [{id: 'claude', label: 'Box Claude', available: true}]});
  await settled();
  assert.equal(byId(root, 'probe').textContent, 'Box Claude');
  replies[0].resolve({harnesses: [{id: 'claude', label: 'Stale Claude', available: true}]});
  await settled();
  assert.equal(byId(root, 'probe').textContent, 'Box Claude');
  render(null, root);
});

test('the harness hook shows and retries a failed read', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  let calls = 0;
  const fetchJson = async () => {
    calls += 1;
    if (calls === 1) throw new Error('offline');
    return {harnesses: [{id: 'claude', label: 'Claude', available: true}]};
  };
  render(
    html`
      <${Probe} environment="local" fetchJson=${fetchJson} />
    `,
    root,
  );
  await waitFor(() => /Could not read the agent choices: offline/.test(byId(root, 'probe').textContent), 'the error');
  byId(root, 'retry').emit('click');
  await waitFor(() => byId(root, 'probe').textContent === 'Claude', 'the retried list');
  assert.equal(calls, 2);
  render(null, root);
});

test('no environment clears the harness list without requesting it', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  let calls = 0;
  const fetchJson = async () => {
    calls += 1;
    return {harnesses: []};
  };
  render(
    html`
      <${Probe} environment="" fetchJson=${fetchJson} />
    `,
    root,
  );
  await settled();
  assert.equal(byId(root, 'probe').textContent, 'loading');
  assert.equal(calls, 0);
  render(null, root);
});
