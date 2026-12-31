"""Pi lifecycle records: process detection, pane/resume state and signal mapping."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_process, agent_state, lifecycle  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402

ME = os.getpid()


def dead_pid():
    proc = subprocess.Popen(['true'])
    proc.wait()
    return proc.pid


class PiArgvTest(unittest.TestCase):
    def test_pi_executable_and_node_launcher_are_recognized(self):
        assert agent_process.agent_for_argv(['pi']) == 'pi'
        assert agent_process.agent_for_argv(['/home/me/.pi/agent/bin/pi']) == 'pi'
        assert agent_process.agent_for_argv(['node', '/usr/lib/node_modules/@earendil-works/pi-coding-agent/dist/cli.js']) == 'pi'
        assert agent_process.agent_for_argv(['node', '/opt/pi/node_modules/.bin/pi']) == 'pi'
        assert agent_process.agent_for_argv(['/home/me/.pi/agent/install/bin/pi']) == 'pi'
        assert agent_process.agent_for_argv(['node', '/opt/other/cli.js']) is None
        assert agent_process.agent_for_argv([]) is None
        assert agent_process.agent_for_argv(['pi', '--managed-daemon']) is None
        assert agent_process.agent_for_argv(['claude', 'app-server']) is None

    def test_print_and_rpc_pi_processes_are_helpers_not_the_pane_agent(self):
        for argv in (['pi', '-p', 'hi'], ['pi', '--print', 'hi'], ['pi', '--mode', 'json'],
                     ['pi', '--mode=rpc'], ['pi', '--mode', 'text']):
            assert agent_process._pi_helper(argv), argv
        for argv in (['pi'], ['pi', '--mode', 'interactive'], ['pi', '--mode', 'other']):
            assert not agent_process._pi_helper(argv), argv

    def test_resumed_id_reads_pi_session_flags_and_freshness(self):
        assert agent_process._resumed(['pi', '--session', 'abc-123'], 'pi') == 'abc-123'
        assert agent_process._resumed(['pi', '--session-id=def.456'], 'pi') == 'def.456'
        assert agent_process._resumed(['pi', '--session-id', 'id1'], 'pi') == 'id1'
        assert agent_process._resumed(['pi', '--session', '--model', 'x'], 'pi') == ''
        assert agent_process._pi_fresh(['pi']) is True
        for flag in ('--session', '--resume', '-r', '--continue', '-c', '--fork'):
            assert agent_process._pi_fresh(['pi', flag, 'abc']) is False, flag
            assert agent_process._pi_fresh(['pi', flag + '=abc']) is False, flag


class PiProcessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, DEVBOX_PROC_ROOT=str(self.root / 'proc'),
                              DEVBOX_STATE_DIR=str(self.root / 'state'), HOME=str(self.root / 'home'),
                              DEVBOX_CONFIG=str(self.root / 'none.toml'),
                              PI_CODING_AGENT_DIR=str(self.root / 'pi-agent'))
        self.env.start()
        (self.root / 'proc').mkdir()
        store.ensure_uid('work', create=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def process(self, pid, argv, session='work', pane='0', start=100):
        folder = self.root / 'proc' / str(pid)
        folder.mkdir(exist_ok=True)
        (folder / 'cmdline').write_bytes(('\0'.join(argv) + '\0').encode())
        (folder / 'environ').write_bytes(f'ZELLIJ_SESSION_NAME={session}\0ZELLIJ_PANE_ID={pane}\0'.encode())
        (folder / 'cwd').symlink_to('/workspace')
        fields = ['S', '1'] + ['0'] * 17 + [str(start)]
        (folder / 'stat').write_text(f'{pid} (pi) ' + ' '.join(fields))

    def test_pi_process_appears_without_the_extension_reporting(self):
        self.process(123, ['pi', '--session', 'abc-123'])
        status = agent_state.session_status('work')
        agent = status['agents'][0]
        self.assertEqual((status['state'], agent['agent'], agent['source'], agent['session_id']),
                         ('idle', 'pi', 'process', 'abc-123'))
        self.assertEqual(agent['pane'], '0')

    def test_a_manual_pi_process_is_woken_by_an_urgent_message(self):
        from devbox.messaging import messages
        self.process(123, ['pi', '--session', 'abc-123'])
        messages.deliver('work', {'session': 'pm', 'pane': '2'}, None, 'question', 'wake up', urgent=True)
        typed = []
        later = time.time() + messages.NUDGE_AFTER + 1
        self.assertEqual(messages.nudge_due('work', lambda: agent_state.session_status('work'),
                                            lambda *a: typed.append(a), now=later), ['0'])
        for _ in range(50):
            if typed:
                break
            time.sleep(0.01)
        self.assertEqual(typed, [('work', '0', '1 devbox message from pm (question): run devbox-msg inbox --unread')])

    def test_print_rpc_and_nested_pi_processes_are_ignored(self):
        self.process(121, ['pi', '--mode', 'rpc'])
        self.process(122, ['pi', '-p', 'subagent'])
        self.process(123, ['node', '/usr/lib/node_modules/@earendil-works/pi-coding-agent/dist/cli.js',
                           '--mode', 'json', '-p', '--no-session'])
        self.assertEqual(agent_process.processes(), [])

    def test_node_launcher_and_native_child_are_one_process(self):
        self.process(123, ['node', '/usr/lib/node_modules/@earendil-works/pi-coding-agent/dist/cli.js'], start=100)
        self.process(124, ['pi'], start=200)
        self.assertEqual([p['pid'] for p in agent_process.processes()], [124])

    def test_fresh_pi_versus_resumed_flags(self):
        self.process(123, ['pi', '--session', 'abc-123'], start=100)
        self.process(124, ['pi', '--continue'], pane='1', start=100)
        self.process(125, ['pi'], pane='2', start=100)
        self.process(126, ['pi', '--fork', 'abc-123'], pane='3', start=100)
        by_pane = {p['pane']: p for p in agent_process.processes()}
        self.assertEqual((by_pane['0']['fresh'], by_pane['0']['resumed']), (False, 'abc-123'))
        self.assertEqual((by_pane['1']['fresh'], by_pane['1']['resumed']), (False, ''))
        self.assertEqual(by_pane['2']['fresh'], True)
        self.assertEqual(by_pane['3']['fresh'], False)

    def test_dead_pi_pane_record_is_pruned(self):
        event = lifecycle.parse({'v': 1, 'kind': 'turn_start', 'session_id': 'abc-123'})
        agent_state.record_lifecycle_event('work', '0', 'pi', event, dead_pid())
        self.assertEqual(agent_state.session_status('work')['agents'], [])
        self.assertFalse(os.path.exists(os.path.join(store.session_dir('work'), 'agents', '0.json')))


class PiStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, DEVBOX_STATE_DIR=self.tmp.name, HOME=os.path.join(self.tmp.name, 'home'),
                              PI_CODING_AGENT_DIR=os.path.join(self.tmp.name, 'pi-agent'))
        self.env.start()
        store.ensure_uid('s1', create=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def event(self, kind, pane='0', pid=ME, **fields):
        event = lifecycle.parse({'v': 1, 'kind': kind, 'session_id': 'abc-123', 'cwd': '/repo',
                                 'transcript_path': '/tmp/pi.jsonl', **fields})
        agent_state.record_lifecycle_event('s1', pane, 'pi', event, pid)

    def resume(self):
        return json.loads(Path(store.session_dir('s1'), 'resume.json').read_text())

    def test_lifecycle_events_update_pane_record_signals_and_resume(self):
        self.event('session_start', model='openrouter/model-a')
        agent = agent_state.session_status('s1')['agents'][0]
        self.assertEqual((agent['agent'], agent['state'], agent['source'], agent['session_id'], agent['cwd']),
                         ('pi', 'idle', 'extension', 'abc-123', '/repo'))
        self.assertEqual(self.resume()['agent'], 'pi')
        self.assertEqual(self.resume()['session_id'], 'abc-123')
        self.assertEqual(self.resume()['model'], 'openrouter/model-a')
        self.event('turn_start', model='openrouter/model-a')
        self.assertEqual(agent_state.session_status('s1')['state'], 'working')
        self.event('tool_start', tool='bash')
        self.event('tool_end', tool='bash', failed=True, error='exit 1')
        agent_state.record_hook_signal('s1', '0', 'pi', lifecycle.signal_payload(
            lifecycle.parse({'v': 1, 'kind': 'tool_end', 'session_id': 'abc-123', 'tool': 'bash',
                             'failed': True, 'error': 'exit 1'})))
        signals = json.loads(Path(store.session_dir('s1'), 'agents', '0.signals.json').read_text())
        self.assertEqual(signals['session_id'], 'abc-123')
        self.assertEqual(signals['failures']['count'], 1)
        self.event('compact', reason='manual')
        self.event('turn_end', outcome='completed', summary='all done')
        self.assertEqual(agent_state.session_status('s1')['state'], 'done')
        self.assertEqual(self.resume()['session_id'], 'abc-123')

    def test_aborted_turn_reads_idle_and_session_end_removes_the_pane(self):
        self.event('turn_start')
        self.event('turn_end', outcome='aborted')
        self.assertEqual(agent_state.session_status('s1')['state'], 'idle')
        self.event('session_end')
        self.assertEqual(agent_state.session_status('s1')['agents'], [])
        self.assertFalse(Path(store.session_dir('s1'), 'agents', '0.json').exists())
        self.assertEqual(self.resume()['session_id'], 'abc-123')

    def test_model_change_updates_resume_without_changing_the_state(self):
        self.event('turn_start', model='openrouter/old')
        self.event('model', model='openrouter/new')
        agent = agent_state.session_status('s1')['agents'][0]
        self.assertEqual(agent['state'], 'working')
        self.assertEqual(self.resume()['model'], 'openrouter/new')
        self.event('model', model='openrouter/other', session_id='different')
        self.assertEqual(self.resume()['model'], 'openrouter/new')

    def test_invalid_pane_or_agent_is_refused(self):
        event = lifecycle.parse({'v': 1, 'kind': 'turn_start'})
        with self.assertRaises(ValueError):
            agent_state.record_lifecycle_event('s1', '../0', 'pi', event, ME)
        with self.assertRaises(ValueError):
            agent_state.record_lifecycle_event('s1', '0', 'gemini', event, ME)

    def test_recording_after_the_session_folder_archived_does_not_recreate_it(self):
        folder = Path(store.session_dir('s1'))
        folder.rename(folder.with_name('s1-gone'))
        event = lifecycle.parse({'v': 1, 'kind': 'turn_start'})
        with self.assertRaises(FileNotFoundError):
            agent_state.record_lifecycle_event('s1', '0', 'pi', event, ME)
        self.assertFalse(Path(store.session_dir('s1')).exists())
