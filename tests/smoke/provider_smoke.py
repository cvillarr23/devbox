#!/usr/bin/env python3
"""A real Claude Code session on a provider, end to end, run by hand where a `claude` binary is installed:

    pip install pyte
    python3 tests/smoke/provider_smoke.py --claude ~/.local/bin/claude [--record DIR]

The provider is the mock in tests/fixtures/provider/mock_anthropic.py. The session gets its environment from
devbox's own spawn.provider_env and provider_window, and devbox's real `devbox-status hook` command for every
Claude event, in a throwaway HOME, CLAUDE_CONFIG_DIR and DEVBOX_STATE_DIR. The user's own config is never read.
The config dir starts with a stored claude.ai login, so the script can check that a provider session leaves it alone.

Steps: start `claude --permission-mode default` with a prompt that makes the mock ask for Bash; wait for the
permission prompt record (the dashboard card); queue a devbox message; approve with `1`; wait for the turn to end.

Checks: no API-key dialog on screen; state goes working -> done; the prompt card was recorded; the message
was delivered through a hook and reached the provider; every request used the provider's model ids and a bearer
token, never x-api-key; the transcript names the provider's model; the stored login and the config's
`customApiKeyResponses` are unchanged; the key is in no file the session wrote.

--record DIR writes what the tests replay: payloads.jsonl (hook payloads, paths replaced by /home/user),
requests.jsonl, config.json (config keys before and after), transcript-models.json and screens/.
"""
import argparse
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'app'))
sys.path.insert(0, str(REPO / 'tests/fixtures/provider'))

SESSION, PANE = 'provsmoke', '0'
KEY = 'sk-smoke-provider-key-0123456789'
MODEL, SMALL = 'mock-org/large-1', 'mock-small:1b'
MESSAGE = 'MOCK_MESSAGE from the PM: carry on.'  # mock_anthropic.MESSAGE_MARKER
API_KEY_DIALOG = ('Detected a custom API key', 'Do you want to use this API key')
COLS, ROWS = 140, 50


class Screen:
    """The pane's text, kept up to date from the pty by a reader thread."""

    def __init__(self, fd):
        import pyte
        self.fd, self.screen = fd, pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.screen)
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.5)
                data = os.read(self.fd, 65536) if ready else b''
            except OSError:
                return
            if ready and not data:
                return
            with self.lock:
                self.stream.feed(data)

    def text(self):
        with self.lock:
            return '\n'.join(line.rstrip() for line in self.screen.display).strip('\n')

    def type(self, text):
        os.write(self.fd, text.encode())


def wait(what, check, screen, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.2)
    raise SystemExit('timed out waiting for %s; the screen:\n%s' % (what, screen.text()))


def seed_config(cfg, work):
    """A config dir that has done onboarding, trusts WORK and holds a claude.ai login."""
    (cfg / '.claude.json').write_text(json.dumps({'hasCompletedOnboarding': True,
                                                  'oauthAccount': {'emailAddress': 'user@example.com'},
                                                  'projects': {str(work): {'hasTrustDialogAccepted': True}}}))
    (cfg / '.credentials.json').write_text(json.dumps({'claudeAiOauth': {'accessToken': 'stored-login',
                                                                         'refreshToken': 'r', 'expiresAt': 9999999999999}}))


def hook_settings(cfg, record_file):
    """settings.json: every Claude event goes to this branch's devbox-status hook through a wrapper that saves the
    payload. Only the wrapper knows the pane (ZELLIJ_*), so the managed hook a devbox image adds for every
    session finds no session and leaves this one alone."""
    from devbox.install import bootstrap
    wrapper = cfg / 'record-hook.py'
    wrapper.write_text(RECORDER % {'log': str(record_file), 'python': sys.executable, 'session': SESSION, 'pane': PANE,
                                   'argv': [sys.executable, str(REPO / 'app/devbox-status'), 'hook', '--agent', 'claude']})
    command = '%s %s' % (sys.executable, wrapper)
    hooks = {event: [{'hooks': [{'type': 'command', 'command': command}]}] for event in bootstrap.CLAUDE_EVENTS}
    (cfg / 'settings.json').write_text(json.dumps({'hooks': hooks}))


# Saves the payload, then becomes devbox-status hook with the payload on stdin, so the hook's agent-pid walk
# (through Claude Code's `sh -c`) is the same as in a real session.
RECORDER = """import os, sys
os.environ.update(ZELLIJ_SESSION_NAME=%(session)r, ZELLIJ_PANE_ID=%(pane)r)
data = sys.stdin.buffer.read()
with open(%(log)r, 'ab') as log:
    log.write(data.strip() + b'\\n')
fd = os.memfd_create('payload')
os.write(fd, data)
os.lseek(fd, 0, 0)
os.dup2(fd, 0)
os.execv(%(python)r, %(argv)r)
"""


def session_env(root, cfg, mock_url):
    """The environment devbox gives a session on the mock provider."""
    from devbox.runtime import spawn
    env = {k: v for k, v in os.environ.items() if not k.startswith(('ANTHROPIC_', 'CLAUDE_', 'DEVBOX_', 'ZELLIJ'))}
    env.update(HOME=str(root / 'home'), CLAUDE_CONFIG_DIR=str(cfg), DEVBOX_STATE_DIR=str(root / 'state'),
               TERM='xterm-256color', PROVIDER_SMOKE_KEY=KEY)
    provider = {'provider': 'mock', 'base_url': mock_url, 'key_ref': 'env:PROVIDER_SMOKE_KEY', 'model': MODEL,
                'small_model': SMALL, 'context': 131072}
    os.environ['PROVIDER_SMOKE_KEY'] = KEY
    spawn.provider_env(env, provider, spawn.provider_key(provider))
    env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] = str(spawn.provider_window(250_000, provider))
    return env


def run(claude, record):
    import mock_anthropic
    from devbox.agents import agent_state
    from devbox.store import devbox_store as store
    from devbox.messaging import messages
    root = Path(tempfile.mkdtemp(prefix='provider-smoke-'))
    cfg, work = root / 'cfg', root / 'work'
    for folder in (cfg, work, root / 'home', root / 'state'):
        folder.mkdir()
    seed_config(cfg, work)
    payloads = root / 'payloads.jsonl'
    hook_settings(cfg, payloads)
    login_before = (cfg / '.credentials.json').read_text()
    keys_before = sorted(json.loads((cfg / '.claude.json').read_text()))
    with mock_anthropic.MockProvider() as mock:
        env = session_env(root, cfg, mock.url)
        os.environ['DEVBOX_STATE_DIR'] = env['DEVBOX_STATE_DIR']
        store.ensure_uid(SESSION, create=True)  # the gateway does this at session start; hooks never make the folder
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(work)
            os.execve(claude, [claude, '--permission-mode', 'default', '--', mock_anthropic.TOOL_MARKER + ': run it'], env)
        _set_size(fd)
        screen, states, shots = Screen(fd), [], {}
        status = lambda: states.append(agent_state.session_status(SESSION)['state']) or states[-1]
        wait('the permission prompt card', lambda: status() and agent_state.read_prompt(SESSION, PANE), screen)
        shots['permission'] = screen.text()
        _refuse_dialog(screen)
        messages.deliver(SESSION, {'session': 'pm', 'pane': None}, None, 'update', MESSAGE, urgent=True)  # the Stop hook delivers it
        screen.type('1')
        wait('the turn to end with the message delivered',
             lambda: status() == 'done' and not messages.pending(SESSION, PANE) and _mentions(mock, 'MOCK_MESSAGE'), screen)
        wait('the Stop that follows the block', lambda: '"stop_hook_active":true' in payloads.read_text(), screen)
        shots['done'] = screen.text()
        _refuse_dialog(screen)
        screen.type('\x03\x03')
        time.sleep(1)
        os.kill(pid, 9)
    result = _checks(root, cfg, mock, states, login_before, keys_before)
    if record:
        _record(Path(record), root, payloads, mock, keys_before, cfg, shots, result)
    print(json.dumps(result, indent=2))
    return 0 if all(result['checks'].values()) else 1


def _set_size(fd):
    import fcntl
    import struct
    import termios
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', ROWS, COLS, 0, 0))


def _refuse_dialog(screen):
    if any(text in screen.text() for text in API_KEY_DIALOG):
        raise SystemExit("Claude Code asked whether to use the API key:\n" + screen.text())


def _mentions(mock, marker):
    return any(marker in r.get('mentions', []) for r in mock.requests)


def _transcript_models(cfg):
    models = []
    for path in cfg.glob('projects/*/*.jsonl'):
        for line in path.read_text().splitlines():
            entry = json.loads(line)
            if entry.get('type') == 'assistant':
                models.append(entry['message'].get('model'))
    return models


def _checks(root, cfg, mock, states, login_before, keys_before):
    config = json.loads((cfg / '.claude.json').read_text())
    written = [str(p) for p in (root / 'state').rglob('*') if p.is_file() and KEY in p.read_text(errors='replace')]
    models = {r['model'] for r in mock.requests if r['model']}
    checks = {
        'working then done': 'working' in states and states[-1] == 'done',
        'models are the provider ids': bool(models) and models <= {MODEL, SMALL},
        'bearer token, no x-api-key': all(r['auth'] == ['bearer'] for r in mock.requests),
        'message reached the provider': _mentions(mock, 'MOCK_MESSAGE'),
        'transcript names the provider model': set(_transcript_models(cfg)) == {MODEL},
        'stored login unchanged': (cfg / '.credentials.json').read_text() == login_before,
        'no customApiKeyResponses': 'customApiKeyResponses' not in config,
        'key in no devbox file': not written,
    }
    return {'checks': checks, 'states': _runs(states), 'models': sorted(models), 'requests': len(mock.requests),
            'keys_added': sorted(set(config) - set(keys_before))}


def _runs(states):
    """STATES with repeats collapsed: the sequence the session went through."""
    return [s for i, s in enumerate(states) if not i or states[i - 1] != s]


def _record(out, root, payloads, mock, keys_before, cfg, shots, result):
    """The fixture files, with the temp root replaced by /home/user (and in Claude's project dir names)."""
    (out / 'screens').mkdir(parents=True, exist_ok=True)
    clean = lambda text: text.replace(str(root), '/home/user').replace(re.sub('[^A-Za-z0-9]', '-', str(root)), '-home-user')
    (out / 'payloads.jsonl').write_text(clean(payloads.read_text()))
    (out / 'requests.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in mock.requests))
    after = sorted(json.loads((cfg / '.claude.json').read_text()))
    (out / 'config.json').write_text(json.dumps({'before': keys_before, 'after': after}, indent=2) + '\n')
    (out / 'transcript-models.json').write_text(json.dumps(_transcript_models(cfg)) + '\n')
    for name, text in shots.items():
        (out / 'screens' / ('claude-provider-%s.txt' % name)).write_text(clean(text) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--claude', default='claude')
    parser.add_argument('--record', metavar='DIR')
    options = parser.parse_args()
    sys.exit(run(subprocess.check_output(['sh', '-c', 'command -v "$0"', options.claude], text=True).strip(), options.record))
