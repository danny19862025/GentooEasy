"""Pure/mocked management tests. Never modifies host packages or snapshots."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('management', ROOT / 'scripts/system-management.py')
m = importlib.util.module_from_spec(spec)
sys.modules['management'] = m
spec.loader.exec_module(m)
spec = importlib.util.spec_from_file_location('portage_easy', ROOT / 'scripts/portage_easy.py')
portage_easy = importlib.util.module_from_spec(spec)
sys.modules['portage_easy'] = portage_easy
spec.loader.exec_module(portage_easy)


class ManagementTests(unittest.TestCase):
    def test_filesystem_detection_and_malformed_output(self):
        mount = {'target': '/', 'fstype': 'btrfs', 'source': '/dev/test', 'options': 'subvol=/@'}
        self.assertEqual(m.filesystem(lambda _: json.dumps({'filesystems': [mount]})), mount)
        for value in ['bad', '{}', '{"filesystems":[{"target":"/home"}]}']:
            with self.subTest(value=value), self.assertRaises((ValueError, m.OperationError)):
                m.filesystem(lambda _: value)

    def test_snapshot_eligibility_and_conflicts(self):
        for fs, snapper, timeshift, expected in [
            ('btrfs', True, False, 'snapper'), ('btrfs', True, True, 'conflict'),
            ('ext4', True, False, 'files'), ('xfs', False, False, 'files'),
            ('unknown', False, False, 'files'), ('ext4', False, True, 'timeshift')]:
            self.assertEqual(m.snapshot_backend({'fstype': fs}, snapper, timeshift), expected)

    def test_snapshot_unavailable_explains_what_to_install(self):
        self.assertIsNone(m.snapshot_unavailable({'fstype': 'btrfs'}, 'snapper'))
        self.assertIsNone(m.snapshot_unavailable({'fstype': 'ext4'}, 'timeshift'))
        ext4 = m.snapshot_unavailable({'fstype': 'ext4'}, 'files')
        self.assertIn('ext4', ext4)
        self.assertIn('Timeshift', ext4)
        self.assertIn('RSYNC', ext4)
        self.assertIn('snapper', m.snapshot_unavailable({'fstype': 'btrfs'}, 'files'))
        self.assertIn('Both Snapper and Timeshift', m.snapshot_unavailable({'fstype': 'btrfs'}, 'conflict'))
        with patch.object(m, 'snapshot_context', return_value=({'fstype': 'ext4'}, 'files')):
            self.assertIn('ext4', m.dispatch({'action': 'snapshot-check'}))
            with self.assertRaisesRegex(m.OperationError, 'RSYNC'):
                m.dispatch({'action': 'snapshot'}, interactive=True)
        with patch.object(m, 'snapshot_context', return_value=({'fstype': 'btrfs'}, 'snapper')):
            self.assertEqual(m.dispatch({'action': 'snapshot-check'}), 'ok')

    def test_destination_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            self.assertEqual(m.destination(str(path / 'new')), str(path / 'new'))
            (path / 'link').symlink_to(path, target_is_directory=True)
            for value in ['/', str(Path.home()), 'relative', str(path / '../bad'), str(path), str(path / 'link/new'), 'a\x00b']:
                with self.subTest(value=value), self.assertRaises(m.OperationError):
                    m.destination(value)

    def test_update_report_shows_changes_problems_and_failures(self):
        plan = {'packages': [{'name': 'media-libs/mesa-2', 'binary': True, 'action': 'Update'}, {'name': 'app-misc/x-1', 'binary': False, 'action': 'Rebuild'}],
                'changes': {'package.use': ['media-libs/mesa vulkan']}, 'reasons': {}, 'problems': ['Conflict.'], 'download': '3 MiB', 'output': 'raw portage text'}
        with patch.object(m, 'preflight', side_effect=m.OperationError('emerge is running')), patch.object(portage_easy, 'preview', return_value=plan) as preview, \
                patch.object(portage_easy, 'config_report', return_value=''), patch.object(portage_easy, 'news', return_value=''), patch.object(m, 'optional', return_value=''):
            text = m.updates()
            for part in ['Not ready: emerge is running', '1 ready-made, 1 built on this computer', 'Update: media-libs/mesa-2', 'media-libs/mesa vulkan', 'Conflict.', 'raw portage text']:
                self.assertIn(part, text)
            preview.side_effect = m.OperationError('network failed')
            self.assertIn('Preview unavailable: network failed', m.updates())

    def test_running_package_tools_and_disk_space(self):
        def running(line):
            return lambda _: 'init\n' + line + '\n'
        with patch.object(m.shutil, 'which', return_value='/usr/bin/emerge'):
            for line, name in [('/usr/bin/python3.14 /usr/lib/python-exec/python3.14/emerge --sync', 'emerge'), ('/usr/libexec/packagekitd', 'packagekitd')]:
                with self.assertRaisesRegex(m.OperationError, name):
                    m.preflight(10**12, running(line))
            self.assertEqual(m.preflight(10**12, running('nano --view emerge.log')), 'Ready')
            self.assertEqual(m.preflight(10**12, running('/usr/bin/python3.14 /usr/bin/emerge --ask=n --pretend a/b')), 'Ready')
            self.assertEqual(m.preflight(10, running('x'), building=False), 'Ready', 'A full disk must not stop cleaning up')
            with self.assertRaisesRegex(m.OperationError, '2 GiB'):
                m.preflight(10, running('x'))
            self.assertIn('may not fit', m.preflight(5 * 1024**3, running('x')))
        with patch.object(m.shutil, 'which', return_value=None), self.assertRaisesRegex(m.OperationError, 'needs a Gentoo system'):
            m.preflight(10**12, running('x'))

    def test_installed_names_drop_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in ['media-fonts/font-adobe-100dpi-1.0.4', 'x11-libs/gtk+-3.24.50-r2', 'x11-libs/gtk+-2.0', 'a/-MERGING-b-1', 'dev-lang/python-3.14.0_rc1']:
                (Path(folder) / path).mkdir(parents=True)
            self.assertEqual(m.installed_names(Path(folder)), ['dev-lang/python', 'media-fonts/font-adobe-100dpi', 'x11-libs/gtk+'])

    def test_pci_parser_separates_graphics_from_cpu_and_network(self):
        pci = '00:00.0 Host bridge: Intel CPU\n00:02.0 VGA compatible controller: AMD GPU\n\tKernel driver in use: amdgpu\n01:00.0 Network controller: Intel WiFi\n'
        graphics = m.graphics_devices(pci)
        self.assertIn('amdgpu', graphics)
        self.assertNotIn('Intel', graphics)
        self.assertEqual(m.graphics_devices('malformed output'), '')

    def test_driver_advice_requires_vendor_and_repository_evidence(self):
        firmware = 'sys-kernel/linux-firmware'
        self.assertIn('AMD: consider adding radeonsi', m.driver_advice('AMD VGA', ['media-libs/mesa', firmware], 'amdgpu'))
        intel = m.driver_advice('Intel VGA', ['media-libs/mesa', firmware], 'intel')
        for word in ['AMD', 'consider', 'not installed']:
            self.assertNotIn(word, intel)
        report = m.driver_advice('NVIDIA VGA', ['x11-drivers/nvidia-drivers'], 'nvidia')
        for part in ['@module-rebuild', 'Secure Boot', 'linux-firmware is not installed']:
            self.assertIn(part, report)

    def test_missing_utilities_network_failure_timeout_and_cancel(self):
        with self.assertRaisesRegex(m.OperationError, 'unavailable'):
            m.run(['/nonexistent/gentooeasy-tool'])
        with self.assertRaisesRegex(m.OperationError, 'exit 7'):
            m.run(['/usr/bin/python3', '-c', 'import sys; print("network failed", file=sys.stderr); sys.exit(7)'])
        with self.assertRaisesRegex(m.OperationError, 'timed out'):
            m.run(['/usr/bin/python3', '-c', 'import time; time.sleep(5)'], timeout=.05)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaisesRegex(m.OperationError, 'Cancelled before'):
            m.run(['/nonexistent'], cancel=cancel)
        cancel.clear()
        timer = threading.Timer(.1, cancel.set)
        timer.start()
        try:
            with self.assertRaisesRegex(m.OperationError, 'Cancelled'):
                m.run(['/usr/bin/python3', '-c', 'import time; time.sleep(5)'], cancel=cancel)
        finally:
            timer.join()

    def test_privilege_failure_and_mutations_require_terminal(self):
        with self.assertRaisesRegex(m.OperationError, 'interactive terminal'):
            m.dispatch({'action': 'snapshot'})
        with patch.object(m.os, 'geteuid', return_value=1000), patch.object(m, 'snapshot_context', return_value=({'fstype': 'btrfs'}, 'snapper')), patch.object(m, 'run', side_effect=m.OperationError('sudo denied')):
            with self.assertRaisesRegex(m.OperationError, 'sudo denied'):
                m.dispatch({'action': 'snapshot'}, interactive=True)

    def test_persistent_failures_and_interrupted_state(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'state_dir', return_value=Path(folder)), patch.object(m, 'dispatch', side_effect=m.OperationError('network failed')):
            with self.assertRaises(m.OperationError):
                m.execute({'action': 'updates'})
            record = json.loads(next(Path(folder).glob('*.json')).read_text())
            self.assertIn('failed', record['status'])
            self.assertIn('network failed', m.history())
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'state_dir', return_value=Path(folder)), patch.object(m, 'dispatch', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                m.execute({'action': 'updates'})
            self.assertIn('completion is unknown', m.history())

    def test_interactive_output_is_logged_without_keyboard_input(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'TERMINAL_LOG', Path(folder) / 'output.log'):
            result = m.run(['/usr/bin/python3', '-c', 'print("transaction fixture")'], interactive=True)
            self.assertEqual(result, '')
            self.assertIn('transaction fixture', (Path(folder) / 'output.log').read_text())

    def test_interactive_output_has_terminal_progress_and_logs_failures(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'TERMINAL_LOG', Path(folder) / 'output.log'):
            m.run(['/usr/bin/python3', '-c',
                   'import os, sys; assert sys.stdout.isatty(); assert sys.stderr.isatty(); '
                   'assert os.get_terminal_size().columns > 0; '
                   'sys.stdout.write("Downloading 50%\\rDownloading 100%\\n"); sys.stdout.flush()'], interactive=True)
            self.assertIn(b'Downloading 50%\rDownloading 100%', (Path(folder) / 'output.log').read_bytes())
            with self.assertRaisesRegex(m.OperationError, 'exit 7'):
                m.run(['/usr/bin/python3', '-c', 'import sys; print("transaction failed"); sys.exit(7)'], interactive=True)
            self.assertIn('transaction failed', (Path(folder) / 'output.log').read_text())

    def test_history_does_not_recursively_record_its_own_output(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(m, 'state_dir', return_value=Path(folder)):
            self.assertEqual(m.execute({'action': 'history'}), 'No recorded management operations.')
            self.assertEqual(list(Path(folder).glob('*.json')), [])

    def test_restic_restore_uses_new_folder_and_clears_password_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / 'repo'
            repo.mkdir()
            target = Path(folder) / 'restore'
            request = {'action': 'restic-restore', 'repository': str(repo), 'destination': str(target), 'snapshot': 'abcdef12'}
            with patch.object(m.os, 'geteuid', return_value=1000), patch.dict(os.environ, {'RESTIC_PASSWORD': 'not-a-real-password', 'RESTIC_PASSWORD_COMMAND': 'must-never-run'}), patch.object(m, 'run', return_value='') as run:
                m.dispatch(request, interactive=True)
                self.assertNotIn('RESTIC_PASSWORD', os.environ)
                self.assertNotIn('RESTIC_PASSWORD_COMMAND', os.environ)
                run.assert_called_once_with(['restic', '--repo', str(repo), 'restore', 'abcdef12', '--target', str(target), '--verify'], interactive=True)
                with self.assertRaises(m.OperationError):
                    m.dispatch(request, interactive=True)
                self.assertTrue(target.is_dir())

    def test_cli_with_missing_tools_is_non_destructive(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(['/usr/bin/python3', str(ROOT / 'scripts/system-management.py')],
                                    input=json.dumps({'action': 'hardware'}), text=True, capture_output=True,
                                    env={**os.environ, 'PATH': folder, 'XDG_STATE_HOME': folder})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Unavailable', result.stdout)
            self.assertTrue(list(Path(folder).rglob('*.json')))


if __name__ == '__main__':
    unittest.main()
