// What a spawn form keeps when its environments and providers arrive after the user has started to fill it in.
import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';
import {installDom} from '../../pages/_dom.mjs';

const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {NewSessionModal} = await ui('session/new-session.js');

// Preact runs effects after a frame, which without requestAnimationFrame is a 35 ms timer that then arms a
// second one. Make the frame an immediate, so waiting follows event-loop order rather than the clock.
options.requestAnimationFrame = (flush) => setImmediate(flush);

const WAIT_MS = 5000;

const ENVS = [{name: 'local', type: 'local', default: true, config: {default_provider: 'team'}}];
const PROVIDERS = {
  providers: [
    {id: 'team', config: {label: 'Team', anthropic_url: 'https://team.example.com'}},
    {id: 'other', config: {label: 'Other', anthropic_url: 'https://other.example.com'}},
  ],
};
/** Lets a response, its render and the effects it causes run. */
async function settled() {
  for (let turn = 0; turn < 3; turn++) await new Promise((r) => setImmediate(r));
}

/** Waits for CHECK to hold, giving up after WAIT_MS with a message naming WHAT is missing. */
async function waitFor(check, what) {
  const deadline = Date.now() + WAIT_MS;
  while (!check()) {
    if (Date.now() >= deadline) throw new Error(`timed out after ${WAIT_MS} ms waiting for ${what}`);
    await new Promise((r) => setImmediate(r));
  }
}

/** The form with each listing held back: arrive(path) sends one, provider() is the picked one, choose(id) picks. */
async function openForm() {
  const root = installDom('https://devbox.example.com/', 'app');
  const held = {};
  globalThis.fetch = (path) =>
    new Promise((send) => {
      const reply = path.startsWith('/api/environments')
        ? ENVS
        : path.startsWith('/api/providers?')
          ? PROVIDERS
          : {models: [], free_text: true};
      held[path.split('?')[0]] = () => send({ok: true, status: 200, json: async () => reply});
    });
  render(
    html`
      <${NewSessionModal} onClose=${() => {}} onCreated=${() => {}} />
    `,
    root,
  );
  await waitFor(
    () => held['/api/environments'] && held['/api/providers'],
    'the form to request its environments and providers',
  );
  const select = () =>
    root.all((e) => e.localName === 'select' && (e.id || e.getAttribute('id')) === 'new-provider')[0];
  return {
    arrive: async (path) => {
      await waitFor(() => held[path], `the form to request ${path}`);
      held[path]();
      await settled();
    },
    provider: () => select().value,
    choose: async (id) => {
      const s = select();
      s.value = id;
      s.emit(s.listeners.change ? 'change' : 'input');
      await settled();
    },
    close: () => render(null, root),
  };
}

test('a provider picked before the environments load stays picked', async () => {
  const form = await openForm();
  await form.arrive('/api/providers');
  await form.choose('other');
  await form.arrive('/api/environments');
  assert.equal(form.provider(), 'other');
  form.close();
});

for (const order of [
  ['/api/environments', '/api/providers'],
  ['/api/providers', '/api/environments'],
]) {
  test('without a pick the environment default applies, loading ' + order.join(' then '), async () => {
    const form = await openForm();
    for (const path of order) await form.arrive(path);
    assert.equal(form.provider(), 'team');
    form.close();
  });
}
