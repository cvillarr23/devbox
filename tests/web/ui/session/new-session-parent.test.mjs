// The New session dialog as a child: an agent only, starting in the parent's environment, and the subtitle
// the desktop gives it.
import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';
import {installDom} from '../../pages/_dom.mjs';

const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {NewSessionModal} = await ui('session/new-session.js');

options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 4; turn++) await new Promise((r) => setImmediate(r));
};

const ENVS = [
  {name: 'local', type: 'local', default: true, config: {}},
  {name: 'other', type: 'local', config: {default_provider: 'team'}},
];
const PROVIDERS = {
  providers: [{id: 'team', config: {label: 'Team', anthropic_url: 'https://team.example.com'}}],
};

test('a child offers no shell and starts in the parent’s environment', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  const calls = {
    fetchJson: async (url) => (url.startsWith('/api/environments') ? ENVS : PROVIDERS),
    createSession: async () => ({gateway: 'g1', uid: 'u-new'}),
  };
  render(
    html`
      <${NewSessionModal}
        parent=${{name: 'pm', environment: 'other'}}
        sub="On gateway Work, under pm"
        calls=${calls}
        onClose=${() => {}}
        onCreated=${() => {}}
      />
    `,
    root,
  );
  await settled();
  const text = root.textContent;
  assert.match(text, /On gateway Work, under pm/);
  assert.doesNotMatch(text, /\bNone\b/);
  assert.match(text, /Claude/);
  assert.match(text, /Codex/);

  const byId = (id) => root.all((e) => e.getAttribute('id') === id)[0];
  assert.equal(byId('new-environment').value, 'other');
  render(null, root);
});
