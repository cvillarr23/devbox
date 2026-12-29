#!/usr/bin/env python3
"""Exercise a disposable Docker/Kubernetes devbox without printing its token."""
import argparse
import asyncio
import json
import re
import subprocess
import uuid

import aiohttp

# CSI, OSC (hyperlinks) and two-byte escape sequences.
_ESCAPES = re.compile(r'\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|.)')


class _Terminal:
    """A session's terminal websocket, read from connect on, so that a close is seen as it happens."""

    def __init__(self, ws):
        self.ws = ws
        self._output = bytearray()
        self._printed = asyncio.Event()
        self._reader = asyncio.create_task(self._read())

    async def _read(self):
        async for message in self.ws:
            if message.type == aiohttp.WSMsgType.BINARY and message.data[:1] == b'0':
                self._output = (self._output + message.data[1:])[-4096:]
                self._printed.set()

    async def wait_for_output(self, timeout=10):
        """Wait for the shell's first output; a line typed before then can be lost on a slow runner."""
        printed = asyncio.create_task(self._printed.wait())
        await asyncio.wait({printed, self._reader}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        printed.cancel()
        if not self._printed.is_set():
            self.check_open()
            raise RuntimeError('Terminal produced no output')

    def check_open(self):
        if self._reader.done():
            self._reader.result()
            output = _ESCAPES.sub('', self._output.decode(errors='replace'))
            raise RuntimeError(f'Terminal closed (code {self.ws.close_code}); last output: {output!r}')

    async def send(self, data):
        self.check_open()
        try:
            await self.ws.send_bytes(data)
        except ConnectionResetError:
            await asyncio.wait({self._reader}, timeout=5)
            self.check_open()
            raise


async def _notes_after_typing(api, terminal, name, attempts=3):
    """Type the notes command, resending if the prompt was not ready and the notes stay empty."""
    command = b'0devbox-notes append "terminal command executed shell=$ZSH_VERSION omz=$ZSH"\r'
    for _ in range(attempts):
        await terminal.send(command)
        for _ in range(30):
            notes = await api('GET', f'/api/sessions/{name}/notes')
            if 'terminal command executed' in notes['content']:
                return notes
            terminal.check_open()
            await asyncio.sleep(.25)
    return notes


async def check(args):
    if args.namespace:
        command = ['kubectl', '-n', args.namespace, 'exec', 'deployment/' + args.deployment,
                   '--', 'cat', '/data/state/access-token']
    else:
        command = ['docker', 'exec', args.container, 'cat', '/data/access-token']
    base = args.url.rstrip('/')
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as startup:
        for _ in range(60):
            try:
                async with startup.get(base + '/healthz') as response:
                    if response.status == 200:
                        break
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(.25)
        else:
            raise RuntimeError('Devbox did not become ready')
    token = subprocess.check_output(command, text=True).strip()
    exec_command = command[:-2]
    subprocess.run([*exec_command, 'codex', '--no-daemon', '--version'], check=True, capture_output=True)
    print('Codex launcher accepts explicit daemon setting: passed')
    sandbox = subprocess.run([*exec_command, 'codex', 'sandbox', '--', 'sh', '-c', 'printf CODEX_SANDBOX_OK'], capture_output=True, text=True)
    if sandbox.returncode:
        raise RuntimeError('Codex sandbox failed: ' + sandbox.stderr.strip())
    assert sandbox.stdout == 'CODEX_SANDBOX_OK'
    print('Codex sandboxed tool execution: passed')
    for tool in ('nano', 'less'):
        subprocess.run([*exec_command, tool, '--version'], check=True, capture_output=True)
    print('nano and less: passed')
    name = 'validation-' + uuid.uuid4().hex[:8]
    created = False
    async with aiohttp.ClientSession(headers={'Authorization': 'Bearer ' + token}) as client:
        async def api(method, path, data=None):
            async with client.request(method, base + path, json=data) as response:
                if response.status == 204:
                    return None
                result = await response.json()
                if response.status >= 400:
                    raise RuntimeError(f'{method} {path}: {result.get("error", response.status)}')
                return result
        doctor = await api('GET', '/api/doctor')
        assert doctor['sandbox']['supported'], doctor['sandbox']
        assert doctor['confinement']['seccomp'] == 2, doctor['confinement']
        for tool in ('codex', 'claude', 'zellij', 'ttyd', 'google-chrome', 'kubectl', 'gh'):
            assert doctor['tools'][tool].get('ok'), (tool, doctor['tools'][tool])
        print(f'Doctor on {doctor["platform"]["machine"]} '
              f'(AppArmor {doctor["confinement"]["apparmor"]}): passed')
        try:
            entry = await api('POST', '/api/sessions', {'name': name})
            created = True
            listed = next(s for s in await api('GET', '/api/sessions') if s['name'] == name)
            assert listed['started_at'] is not None
            assert listed['folders'] == [entry['cwd']]
            assert isinstance(listed['repositories'], list)
            assert isinstance(listed['agent_names'], list)
            for path, marker in [('/', 'pages/home.js'),
                                 (f'/view/{name}', 'pages/view.js'),
                                 ('/static/ui/session/cards-model.js', 'export {arrange'),
                                 ('/static/ui/terminal/client-mode.js', 'export {resolveMode}'),
                                 (f'/mobile/{name}?backend=https://example.com',
                                  f'<meta name="devbox-terminal-base" content="/s/{entry["port"] - 7690}">')]:
                async with client.get(base + path) as response:
                    assert response.status == 200, path
                    body = await response.text()
                    assert marker in body, path
                    if path.startswith('/mobile/'):
                        assert response.headers['Cache-Control'] == 'no-store'
                        assert 'https://example.com' not in body
            print('Session card details, client modes, and Driftty backend: passed')
            async with client.ws_connect(base + f'/s/{entry["port"] - 7690}/ws', protocols=['tty']) as ws:
                await ws.send_str(json.dumps({'AuthToken': '', 'columns': 100, 'rows': 30}))
                terminal = _Terminal(ws)
                await terminal.wait_for_output()
                notes = await _notes_after_typing(api, terminal, name)
                assert 'terminal command executed' in notes['content'], notes
                assert 'shell=5.' in notes['content'], notes
                assert 'omz=' in notes['content'] and '.oh-my-zsh' in notes['content'], notes
                print('Terminal WebSocket and notes CLI: passed')
                print('New terminal uses Zsh and Oh My Zsh: passed')
                link = await api('POST', f'/api/sessions/{name}/open', {'target': 'local', 'url': 'https://example.com'})
                assert link['status'] == 'pending'
                claim = await api('POST', f'/api/sessions/{name}/links/claim', {'id': link['id'], 'viewer': 'smoke'})
                assert claim['claimed']
                duplicate = await api('POST', f'/api/sessions/{name}/links/claim', {'id': link['id'], 'viewer': 'another'})
                assert not duplicate['claimed']
                await api('POST', f'/api/sessions/{name}/links/ack', {'id': link['id'], 'viewer': 'smoke', 'status': 'opened'})
                print('Local link acknowledgment: passed')
                await api('POST', '/api/browser', {})
                async with client.get(base + '/browser/vnc.html') as response:
                    assert response.status == 200
                async with client.ws_connect(base + '/browser/websockify', protocols=['binary']) as vnc:
                    message = await asyncio.wait_for(vnc.receive(), 5)
                    assert message.data.startswith(b'RFB '), message
                await api('POST', f'/api/sessions/{name}/open', {'target': 'remote', 'url': 'https://example.com'})
                print('Chrome launch, remote link, and VNC handshake: passed')
            await api('DELETE', '/api/browser')
        finally:
            if created:
                await api('DELETE', f'/api/sessions/{name}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:17680')
    parser.add_argument('--container', default='devbox-ci')
    parser.add_argument('--namespace')
    parser.add_argument('--deployment', default='devbox')
    asyncio.run(check(parser.parse_args()))
