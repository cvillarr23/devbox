"""HTTPS server with a fake-CA certificate for the work-profile CI check.

Serves what each client in tests/smoke/work_check.py asks for: /ok, an npm ping, a pip
simple index and a dumb-HTTP git repository.
"""
import http.server
import os
import ssl
import subprocess
import sys
from pathlib import Path

CERTS = Path(sys.argv[1])
ROOT = Path('/tmp/fake-www')


def build_tree():
    (ROOT / '-').mkdir(parents=True, exist_ok=True)
    (ROOT / 'ok').write_text('ok\n')
    (ROOT / '-/ping').write_text('{}\n')
    (ROOT / 'simple/demo').mkdir(parents=True, exist_ok=True)
    (ROOT / 'simple/demo/index.html').write_text('<a href="demo-1.0.tar.gz">demo-1.0.tar.gz</a>\n')
    work = Path('/tmp/fake-src')
    env = {**os.environ, 'GIT_AUTHOR_NAME': 'ci', 'GIT_AUTHOR_EMAIL': 'ci@example.invalid',
           'GIT_COMMITTER_NAME': 'ci', 'GIT_COMMITTER_EMAIL': 'ci@example.invalid'}
    for cmd in (['git', 'init', '-q', '-b', 'main', str(work)],
                ['git', '-C', str(work), 'commit', '-q', '--allow-empty', '-m', 'fake'],
                ['git', 'clone', '-q', '--bare', str(work), str(ROOT / 'repo.git')],
                ['git', '-C', str(ROOT / 'repo.git'), 'update-server-info']):
        subprocess.run(cmd, check=True, env=env)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def translate_path(self, path):
        # npm sends /-/ping?write=true; serve the file regardless of the query.
        return super().translate_path(path.split('?', 1)[0])

    def log_message(self, fmt, *args):
        print(f'{self.command} {self.path} -> {args[1] if len(args) > 1 else ""}', flush=True)


build_tree()
server = http.server.ThreadingHTTPServer(('0.0.0.0', 8443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(CERTS / 'server.pem', CERTS / 'server.key')
server.socket = context.wrap_socket(server.socket, server_side=True)
print('fake server listening on 8443', flush=True)
server.serve_forever()
