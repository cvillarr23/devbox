"""The devbox `pi` shim: loads the managed extension only inside a devbox session, never writes ~/.pi."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / 'bin/pi'
EXTENSION = ROOT / 'app/devbox/agents/pi_extension.js'


def fake_pi(tmp_path):
    """A real Pi stand-in that records the argv and bridge env the shim hands it."""
    log = tmp_path / 'pi.log'
    exe = tmp_path / 'pi'
    exe.write_text(f'#!{sys.executable}\nimport json, os, sys\n'
                   f'open({str(log)!r}, "w").write(json.dumps({{"argv": sys.argv[1:], '
                   '"bridge": os.environ.get("DEVBOX_PI_BRIDGE")}))\n')
    exe.chmod(0o755)
    return exe, log


def env(tmp_path, real_pi, **extra):
    base = {
        'PATH': f'{WRAPPER.parent}:{real_pi.parent}:{Path(sys.executable).parent}:/usr/bin:/bin',
        'HOME': str(tmp_path / 'home'),
        'PI_CODING_AGENT_DIR': str(tmp_path / 'pi-agent'),
        'DEVBOX_STATE_DIR': str(tmp_path / 'state'),
    }
    base.update(extra)
    return {k: v for k, v in base.items() if v is not None}


def run(real_pi, log, args, env):
    done = subprocess.run([str(WRAPPER), *args], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return json.loads(log.read_text())


def test_inside_a_devbox_session_the_shim_loads_the_managed_extension_and_bridge(tmp_path):
    real_pi, log = fake_pi(tmp_path)
    got = run(real_pi, log, ['--continue', 'hi'],
              env(tmp_path, real_pi, DEVBOX_SESSION='s1', ZELLIJ_PANE_ID='3'))
    assert got['argv'] == ['--extension', str(EXTENSION), '--continue', 'hi']
    bridge = json.loads(got['bridge'])
    assert bridge[1] == str(ROOT / 'app/devbox-status')


def test_outside_a_devbox_session_standalone_pi_is_untouched(tmp_path):
    real_pi, log = fake_pi(tmp_path)
    got = run(real_pi, log, ['--continue', 'hi'], env(tmp_path, real_pi))
    assert got == {'argv': ['--continue', 'hi'], 'bridge': None}


def test_the_shim_keeps_an_existing_extension_and_bridge(tmp_path):
    real_pi, log = fake_pi(tmp_path)
    got = run(real_pi, log, ['--extension', str(EXTENSION), '--model', 'x'],
              env(tmp_path, real_pi, DEVBOX_SESSION='s1', ZELLIJ_PANE_ID='3',
                  DEVBOX_PI_BRIDGE='["keep"]'))
    assert got == {'argv': ['--extension', str(EXTENSION), '--model', 'x'], 'bridge': '["keep"]'}


def test_the_shim_does_not_recurse_when_it_is_the_only_pi(tmp_path):
    env_ = env(tmp_path, tmp_path / 'no-pi')
    env_['PATH'] = str(WRAPPER.parent)
    done = subprocess.run([str(WRAPPER)], env=env_, capture_output=True, text=True)
    assert done.returncode != 0 and 'pi' in done.stderr
