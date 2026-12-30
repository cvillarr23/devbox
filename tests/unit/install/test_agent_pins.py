import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3] / 'app'
sys.path.insert(0, str(ROOT))
from devbox.install import bootstrap
from devbox.install import diagnostics


class AgentPinsTest(unittest.TestCase):
    def test_managed_install_disables_agent_self_update(self):
        real = bootstrap.Path
        with tempfile.TemporaryDirectory() as tmp:
            redirect = lambda p, *a: real(tmp + p) if str(p).startswith('/etc') else real(p, *a)
            with patch.object(bootstrap, 'Path', side_effect=redirect):
                bootstrap.install_hooks(real(ROOT), tmp, managed=True)
            claude = json.loads(real(tmp, 'etc/claude-code/managed-settings.json').read_text())
            self.assertEqual(claude['env']['DISABLE_AUTOUPDATER'], '1')
            self.assertEqual(claude['env']['CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION'], 'false')
            self.assertIn('check_for_update_on_startup = false', real(tmp, 'etc/codex/config.toml').read_text())

    def test_managed_codex_hooks_include_the_subagent_and_compaction_events(self):
        real = bootstrap.Path
        with tempfile.TemporaryDirectory() as tmp:
            redirect = lambda p, *a: real(tmp + p) if str(p).startswith('/etc') else real(p, *a)
            with patch.object(bootstrap, 'Path', side_effect=redirect):
                bootstrap.install_hooks(real(ROOT), tmp, managed=True)
            hooks = tomllib.loads(real(tmp, 'etc/codex/requirements.toml').read_text())['hooks']
        events = {name for name in hooks if isinstance(hooks[name], list)}
        self.assertEqual(events, set(bootstrap.CODEX_EVENTS))
        self.assertLessEqual({'SubagentStart', 'SubagentStop', 'PreCompact'}, events)
        self.assertIn('devbox-status', hooks['PreCompact'][0]['hooks'][0]['command'])

    def test_managed_settings_stay_readable_by_the_agent_user(self):
        """Root writes them at container start; claude runs as devbox and must read them, even over a 0600 file."""
        real = bootstrap.Path
        with tempfile.TemporaryDirectory() as tmp:
            redirect = lambda p, *a: real(tmp + p) if str(p).startswith('/etc') else real(p, *a)
            managed = real(tmp, 'etc/claude-code/managed-settings.json')
            with patch.object(bootstrap, 'Path', side_effect=redirect):
                bootstrap.install_hooks(real(ROOT), tmp, managed=True)
                self.assertEqual(managed.stat().st_mode & 0o777, 0o644)
                managed.chmod(0o600)
                managed.write_text('{}')
                bootstrap.install_hooks(real(ROOT), tmp, managed=True)
            self.assertEqual(managed.stat().st_mode & 0o777, 0o644)

    def test_report_flags_stale_agent_pin(self):
        state = {'installed': False, 'executable': '', 'version': '', 'supported': False,
                 'extension': '', 'extension_version': 1, 'problem': 'Pi is not installed'}
        real_executable = diagnostics._executable
        with patch.object(diagnostics, 'latest_version', return_value='9.9.9'), \
                patch.object(diagnostics.pi_install, 'check', return_value=state), \
                patch.object(diagnostics.pi_models, 'providers_report', return_value=[]), \
                patch.object(diagnostics, '_executable',
                             side_effect=lambda name: None if name == 'pi' else real_executable(name)):
            tools = diagnostics.report()['tools']
        for name in ('claude', 'codex'):
            if tools[name].get('version'):
                self.assertEqual(tools[name]['latest'], '9.9.9')
                self.assertTrue(tools[name]['stale'])

    def test_latest_version_ignores_failed_npm_view(self):
        failed = subprocess.CompletedProcess([], 1, stdout='9.9.9\n', stderr='error')
        ok = subprocess.CompletedProcess([], 0, stdout='9.9.9\n', stderr='')
        with patch.object(diagnostics.shutil, 'which', return_value='/usr/bin/npm'):
            with patch.object(diagnostics.subprocess, 'run', return_value=failed):
                self.assertIsNone(diagnostics.latest_version('pkg'))
            with patch.object(diagnostics.subprocess, 'run', return_value=ok):
                self.assertEqual(diagnostics.latest_version('pkg'), '9.9.9')


if __name__ == '__main__':
    unittest.main()
