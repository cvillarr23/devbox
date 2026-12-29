// What a spawn form keeps when its environments and providers arrive after the user has started to fill it in.
import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';
import {installDom} from '../../pages/_dom.mjs';

const {html} = await ui('base/html.js');
const {render} = await import('preact');
const {NewSessionModal} = await ui('session/new-session.js');

const ENVS = [{name: 'local', type: 'local', default: true, config: {default_provider: 'team'}}];
const PROVIDERS = {
  providers: [
    {id: 'team', config: {label: 'Team', anthropic_url: 'https://team.example.com'}},
    {id: 'other', config: {label: 'Other', anthropic_url: 'https://other.example.com'}},
  ],
};
const settled = () =>
  new Promise((done) => {
    setTimeout(done, 60);
  });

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
  await settled();
  const select = () =>
    root.all((e) => e.localName === 'select' && (e.id || e.getAttribute('id')) === 'new-provider')[0];
  return {
    arrive: async (path) => {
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
