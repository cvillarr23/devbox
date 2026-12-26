"""Runs the kit in a terminal of its own and answers its questions, as a person would.
usage: hand.py KIT_DIR URL TOKEN_FILE"""
import json, os, pty, select, shutil, subprocess, sys, time

kit, url, token_file = sys.argv[1:]
token = open(token_file).read().strip()
ANSWERS = [('Gateway address', url), ('Access token', token)] + [('Enter to skip', 'y')] * 6


def tool(*command):
    return subprocess.run(command, capture_output=True, text=True, timeout=20).stdout.strip()


def window_on_screen():
    """The kit's window: there is no other one on this screen. None if it hasn't opened within 30 seconds."""
    root = tool('xwininfo', '-root', '-int').split('Window id: ')[1].split()[0]
    for _ in range(30):
        found = dict(line.split('=') for line in tool('xdotool', 'mousemove', '400', '300', 'getmouselocation', '--shell').split())
        if found.get('WINDOW') not in (None, '0', root):
            return found['WINDOW']
        time.sleep(1)
    return None


def copied():
    """Selects the sample lines with Shift and the mouse, presses Ctrl+Shift+C and returns the clipboard."""
    window = window_on_screen()
    assert window, 'no window opened:\n' + tool('xwininfo', '-root', '-tree')
    time.sleep(12)  # it still attaches and prints the sample lines
    tool('xdotool', 'windowfocus', window, 'mousemove', '--window', window, '30', '8', 'keydown', 'shift', 'mousedown', '1')
    for x, y in ((200, 40), (500, 70), (700, 90)):
        tool('xdotool', 'mousemove', '--window', window, str(x), str(y))
        time.sleep(.2)
    tool('xdotool', 'mouseup', '1', 'keyup', 'shift', 'key', 'ctrl+shift+c')
    time.sleep(1)
    return tool('xclip', '-o', '-selection', 'clipboard')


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
            if len(waiting) == 6 and shutil.which('xdotool'):
                clipboard.append(copied())
            os.write(terminal, waiting.pop(0)[1].encode() + b'\r')
    return output, waiting


clipboard = []
output, waiting = run()
answers = json.load(open(kit + '/results.json')).get('checklist', {})
print(output[-1500:].replace(token, '[token]'))
assert token not in output, 'the kit shows the token'
assert not waiting, f'never asked: {waiting[0][0]}'
assert list(answers.values()) == ['y'] * 6, answers
if clipboard:
    print('copied:', clipboard[0][:200])
    assert '日本語' in clipboard[0], 'Ctrl+Shift+C did not copy the selected lines'
print('checks by hand: every answer kept')
