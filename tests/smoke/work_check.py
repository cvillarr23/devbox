#!/usr/bin/env python3
"""Check a running work-profile compose (compose.work.yaml + tests/smoke/work/compose.ci.yaml).

- Each tool a session runs reaches https://fake.internal:8443 through the proxy and
  trusts the fake CA. The fake server is reachable only through the proxy.
- The login directories are separate volumes of the devbox-work project, owned by
  UID 1000, and what is written there survives `docker compose down` and `up`.

Run from the repo root with the same environment as `docker compose up`.
"""
import argparse
import json
import os
import subprocess
import sys

FAKE = 'https://fake.internal:8443'
CREDENTIALS = {
    '/home/devbox/.claude/.credentials.json': 'claude',
    '/home/devbox/.codex/auth.json': 'codex',
    '/home/devbox/.config/gh/hosts.yml': 'gh',
    '/home/devbox/.claude.json': 'home',
}
# Runs a command with the devbox server's environment, which every session inherits;
# `docker exec` alone does not get what the entrypoint exported.
AS_SESSION = r'''
import subprocess, sys
pid = subprocess.run(['pgrep', '-of', 'app/server.py'], capture_output=True, text=True, check=True).stdout.split()[0]
env = dict(item.split('=', 1) for item in open(f'/proc/{pid}/environ').read().split('\0') if '=' in item)
sys.exit(subprocess.run(sys.argv[1:], env=env, cwd='/tmp').returncode)
'''


def run(cmd, check=True, **kwargs):
    print('+', ' '.join(cmd), flush=True)
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.stdout.strip():
        print(result.stdout.rstrip())
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=sys.stderr)
    if check and result.returncode:
        raise SystemExit(f'failed ({result.returncode}): {" ".join(cmd)}')
    return result


def in_session(container, *cmd, check=True):
    return run(['docker', 'exec', container, 'python3', '-c', AS_SESSION, *cmd], check=check)


def session_env(container):
    out = in_session(container, 'python3', '-c', 'import json, os; print(json.dumps(dict(os.environ)))').stdout
    return json.loads(out.strip().splitlines()[-1])


def check_network(container, proxy):
    env = session_env(container)
    bundle = env.get('SSL_CERT_FILE', '')
    assert bundle.endswith('/ca-bundle.pem'), env
    for name in ('REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'GIT_SSL_CAINFO', 'PIP_CERT', 'NPM_CONFIG_CAFILE', 'CODEX_CA_CERTIFICATE'):
        assert env.get(name) == bundle, (name, env.get(name))
    assert env.get('NODE_EXTRA_CA_CERTS') == '/etc/devbox/ca.pem', env
    assert env.get('https_proxy') == env.get('HTTPS_PROXY') == 'http://proxy:3128', env
    assert 'localhost' in env.get('NO_PROXY', '').split(','), env
    print('session environment carries the proxy and CA settings')

    # Without the proxy, the fake server can't even be resolved: success below means the proxy was used.
    direct = in_session(container, 'curl', '--noproxy', '*', '-fsS', '--max-time', '10', f'{FAKE}/ok', check=False)
    assert direct.returncode != 0, 'fake server reachable without the proxy'
    in_session(container, 'curl', '-fsS', f'{FAKE}/ok')
    in_session(container, 'python3', '-c', f'import urllib.request; urllib.request.urlopen("{FAKE}/ok").read()')
    in_session(container, 'node', '-e', f'''
require("https").get("{FAKE}/ok", r => {{ process.exit(r.statusCode === 200 ? 0 : 1); }})
  .on("error", e => {{ console.error(e.message); process.exit(1); }});''')
    in_session(container, 'git', 'ls-remote', f'{FAKE}/repo.git')
    in_session(container, 'npm', 'ping', '--registry', f'{FAKE}/')
    in_session(container, '/opt/venv/bin/python', '-m', 'pip', 'index', 'versions', 'demo',
               '--index-url', f'{FAKE}/simple/', '--disable-pip-version-check')
    tunnels = run(['docker', 'logs', proxy]).stdout.count('CONNECT fake.internal:8443')
    assert tunnels >= 6, f'expected a proxy tunnel per client, saw {tunnels}'
    print(f'curl, python, node, git, npm and pip reached {FAKE} through the proxy ({tunnels} tunnels)')


def check_credentials(container, compose):
    for path in sorted({os.path.dirname(p) for p in CREDENTIALS}):
        owner = run(['docker', 'exec', container, 'stat', '-c', '%u', path]).stdout.strip()
        assert owner == '1000', f'{path} is owned by {owner}'
    for path, volume in CREDENTIALS.items():
        run(['docker', 'exec', container, 'sh', '-c', f'printf %s {volume}-login > {path}.ci && chmod 600 {path}.ci'])
    names = set(run(['docker', 'volume', 'ls', '--format', '{{.Name}}']).stdout.split())
    for volume in ('home', 'claude', 'codex', 'gh', 'state'):
        assert f'devbox-work_{volume}' in names, f'missing volume devbox-work_{volume}'
    run([*compose, 'down'])
    run([*compose, 'up', '-d', '--wait'])
    for path, volume in CREDENTIALS.items():
        got = run(['docker', 'exec', container, 'cat', f'{path}.ci']).stdout
        assert got == f'{volume}-login', f'{path} lost across down/up: {got!r}'
    print('login directories are owned by 1000 and survive docker compose down/up')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--container', default='devbox-work-ci')
    parser.add_argument('--proxy', default='devbox-work-ci-proxy')
    parser.add_argument('--compose', default='docker compose -f compose.work.yaml -f tests/smoke/work/compose.ci.yaml')
    args = parser.parse_args()
    check_network(args.container, args.proxy)
    check_credentials(args.container, args.compose.split())
    print('work profile check passed')


if __name__ == '__main__':
    main()
