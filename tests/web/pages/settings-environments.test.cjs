const {test} = require('node:test');
const assert = require('node:assert/strict');
const E = require('../../../app/web/pages/settings/settings-environments.js');

test('the editor drops blanks, splits path and leaves unset preferences to the gateway', () => {
  assert.deepEqual(
    E.configFrom({
      type: 'ssh',
      host: ' mac ',
      context: 'ignored',
      path: '/opt/homebrew/bin\n\n /usr/local/bin ',
      auto_bootstrap: false,
      claude_remote_control: '',
      claude_in_chrome: 'off',
    }),
    {type: 'ssh', host: 'mac', path: ['/opt/homebrew/bin', '/usr/local/bin'], claude_in_chrome: false},
  );
  assert.deepEqual(
    E.configFrom({
      type: 'kubernetes',
      context: '',
      namespace: 'n',
      selector: 'app=x',
      container: 'c',
      path: '',
      auto_bootstrap: true,
    }),
    {type: 'kubernetes', namespace: 'n', selector: 'app=x', container: 'c', auto_bootstrap: true},
  );
});

test('rows show what a target is and its overrides', () => {
  assert.deepEqual(
    E.rows({
      type: 'kubernetes',
      config: {type: 'kubernetes', namespace: 'n', selector: 's', container: 'c', claude_in_chrome: true},
    }),
    [
      ['context', 'in-cluster ServiceAccount'],
      ['namespace', 'n'],
      ['selector', 's'],
      ['container', 'c'],
      ['auto_bootstrap', 'off'],
      ['Claude in Chrome', 'on'],
    ],
  );
  assert.deepEqual(E.rows({type: 'local', config: {type: 'local'}}), []);
});

test('test lines say when bootstrap is the fix', () => {
  const text = E.testLines({
    needs_bootstrap: true,
    steps: [
      {step: 'Reach', ok: true, detail: 'python3 3.12'},
      {step: 'Helper', ok: false, detail: 'missing'},
    ],
  });
  assert.match(text, /^ok   Reach: python3 3.12\nFAIL Helper: missing\n\nBootstrap installs/);
});

test('adding refuses a name that is already listed', () => {
  const listing = [{name: 'mac'}, {name: 'box'}];
  assert.equal(E.nameTaken(listing, 'mac'), true);
  assert.equal(E.nameTaken(listing, 'new'), false);
});

test('the local environment saves only its default provider, and others carry it too', () => {
  assert.deepEqual(E.configFrom({type: 'local', default_provider: 'ollama', path: '/x'}), {
    type: 'local',
    default_provider: 'ollama',
  });
  assert.deepEqual(E.configFrom({type: 'local', default_provider: ''}), {type: 'local'});
  assert.deepEqual(E.configFrom({type: 'ssh', host: 'h', path: '', default_provider: 'opencode-go'}), {
    type: 'ssh',
    host: 'h',
    default_provider: 'opencode-go',
  });
  assert.deepEqual(E.rows({type: 'local', config: {type: 'local', default_provider: 'ollama'}}), [
    ['default provider', 'ollama'],
  ]);
});

test('default provider choices start with the built-in login and keep an unknown current one', () => {
  const providers = [
    {id: 'ollama', config: {label: 'Ollama'}},
    {id: 'p', config: {}},
  ];
  assert.deepEqual(E.providerOptions(providers, 'gone'), [
    {value: '', label: 'Claude plan · Codex login'},
    {value: 'ollama', label: 'Ollama'},
    {value: 'p', label: 'p'},
    {value: 'gone', label: 'gone'},
  ]);
});

test('links are edited as Label = URL lines and only a kubernetes environment saves them', () => {
  const links = {Grafana: 'https://g.example.com/d?ns={namespace}&pod={pod}', 'Argo CD': 'https://argo.example.com/'};
  const text = 'Grafana = https://g.example.com/d?ns={namespace}&pod={pod}\nArgo CD = https://argo.example.com/';
  assert.equal(E.linkLines(links), text);
  assert.equal(E.linkLines(undefined), '');
  const base = {type: 'kubernetes', namespace: 'n', selector: 's', container: 'c'};
  assert.deepEqual(E.configFrom({...base, links: '\n' + text + '\n\n'}), {...base, links});
  assert.deepEqual(E.configFrom({...base, links: ''}), base);
  assert.deepEqual(E.configFrom({type: 'ssh', host: 'h', links: text}), {type: 'ssh', host: 'h'});
  // A line without '=' goes to the gateway as a label with no URL, which it refuses by name.
  assert.deepEqual(E.configFrom({...base, links: 'Grafana'}).links, {Grafana: ''});
  assert.throws(() => E.configFrom({...base, links: 'a = https://x\na = https://y'}), /two links labelled a/);
  assert.deepEqual(
    E.rows({type: 'kubernetes', config: {...base, context: 'x', links}}).find(([k]) => k === 'links'),
    ['links', 'Grafana, Argo CD'],
  );
});
