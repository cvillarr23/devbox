"""Check that the image's Python starts from cached bytecode: an attach must not compile devbox again.

The code is root-owned, so what the build did not compile, or compiled before a file's time changed, is compiled
on every start. CI runs it inside the built image:

    docker exec -i devbox-ci python3 - < tests/smoke/bytecode_check.py
    python tests/smoke/bytecode_check.py <app folder>          # any other copy of app/
"""
import re
import subprocess
import sys

# What a terminal attach imports: always, to create a session, and for a remote target.
MODULES = 'devbox.cli.terminal, devbox.runtime.spawn, devbox.store.environments'


def main(app):
    code = 'import sys; sys.path.insert(0, %r); import %s' % (app, MODULES)
    said = subprocess.run([sys.executable, '-B', '-v', '-c', code], capture_output=True, text=True, check=True).stderr
    # -v names the .py when it compiles one, and the quoted .pyc when it loads one.
    compiled = re.findall(r'^# code object from (%s/\S+\.py)$' % re.escape(app), said, re.MULTILINE)
    cached = re.findall(r"^# code object from '%s/\S+\.pyc'$" % re.escape(app), said, re.MULTILINE)
    assert not compiled, 'compiled on import: ' + ' '.join(compiled)
    assert cached, 'no devbox module was imported from ' + app
    print('bytecode: %d devbox modules loaded from cache, none compiled' % len(cached))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else '/opt/devbox/app')
