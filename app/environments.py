"""Validated deployment targets and argument-only remote transports."""
import asyncio
import json
import os
import re
import shlex
import tempfile
from pathlib import Path

import yaml

import settings_registry

NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')
HELPER = '.local/share/devbox/remote.py'


def default_name(targets):
    """The environment for new top-level sessions: the general.default_environment setting
    (DEVBOX_DEFAULT_ENVIRONMENT, else local.toml), else local."""
    name = settings_registry.get('general.default_environment') or 'local'
    if name not in targets:
        raise ValueError('default environment %s (DEVBOX_DEFAULT_ENVIRONMENT or general.default_environment) is not in the environments file (have: %s)' % (name, ', '.join(targets)))
    return name


def load(path=None):
    path = path or os.environ.get('DEVBOX_ENVIRONMENTS', '/etc/devbox/environments.yaml')
    raw = yaml.safe_load(Path(path).read_text()) if Path(path).exists() else {}
    targets = (raw or {}).get('environments', {})
    if not isinstance(targets, dict):
        raise ValueError('environments must be a mapping')
    result = {'local': {'type': 'local'}}
    for name, config in targets.items():
        if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(config, dict):
            raise ValueError('invalid environment name or configuration')
        kind = config.get('type')
        required = {'local': (), 'ssh': ('host',), 'kubernetes': ('namespace', 'selector', 'container')}
        if kind not in required:
            raise ValueError(f'{name}: unknown environment type')
        optional = ('context',) if kind == 'kubernetes' else ()
        for key in required[kind] + optional:
            if key in optional and config.get(key) is None:
                continue
            value = config.get(key)
            if not isinstance(value, str) or not value or value.startswith('-') or '\n' in value or '\0' in value:
                raise ValueError(f'{name}: invalid {key}')
        for key in ('auto_bootstrap', 'claude_remote_control', 'claude_in_chrome'):
            if not isinstance(config.get(key, False), bool):
                raise ValueError(f'{name}: {key} must be true or false')
        path = config.get('path', [])
        if (kind == 'local' and path) or not isinstance(path, list) or not all(
                isinstance(d, str) and d.startswith('/') and not any(c in d for c in ':\n\0') for d in path):
            raise ValueError(f'{name}: path must be a list of absolute directories on the target')
        result[name] = dict(config)
    return result


async def run(argv, data=None, timeout=20):
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE,
                                               stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except BaseException:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors='replace')[-2000:] or f'{argv[0]} exited {proc.returncode}')
    return out


SA_DIR = Path('/var/run/secrets/kubernetes.io/serviceaccount')
_incluster_kubeconfig = None


def _incluster_args():
    """Explicit in-cluster kubectl flags that never read KUBECONFIG or ~/.kube/config."""
    global _incluster_kubeconfig
    host, port = os.environ.get('KUBERNETES_SERVICE_HOST'), os.environ.get('KUBERNETES_SERVICE_PORT')
    if not host or not port:
        raise ValueError('In-cluster kubernetes environment needs KUBERNETES_SERVICE_HOST and KUBERNETES_SERVICE_PORT')
    token, ca = SA_DIR / 'token', SA_DIR / 'ca.crt'
    if not token.is_file() or not ca.is_file():
        raise ValueError(f'In-cluster kubernetes environment needs the ServiceAccount token mounted at {SA_DIR} '
                         '(automountServiceAccountToken: true or a projected token)')
    if _incluster_kubeconfig is None or not _incluster_kubeconfig.is_file():
        server = f'https://[{host}]:{port}' if ':' in host else f'https://{host}:{port}'
        doc = {'apiVersion': 'v1', 'kind': 'Config', 'current-context': 'in-cluster',
               'clusters': [{'name': 'in-cluster', 'cluster': {'server': server, 'certificate-authority': str(ca)}}],
               'users': [{'name': 'in-cluster', 'user': {'tokenFile': str(token)}}],
               'contexts': [{'name': 'in-cluster', 'context': {'cluster': 'in-cluster', 'user': 'in-cluster'}}]}
        directory = Path(tempfile.mkdtemp(prefix='devbox-kube-'))
        _incluster_kubeconfig = directory / 'config'
        _incluster_kubeconfig.write_text(json.dumps(doc))
    return ['--kubeconfig', str(_incluster_kubeconfig)]


def _context_args(config):
    # Without a context, never fall back to a kubeconfig that happens to be present.
    return ['--context', config['context']] if config.get('context') else _incluster_args()


async def resolve(config):
    config = dict(config)
    if config['type'] == 'kubernetes':
        out = await run(['kubectl', *_context_args(config), '-n', config['namespace'],
                         'get', 'pods', '-l', config['selector'], '-o', 'json'])
        pods = [p for p in json.loads(out)['items'] if not p['metadata'].get('deletionTimestamp')
                and p.get('status', {}).get('phase') == 'Running'
                and any(c.get('name') == config['container'] and c.get('ready')
                        for c in p.get('status', {}).get('containerStatuses', []))]
        if len(pods) != 1:
            raise ValueError(f'Expected one ready target pod, found {len(pods)}; narrow the selector')
        config.update(pod=pods[0]['metadata']['name'], pod_uid=pods[0]['metadata']['uid'])
    return config


def transport(config, command, tty=False):
    if config['type'] == 'ssh':
        return ['ssh', '-tt' if tty else '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=2',
                config['host'], shlex.join(command)]
    if config['type'] == 'kubernetes':
        return ['kubectl', *_context_args(config), '-n', config['namespace'],
                'exec', '-it' if tty else '-i', config['pod'], '-c', config['container'], '--', *command]
    return command


def with_path(config, command):
    """Run command with the environment's `path` directories ahead of PATH on the target.

    A non-interactive SSH login gets only the system PATH; on a Mac that misses Homebrew's
    python3, zellij and agent CLIs. The directories are an argument, never shell text."""
    if not config.get('path'):
        return command
    return ['sh', '-c', 'PATH="$1:$PATH"; export PATH; shift; exec "$@"', 'devbox', ':'.join(config['path']), *command]


def helper_command(config, *args):
    # The fixed shell fragment expands HOME remotely, independent of remote cwd.
    return with_path(config, ['sh', '-c', 'exec python3 "$HOME/.local/share/devbox/remote.py" "$@"', 'devbox', *args])
