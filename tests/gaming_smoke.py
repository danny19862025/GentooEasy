"""Gaming checks use fixtures only; never invoke a real package installation."""
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


core = load('management', 'scripts/system-management.py')
portage_easy = load('portage_easy', 'scripts/portage_easy.py')
g = load('gaming', 'scripts/gaming.py')


def planned(changes=None, problems=()):
    return {'packages': [{'name': 'a/b-1', 'binary': False, 'action': 'Install'}], 'changes': changes or {}, 'reasons': {}, 'problems': list(problems), 'download': '1 KiB', 'output': 'emerge output'}


def emerge(*names):
    return ['pkexec', '--disable-internal-agent', '/usr/bin/emerge', '--ask', '--verbose', '--noreplace', *names]


def session():
    s = g.Session.__new__(g.Session)
    s.messages = queue.Queue()
    s.cancelled = False
    return s


class GamingTests(unittest.TestCase):
    def test_distribution_detection(self):
        for value in ['ID=gentoo', "ID='gentoo'", 'ID=calculate\nID_LIKE="gentoo"']:
            self.assertTrue(g.supported(value))
        for value in ['ID=debian', 'ID=gentoofake', 'ID=arch', 'ID_LIKE=gentoolinux']:
            self.assertFalse(g.supported(value))

    def test_gpu_drivers(self):
        for vendor, driver, package in [('0x1002', 'amdgpu', 'media-libs/mesa'), ('0x8086', 'xe', 'media-libs/mesa'), ('0x8086', 'i915', 'media-libs/mesa'), ('0x10de', 'nvidia', 'x11-drivers/nvidia-drivers'), ('0x10de', 'nouveau', 'media-libs/mesa')]:
            self.assertIn(package, g.graphics([(vendor, driver)]))
        packages = g.graphics([('0x8086', 'i915'), ('0x10de', 'nvidia'), ('0x8086', 'xe')])
        self.assertEqual(len(packages), len(set(packages)))
        for devices in [[], [('0x1002', 'radeon')], [('0x10de', '')], [('0xbeef', 'unknown')]]:
            with self.assertRaises(RuntimeError):
                g.graphics(devices)

    def test_skip_installed_native_and_flatpak(self):
        self.assertEqual(g.plan(['lutris'], {'games-util/lutris'}, set(), {}, []), ([], [], []))
        self.assertEqual(g.plan(['steam'], {g.FLATPAK}, {'com.valvesoftware.Steam'}, {}, []), ([], [], []))

    def test_ready_gentoo_package_then_flathub_then_testing_version(self):
        lutris = 'games-util/lutris'
        self.assertEqual(g.plan(['lutris'], set(), set(), {lutris: 'ready'}, []), ([lutris], [], []))
        self.assertEqual(g.plan(['lutris'], {g.FLATPAK}, set(), {lutris: 'blocked'}, []), ([], [('Lutris', 'net.lutris.Lutris')], []))
        self.assertEqual(g.plan(['steam'], set(), set(), {}, [])[0], [g.FLATPAK])
        # No Flathub version: offer the testing version, whose setting needs approval.
        self.assertEqual(g.plan(['gamescope'], set(), set(), {'gui-wm/gamescope': 'blocked'}, [])[0], ['gui-wm/gamescope'])
        self.assertEqual(g.plan(['mangohud'], set(), set(), {}, []), ([], [], ['MangoHud']))
        self.assertEqual(g.plan(['wine'], {'virtual/wine'}, set(), {'app-emulation/winetricks': 'ready'}, ['media-libs/mesa'])[0], ['media-libs/mesa', 'app-emulation/winetricks'])

    def test_settings_need_approval_and_blocked_packages_are_refused(self):
        changes = {'package.accept_keywords': ['=a/b-1 ~amd64']}
        s = unittest.mock.Mock()
        with patch.object(portage_easy, 'pretend', side_effect=[planned(changes), planned()]), patch.object(g, 'emit'):
            g.install_packages(s, ['a/b'])
        self.assertEqual(s.run.call_args_list[0].args[0][:5], ['pkexec', '--disable-internal-agent', '/usr/bin/python3', '-I', '-c'])
        self.assertEqual(s.run.call_args_list[1].args[0], emerge('a/b'))
        self.assertIn('~amd64', s.consent.call_args_list[0].args[0])
        self.assertIn('Install: a/b-1 (built on this computer)', s.consent.call_args_list[1].args[0])
        for result, message in [(planned({'package.unmask': ['=a/b-1']}), 'blocked on purpose'), (planned(problems=['Conflict.']), 'Nothing was installed')]:
            s = unittest.mock.Mock()
            with patch.object(portage_easy, 'pretend', return_value=result), patch.object(g, 'emit'), self.assertRaisesRegex(RuntimeError, message):
                g.install_packages(s, ['a/b'])
            s.run.assert_not_called()
        s = unittest.mock.Mock()
        s.consent.side_effect = RuntimeError('declined')
        with patch.object(portage_easy, 'pretend', return_value=planned(changes)), patch.object(g, 'emit'), self.assertRaisesRegex(RuntimeError, 'declined'):
            g.install_packages(s, ['a/b'])
        s.run.assert_not_called()

    def test_cancellation(self):
        s = session()
        s.messages.put({'cancel': True})
        with self.assertRaisesRegex(RuntimeError, 'Cancelled'):
            s.checkpoint()

    def test_permission_declined_and_yes_is_explicit(self):
        for answer in ['no', '', '1']:
            s = session()
            with patch.object(s, 'checkpoint'), patch.object(s.messages, 'get', return_value={'answer': answer}), patch.object(g, 'emit'):
                with self.assertRaisesRegex(RuntimeError, 'declined'):
                    s.consent('permission')
        s = session()
        with patch.object(s, 'checkpoint'), patch.object(s.messages, 'get', return_value={'answer': 'yes'}), patch.object(g, 'emit'):
            s.consent('permission')

    def test_streaming_interactive_transaction_and_cancellation(self):
        # A fake package manager prints a prompt without newline, then reads a GUI response.
        s = session()
        events = []
        def emit(**event):
            events.append(event)
            if event.get('log') == 'Proceed? ':
                s.messages.put({'cancel': True})
                s.messages.put({'answer': 'no'})
        with patch.object(Path, 'exists', return_value=False), patch.object(g, 'emit', side_effect=emit):
            with self.assertRaisesRegex(RuntimeError, 'Cancelled'):
                s.run([sys.executable, '-u', '-c', 'import sys; assert sys.stdin.isatty() and sys.stdout.isatty(); print("Proceed? ", end="", flush=True); print("answer=" + input())'])
        self.assertTrue(any('answer=no' in e.get('log', '') for e in events))

    def test_failed_transaction_and_disconnect(self):
        s = session()
        with patch.object(Path, 'exists', return_value=False), patch.object(g, 'emit'):
            with self.assertRaisesRegex(RuntimeError, 'failed'):
                s.run([sys.executable, '-c', 'raise SystemExit(5)'])
        s = session()
        def emit(**event):
            if event.get('log') == 'waiting':
                s.messages.put({'disconnect': True, 'cancel': True})
        with patch.object(Path, 'exists', return_value=False), patch.object(g, 'emit', side_effect=emit):
            with self.assertRaises(RuntimeError):
                s.run([sys.executable, '-u', '-c', 'print("waiting",end="",flush=True); input()'])

    def test_catalog_protocol_and_invalid_selection(self):
        events = []
        with patch.object(g, 'emit', side_effect=lambda **event: events.append(event)):
            g.main('catalog', [])
            with self.assertRaisesRegex(RuntimeError, 'Invalid gaming request'):
                g.main('install', ['--bad'])
        catalog = events[0]['catalog']
        self.assertEqual(len(catalog), 12)
        self.assertFalse(next(c for c in catalog if c['id'] == 'gamescope')['recommended'])

    def run_install(self, selected, installed, available, query=None, decline=False):
        commands = []
        class FakeSession:
            def checkpoint(self): pass
            def consent(self, text):
                if decline: raise RuntimeError('declined')
            def run(self, args): commands.append(args)
        events = []
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_RUNTIME_DIR=directory), patch.object(g, 'Session', FakeSession), \
                patch.object(g, 'check', return_value=(*installed[0], [])), patch.object(core, 'preflight'), patch.object(g, 'availability', return_value=available), \
                patch.object(g, 'installed', return_value=installed[-1]), patch.object(portage_easy, 'pretend', return_value=planned()), \
                patch.object(g, 'query', side_effect=query or (lambda *a: (0, '', ''))), patch.object(g, 'emit', side_effect=lambda **event: events.append(event)):
            try:
                g.main('install', selected)
            except RuntimeError as error:
                return commands, events, str(error)
        return commands, events, ''

    def test_full_plan_repeat_and_unavailable(self):
        lutris = 'games-util/lutris'
        done = ({lutris}, set())
        commands, events, error = self.run_install(['lutris'], [(set(), set()), done], {lutris: 'ready'})
        self.assertEqual((commands, error), ([emerge(lutris)], ''))
        self.assertIn({'completed': ['Lutris']}, events)
        self.assertEqual(self.run_install(['lutris'], [done], {lutris: 'ready'})[0], [])
        commands, events, error = self.run_install(['mangohud'], [(set(), set())], {})
        self.assertIn('GURU', error)
        # One missing package does not stop the others, and is reported at the end.
        commands, events, error = self.run_install(['lutris', 'mangohud'], [(set(), set()), done], {lutris: 'ready'})
        self.assertEqual((commands, error), ([emerge(lutris)], ''))
        self.assertIn('MangoHud', next(e['warning'] for e in events if 'warning' in e))
        self.assertIn({'completed': ['Lutris']}, events)
        self.assertEqual(self.run_install(['lutris'], [(set(), set())], {lutris: 'ready'}, decline=True)[0], [])

    def test_shared_lock(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_RUNTIME_DIR=directory), patch.object(g, 'check', return_value=(set(), set(), [])), patch.object(g, 'Session'):
            with open(Path(directory) / 'gentooeasy-packages.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(RuntimeError, 'already active'):
                    g.main('install', ['steam'])

    def test_native_then_flatpak_and_remote_validation(self):
        def query(url):
            return lambda *args: (0, 'flathub\t' + url + '\n' if args[:2] == ('flatpak', 'remotes') else '', '')
        states = [(set(), set()), ({g.FLATPAK}, {'com.valvesoftware.Steam'})]
        commands, _, error = self.run_install(['steam'], states, {}, query('https://dl.flathub.org/repo/'))
        self.assertEqual((commands, error), ([emerge(g.FLATPAK), ['flatpak', 'install', '--user', 'flathub', 'com.valvesoftware.Steam']], ''))
        commands, _, error = self.run_install(['steam'], [({g.FLATPAK}, set())], {}, query('https://untrusted.invalid/repo'))
        self.assertIn('unexpected URL', error)
        self.assertEqual(commands, [])

    def test_system_check_reports_gpu_tools_and_missing_vulkan(self):
        events = []
        def query(*args):
            if args[0] == 'lspci':
                return 0, '00:02.0 VGA compatible controller: Intel GPU\n\tKernel driver in use: i915\n00:03.0 Ethernet controller: Network\n\tKernel driver in use: network\n', ''
            return 127, '', 'vulkaninfo is missing'
        with patch.object(Path, 'read_text', return_value='ID=gentoo'), patch.object(g, 'devices', return_value=[('0x8086', 'i915')]), patch.object(g, 'installed', return_value=({'games-util/lutris'}, set())), patch.object(g, 'query', side_effect=query), patch.object(g, 'emit', side_effect=lambda **event: events.append(event)):
            native, flat, dependencies = g.check()
        logs = ''.join(e.get('log', '') for e in events)
        self.assertIn('Intel GPU', logs)
        self.assertNotIn('driver in use: network', logs)
        self.assertIn('Lutris: installed', logs)
        self.assertIn('Vulkan: unavailable or unverified', logs)
        self.assertIn('Missing graphics dependencies:', logs)
        self.assertIn('media-libs/mesa', dependencies)
        for vendor, driver, native, message in [('0x10de', 'nvidia', set(), 'not installed through Portage')]:
            with patch.object(Path, 'read_text', return_value='ID=gentoo'), patch.object(g, 'devices', return_value=[(vendor, driver)]), patch.object(g, 'installed', return_value=(native, set())), patch.object(g, 'query', return_value=(0, '', '')), patch.object(g, 'emit'):
                with self.assertRaisesRegex(RuntimeError, message):
                    g.check()


if __name__ == '__main__':
    unittest.main()
