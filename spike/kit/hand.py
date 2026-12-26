"""Runs the kit in a terminal of its own and answers its questions, as a person would.
usage: hand.py KIT_DIR URL TOKEN_FILE"""
import json, os, pty, select, sys, time

kit, url, token_file = sys.argv[1:]
token = open(token_file).read().strip()
ANSWERS = [('Gateway address', url), ('Access token', token)] + [('Enter to skip', 'y')] * 6


def run():
    """The kit's whole output, once it ends or five minutes have passed."""
    pid, terminal = pty.fork()
    if pid == 0:
        os.environ.update(KIT_STEPS='raw', KIT_QUICK='1')
        os.execv(kit + '/kit', ['kit', 'tauri-webgl'])
    waiting, seen, output, end = list(ANSWERS), '', '', time.time() + 300
    while time.time() < end:
        if not select.select([terminal], [], [], 1)[0]:
            continue
        try:
            data = os.read(terminal, 65536)
        except OSError:
            data = b''
        if not data:
            break
        output += data.decode(errors='replace')
        seen += data.decode(errors='replace')
        if waiting and waiting[0][0] in seen:
            seen = ''
            time.sleep(3 if len(waiting) == 6 else .3)  # the first question comes with a window that is still opening
            os.write(terminal, waiting.pop(0)[1].encode() + b'\r')
    return output, waiting


output, waiting = run()
answers = json.load(open(kit + '/results.json')).get('checklist', {})
print(output[-1500:].replace(token, '[token]'))
assert token not in output, 'the kit shows the token'
assert not waiting, f'never asked: {waiting[0][0]}'
assert list(answers.values()) == ['y'] * 6, answers
print('checks by hand: every answer kept')
