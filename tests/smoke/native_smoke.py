"""Check a native macOS install (scripts/install-macos.sh) the way a user meets it: through the
`devbox` CLIs on PATH and the gateway's HTTP API on 127.0.0.1, with a fake `claude` on PATH.

CI runs it on macos-latest after the install script:

    python tests/smoke/native_smoke.py spawn      # spawn a claude session, see it in /api/sessions
    python tests/smoke/native_smoke.py survives   # after an upgrade or a crash: still there, agent still found
    python tests/smoke/native_smoke.py crash      # kill the gateway; launchd must bring it back
"""
import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mac_target_smoke import until  # noqa: E402

NAME = 'native-smoke'
PREFIX = Path.home() / 'Library/Application Support/devbox'
LABEL = 'io.github.cvillarr23.devbox'
BASE = 'http://127.0.0.1:7680'


def api(path, body=None):
    token = (PREFIX / 'data/access-token').read_text().strip()
    request = urllib.request.Request(BASE + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())


def cli(*argv):
    """Run a CLI from ~/.local/bin, as a user's shell would find it."""
    result = subprocess.run([str(Path.home() / '.local/bin' / argv[0]), *argv[1:]], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f'{" ".join(argv)} failed: {result.stderr.strip()}')
    return result.stdout


def session():
    return next((s for s in api('/api/sessions') if s['name'] == NAME), None)


def claude_found():
    entry = session()
    return entry if entry and 'claude' in entry.get('agent_names', []) else None


def zellij_live():
    out = subprocess.run(['zellij', 'list-sessions', '-s', '-n'], capture_output=True, text=True).stdout
    return NAME in out.split()


def gateway_pid():
    out = subprocess.run(['launchctl', 'list', LABEL], capture_output=True, text=True).stdout
    return next((line.split('=')[1].strip(' ;"') for line in out.splitlines() if '"PID"' in line), None)


def spawn():
    workdir = Path.home() / 'native-smoke'
    workdir.mkdir(exist_ok=True)
    print(cli('devbox', 'spawn', '--name', NAME, '--agent', 'claude', '--cwd', str(workdir), '--prompt', 'hello', '--json'))
    until('the session in /api/sessions', session)
    until('the Zellij session', zellij_live)
    print(json.dumps(until('claude in the status snapshot', claude_found, timeout=60), indent=1))
    cli('devbox-notes', '--session', NAME, 'append', 'native smoke note')
    assert 'native smoke note' in cli('devbox-notes', '--session', NAME, 'cat')
    doctor = api('/api/doctor')
    assert doctor['platform']['system'] == 'Darwin', doctor['platform']
    assert doctor['confinement'].get('sandbox') == 'seatbelt', doctor['confinement']
    assert doctor['agent_settings']['claude']['hooks'], doctor['agent_settings']


def survives():
    until('the gateway', _healthy)
    assert zellij_live(), 'the agent session died with the gateway'
    until('the session after restart', session)
    until('claude after restart', claude_found, timeout=60)


def crash():
    before = until('a running gateway', gateway_pid)
    subprocess.run(['kill', '-9', before], check=True)
    until('launchd to restart the gateway', lambda: (gateway_pid() or before) != before, timeout=60)
    survives()


def _healthy():
    try:
        with urllib.request.urlopen(BASE + '/healthz', timeout=2):
            return True
    except OSError:
        return False


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('phase', choices=('spawn', 'survives', 'crash'))
    {'spawn': spawn, 'survives': survives, 'crash': crash}[parser.parse_args().phase]()
    print('ok: ' + parser.parse_args().phase)
