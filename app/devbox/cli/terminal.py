#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
from devbox.store import environments
from devbox.runtime import spawn

entry = json.loads((Path(os.environ['DEVBOX_STATE_DIR']) / 'runtime.json').read_text())[sys.argv[1]]
# The gateway adds `watch` to show the session read-only. Any other argument is ignored.
watching = sys.argv[2:] == ['watch']
if watching and entry['target']['type'] == 'local':
    sys.exit(spawn.run_watcher(entry['name']))
elif entry['target']['type'] == 'local':
    # Match remote helper's fixed config path without modifying mounted home.
    name = entry['name']
    spawn.enter_cwd(entry['cwd'])
    for key in [k for k in os.environ if k.startswith(spawn.TELEMETRY_ENV_PREFIX)]:
        del os.environ[key]
    os.environ.update(DEVBOX_SESSION=name, BROWSER=spawn.devbox_open(), SHELL=os.environ.get('SHELL') or '/bin/zsh')
    spawn.color_env(os.environ)
    spawn.chrome_device_env(os.environ)
    args = spawn.terminal_command(name, str(spawn.default_layout()))
    os.execvp(args[0], args)
else:
    helper_args = ('watch', entry['name']) if watching else ('attach', entry['name'], entry['cwd'])
    command = environments.transport(entry['target'], environments.helper_command(entry['target'], *helper_args), tty=True)
    os.execvp(command[0], command)
