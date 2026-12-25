#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
from devbox.store import environments
from devbox.remote import remote
from devbox.runtime import spawn

entry = json.loads((Path(os.environ['DEVBOX_STATE_DIR']) / 'runtime.json').read_text())[sys.argv[1]]
if entry['target']['type'] == 'local':
    # Match remote helper's fixed config path without modifying mounted home.
    name = entry['name']
    spawn.enter_cwd(entry['cwd'])
    os.environ.update(DEVBOX_SESSION=name, BROWSER=spawn.devbox_open(), SHELL=os.environ.get('SHELL') or '/bin/zsh')
    spawn.color_env(os.environ)
    spawn.chrome_device_env(os.environ)
    spawned = spawn.store.read_spawn(name)
    spawn.autocompact_env(os.environ, spawned)
    spawn.suggestion_env(os.environ, spawned)
    args = spawn.terminal_command(name, str(spawn.default_layout()))
    os.execvp(args[0], args)
else:
    command = environments.transport(entry['target'], environments.helper_command(entry['target'], 'attach', entry['name'], entry['cwd']), tty=True)
    os.execvp(command[0], command)
