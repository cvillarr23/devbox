#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

from devbox.runtime import attach


def main(name, rest):
    entry = json.loads((Path(os.environ['DEVBOX_STATE_DIR']) / 'runtime.json').read_text())[name]
    # The gateway adds `watch` to show the session read-only. Any other argument is ignored.
    watching = rest == ['watch']
    if entry['target']['type'] != 'local':
        _exec(_relay_command(entry, watching))
    elif watching:
        sys.exit(attach.run_watcher(entry['name']))
    else:
        _prepare_client(entry)
        _exec(_local_command(entry['name']))


def _prepare_client(entry):
    """Give this process the directory and environment a session's Zellij client starts with."""
    attach.enter_cwd(entry['cwd'])
    for key in [k for k in os.environ if k.startswith(attach.TELEMETRY_ENV_PREFIX)]:
        del os.environ[key]
    os.environ.update(DEVBOX_SESSION=entry['name'], BROWSER=attach.devbox_open(),
                      SHELL=os.environ.get('SHELL') or '/bin/zsh')
    attach.color_env(os.environ)
    attach.chrome_device_env(os.environ)


def _local_command(name):
    """Attach to a running session at once. Creating one needs the runtime, which is slow to import."""
    if name in attach.live_sessions():
        return attach.zellij_command() + ['attach', name]
    from devbox.runtime import spawn
    return spawn.terminal_command(name, str(attach.default_layout()))


def _relay_command(entry, watching):
    """The remote helper's attach or watch, over the target's transport."""
    from devbox.store import environments
    helper_args = ('watch', entry['name']) if watching else ('attach', entry['name'], entry['cwd'])
    return environments.transport(entry['target'], environments.helper_command(entry['target'], *helper_args), tty=True)


def _exec(command):
    os.execvp(command[0], command)


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2:])
