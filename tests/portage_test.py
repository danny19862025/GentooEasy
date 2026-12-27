"""Portage helper tests. Uses captured output and temporary folders; never changes the host."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


core = load('management', 'system-management.py')
p = load('portage_easy', 'portage_easy.py')

# Real output from Portage 3.0.83, shortened.
OVERLAY = '''These are the packages that would be merged, in order:

[binary  N g   ] gui-apps/wl-clipboard-2.3.0-2::gentoo  70 KiB
[ebuild  N    ~] app-misc/cliphist-0.7.0::guru  1645 KiB

Total: 2 packages (2 new, 1 binary), Size of downloads: 1715 KiB

The following keyword changes are necessary to proceed:
 (see "package.accept_keywords" in the portage(5) man page for more details)
# required by app-misc/cliphist (argument)
=app-misc/cliphist-0.7.0 ~amd64
'''
CONFLICT = '''[ebuild  N    ~] dev-util/codex-bin-0.180.0::gentoo-zh  194993 KiB
[blocks B      ] dev-util/codex-bin ("dev-util/codex-bin" is soft blocking dev-util/codex-0.180.0)

Total: 1 package (1 new), Size of downloads: 194993 KiB
Conflict: 1 block (1 unsatisfied)

 * Error: The above package list contains packages which cannot be
 * installed at the same time on the same system.

The following keyword changes are necessary to proceed:
 (see "package.accept_keywords" in the portage(5) man page for more details)
# required by dev-util/codex-bin (argument)
=dev-util/codex-bin-0.180.0 ~amd64

The following mask changes are necessary to proceed:
 (see "package.unmask" in the portage(5) man page for more details)
# required by dev-util/codex-bin (argument)
# /etc/portage/package.mask/gentoo-zh:
=dev-util/codex-bin-0.180.0

NOTE: The --autounmask-keep-masks option will prevent emerge
'''
USE = '''The following USE changes are necessary to proceed:
 (see "package.use" in the portage(5) man page for more details)
# required by media-libs/mesa-26.2.7::gentoo
>=x11-libs/libdrm-2.4.134 abi_x86_32 -video_cards_intel

The following license changes are necessary to proceed:
 (see "package.license" in the portage(5) man page for more details)
# required by www-client/google-chrome (argument)
=www-client/google-chrome-149.0 google-chrome
'''


def finished(changes=None, packages=1):
    return {'packages': [{'name': 'a/b-1', 'binary': False, 'action': 'Install'}] * packages, 'changes': changes or {},
            'reasons': {}, 'problems': [], 'download': '1 KiB', 'output': ''}


class Plans(unittest.TestCase):
    def test_packages_sizes_and_settings_are_read(self):
        plan = p.parse_plan(OVERLAY)
        self.assertEqual([(r['name'], r['binary'], r['action']) for r in plan['packages']],
                         [('gui-apps/wl-clipboard-2.3.0-2::gentoo', True, 'Install'), ('app-misc/cliphist-0.7.0::guru', False, 'Install')])
        self.assertEqual(plan['changes'], {'package.accept_keywords': ['=app-misc/cliphist-0.7.0 ~amd64']})
        self.assertEqual(plan['download'], '1715 KiB')
        self.assertEqual(plan['problems'], [])
        self.assertIn('(the package you chose)', p.explain(plan['changes'], plan['reasons']))

    def test_blockers_and_masks_are_reported(self):
        plan = p.parse_plan(CONFLICT)
        self.assertEqual(plan['changes']['package.unmask'], ['=dev-util/codex-bin-0.180.0'])
        self.assertTrue(any('cannot be installed together' in text for text in plan['problems']), plan['problems'])
        self.assertTrue(any('blocks this change' in text for text in plan['problems']))

    def test_use_and_licence_settings(self):
        changes = p.parse_plan(USE)['changes']
        self.assertEqual(changes['package.use'], ['>=x11-libs/libdrm-2.4.134 abi_x86_32 -video_cards_intel'])
        self.assertEqual(changes['package.license'], ['=www-client/google-chrome-149.0 google-chrome'])

    def test_every_action_has_a_plain_name(self):
        for state, action in [('  N     ', 'Install'), ('     U  ', 'Update'), ('     UD ', 'Downgrade'), ('   R    ', 'Rebuild'), ('  NS    ', 'New version')]:
            self.assertEqual(p.parse_plan(f'[ebuild {state}] a/b-1::gentoo  0 KiB')['packages'][0]['action'], action)

    def test_unknown_setting_stops_instead_of_guessing(self):
        with self.assertRaises(p.Error):
            p.parse_plan('The following USE changes are necessary to proceed:\n$(touch /tmp/x) foo\n')

    def test_preview_overrides_ask_and_quiet_defaults(self):
        calls = []
        p.pretend(['a/b'], lambda args, **_: calls.append(args) or OVERLAY)
        for option in ['--ask=n', '--quiet=n', '--color=n', '--pretend']:
            self.assertIn(option, calls[0])

    def test_slot_conflict_names_the_package(self):
        text = """!!! Multiple package instances within a single package slot have been pulled
!!! into the dependency graph, resulting in a slot conflict:

dev-libs/boost:0

  (dev-libs/boost-1.91.0-r3-1:0/1.91.0::gentoo, installed) USE="icu"
    dev-libs/boost:0/1.91.0= required by (media-gfx/hugin-2026.0.0:0/0::gentoo, installed)
"""
        problems = p.parse_plan(text)['problems']
        self.assertEqual(len(problems), 1)
        self.assertIn('Two versions of dev-libs/boost are needed', problems[0])

    def test_silent_failure_becomes_a_problem(self):
        plan = p.pretend(['a/b'], lambda *_a, **_k: "emerge: there are no ebuilds to satisfy \"a/b\".")
        self.assertTrue(plan['problems'])

    def test_names_are_checked(self):
        for good in ['dev-lang/python', 'app-misc/cliphist::guru', 'dev-cpp/gtest', 'x11-libs/gtk+']:
            self.assertEqual(p.atom(good), good)
        self.assertEqual(p.atom('=dev-lang/python-3.14.10_p1', exact=True), '=dev-lang/python-3.14.10_p1')
        for bad in ['', '--sync', 'firefox', 'a/b;touch', 'a/b c', '@world', '=a/b-1', None, 'a/../b']:
            with self.subTest(bad=bad), self.assertRaises(p.Error):
                p.atom(bad)


class Cleanup(unittest.TestCase):
    def test_exact_versions_are_kept(self):
        text = 'All selected packages: =sys-kernel/gentoo-kernel-7.3.10 =virtual/w3m-1\n\nNumber to remove: 2'
        self.assertEqual(p.parse_cleanup(text), ['=sys-kernel/gentoo-kernel-7.3.10', '=virtual/w3m-1'])
        self.assertEqual(p.parse_cleanup('>>> No packages selected for removal by depclean'), [])
        with self.assertRaisesRegex(p.Error, 'Update your system first'):
            p.parse_cleanup('Dependencies could not be completely resolved')

    def test_a_package_needed_again_stops_the_cleanup(self):
        with patch.object(core, 'preflight'), patch.object(p, 'unused', return_value=['=a/b-1']), patch.object(p, 'emerge') as emerge:
            with self.assertRaisesRegex(p.Error, 'needed again'):
                p.clean({'packages': ['=a/b-1', '=c/d-2']})
            emerge.assert_not_called()
            p.clean({'packages': ['=a/b-1']})
            emerge.assert_called_once_with('--depclean', '=a/b-1')


class Settings(unittest.TestCase):
    def write(self, base, changes):
        backups = Path(base).parent / 'backups'
        command = p.write_command(changes, prefix=(), base=str(base), backups=str(backups))
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return backups

    def test_folder_gets_its_own_file_and_a_backup(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'portage'
            (base / 'package.use').mkdir(parents=True)
            (base / 'package.use/mine').write_text('media-video/mpv -X\n')
            backups = self.write(base, {'package.use': ['media-video/mpv vulkan -lua'], 'package.accept_keywords': ['=app-misc/cliphist-0.7.0 ~amd64']})
            self.assertEqual((base / 'package.use/mine').read_text(), 'media-video/mpv -X\n')
            self.assertIn('=app-misc/cliphist-0.7.0 ~amd64', (base / 'package.accept_keywords/zz-gentoo-easy').read_text())
            self.assertEqual(p.managed_flags('media-video/mpv', base), {'vulkan': 'on', 'lua': 'off'})
            archive = next(backups.glob('portage-*.tar.gz'))
            self.assertEqual(archive.stat().st_mode & 0o077, 0)
            with tarfile.open(archive) as stream:
                names = stream.getnames()
            self.assertIn('portage/package.use/mine', names)
            self.assertNotIn('portage/package.use/zz-gentoo-easy', names)
            self.assertEqual(sorted(path.name for path in base.iterdir()), ['package.accept_keywords', 'package.use'])

    def test_plain_file_keeps_your_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'portage'
            base.mkdir()
            file = base / 'package.use'
            file.write_text('# my notes\nmedia-video/mpv -X\n')
            self.write(base, {'package.use': ['media-video/mpv vulkan']})
            file.write_text(file.read_text() + 'app-misc/late flag\n')
            self.write(base, {'package.use': ['media-video/mpv -vulkan cdda']})
            text = file.read_text()
            self.assertTrue(text.startswith('# my notes\nmedia-video/mpv -X\n'))
            self.assertIn('app-misc/late flag\n', text)
            self.assertEqual(text.count(p.BEGIN), 1)
            self.assertEqual(p.managed_flags('media-video/mpv', base), {'vulkan': 'off', 'cdda': 'on'})

    def test_returning_to_default_removes_only_that_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'portage'
            base.mkdir()
            self.write(base, {'package.use': ['a/b one -two']})
            self.write(base, {'package.use': ['a/b default:two']})
            self.assertEqual(p.managed_flags('a/b', base), {'one': 'on'})
            self.write(base, {'package.use': ['a/b default:one']})
            self.assertEqual(p.managed_flags('a/b', base), {})

    def test_links_and_unexpected_text_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / 'portage'
            base.mkdir()
            victim = Path(folder) / 'victim'
            victim.write_text('safe')
            (base / 'package.use').symlink_to(victim)
            command = p.write_command({'package.use': ['a/b x']}, prefix=(), base=str(base), backups=folder + '/backups')
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(victim.read_text(), 'safe')
        for changes in [{'make.conf': ['a/b x']}, {'package.use': ['a/b x\nc/d y']}, {'package.use': ['a/b $(id)']}]:
            with self.assertRaises(p.Error):
                p.write_command(changes)


class Approval(unittest.TestCase):
    def test_nothing_is_written_without_a_yes(self):
        changes = {'package.accept_keywords': ['=a/b-1 ~amd64']}
        for answer in ['', 'n', 'no']:
            with patch.object(p, 'pretend', return_value=finished(changes)), patch.object(core, 'run') as run, patch('builtins.input', return_value=answer), patch.object(p, 'say'):
                with self.assertRaisesRegex(p.Error, 'No settings were changed'):
                    p.prepare(['a/b'])
                run.assert_not_called()

    def test_unblocking_needs_the_word(self):
        with patch.object(p, 'pretend', return_value=finished({'package.unmask': ['=a/b-1']})), patch.object(core, 'run') as run, patch('builtins.input', return_value='y'), patch.object(p, 'say'):
            with self.assertRaises(p.Error):
                p.prepare(['a/b'])
            run.assert_not_called()

    def test_settings_are_saved_then_planned_again_before_installing(self):
        plans = [finished({'package.use': ['a/c x']}), finished()]
        with patch.object(p, 'pretend', side_effect=plans), patch.object(core, 'preflight'), patch.object(p, 'config_updates', return_value=[]), \
                patch.object(core, 'run', return_value='flathub') as run, patch('builtins.input', return_value='y'), patch.object(p, 'say'):
            p.install({'packages': ['a/b::guru'], 'flatpaks': [{'id': 'org.example.App', 'remote': 'flathub'}]})
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0][:4], ['sudo', '/usr/bin/python3', '-I', '-c'])
        self.assertEqual(commands[1], ['sudo', 'emerge', '--ask', '--verbose', '--noreplace', 'a/b::guru'])
        self.assertEqual(commands[-1], ['flatpak', 'install', '--user', '--', 'flathub', 'org.example.App'])

    def test_problems_stop_before_installing(self):
        broken = {**finished(), 'problems': ['Conflict.']}
        with patch.object(p, 'pretend', return_value=broken), patch.object(core, 'preflight'), patch.object(core, 'run') as run, patch.object(p, 'say'):
            with self.assertRaisesRegex(p.Error, 'Nothing was installed'):
                p.install({'packages': ['a/b']})
            run.assert_not_called()

    def test_failed_snapshot_or_refresh_stops_the_update(self):
        with patch.object(core, 'preflight'), patch.object(core, 'snapshot_context', return_value=({}, 'conflict')), patch.object(core, 'run') as run, patch.object(p, 'say'):
            with self.assertRaises(p.Error):
                p.update({'snapshot': 'snapper'})
            run.assert_not_called()
        with patch.object(core, 'preflight'), patch.object(core, 'run', side_effect=p.Error('offline')) as run, patch.object(p, 'say'):
            with self.assertRaisesRegex(p.Error, 'offline'):
                p.update({})
            run.assert_called_once_with(['sudo', 'emaint', 'sync', '--auto'], interactive=True)

    def test_update_order(self):
        with patch.object(core, 'preflight'), patch.object(core, 'run', return_value='') as run, patch.object(core, 'optional', return_value='0'), \
                patch.object(p, 'pretend', return_value=finished()), patch.object(p, 'config_updates', return_value=[]), patch.object(p, 'say'):
            p.update({})
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ['sudo', 'emaint', 'sync', '--auto'],
            ['sudo', 'emerge', '--ask', '--verbose', '--update', '--deep', '--newuse', '@world'],
            ['sudo', 'emerge', '--ask', '--verbose', '@preserved-rebuild']])

    def test_saying_no_to_portage_is_not_reported_as_a_failure(self):
        def answer(code):
            error = p.Error(f'sudo failed (exit {code})')
            error.code = code
            return error
        with patch.object(core, 'run', side_effect=answer(130)), self.assertRaisesRegex(p.Declined, 'Stopped in Portage'):
            p.emerge('a/b')
        with patch.object(core, 'run', side_effect=answer(1)), self.assertRaisesRegex(p.Error, 'exit 1') as caught:
            p.emerge('a/b')
        self.assertNotIsInstance(caught.exception, p.Declined)

    def test_skipping_the_rebuild_still_reviews_config_files(self):
        with patch.object(core, 'preflight', return_value='Ready'), patch.object(p, 'sync'), patch.object(core, 'optional', return_value='0'), \
                patch.object(p, 'pretend', return_value=finished()), patch.object(p, 'emerge', side_effect=[None, p.Declined('no')]), \
                patch.object(p, 'config_updates', return_value=['/etc/app.conf']), patch.object(p, 'agree', return_value=True), \
                patch.object(p, 'review_configs') as review, patch.object(p, 'say'):
            p.update({})
        review.assert_called_once_with()

    def test_removal_is_only_finished_when_the_package_is_gone(self):
        with patch.object(core, 'preflight') as preflight, patch.object(p, 'emerge'), patch.object(p, 'say'):
            with patch.object(core, 'installed_names', return_value=['a/b']), self.assertRaisesRegex(p.Error, 'still installed'):
                p.remove({'package': 'a/b'})
            with patch.object(core, 'installed_names', return_value=['a/c']):
                self.assertIn('Finished', p.remove({'package': 'a/b'}))
        preflight.assert_called_with(building=False)

    def test_flatpak_uses_the_installation_that_has_the_source(self):
        def remotes(where):
            return lambda args, **_: 'flathub\n' if args[1:3] == ['remotes', where] else ''
        for where in ('--user', '--system'):
            with self.subTest(where=where), patch.object(core, 'run', side_effect=remotes(where)) as run:
                p.flatpak_install('flathub', 'org.example.App')
                self.assertEqual(run.call_args.args[0], ['flatpak', 'install', where, '--', 'flathub', 'org.example.App'])
        with patch.object(core, 'run', return_value='other'), self.assertRaisesRegex(p.Error, 'not set up'):
            p.flatpak_install('flathub', 'org.example.App')

    def test_overlay_listing_hides_unsafe_folder_names(self):
        fake = types.SimpleNamespace(settings=types.SimpleNamespace(repositories=[]))
        shown = []
        def clone(args, **_):
            root = Path(args[-1])
            (root / 'profiles').mkdir(parents=True)
            (root / 'profiles/repo_name').write_text('sample\n')
            for name in ['tool', 'bad\x1b[2Jname']:
                (root / 'app-misc' / name).mkdir(parents=True)
                (root / 'app-misc' / name / 'x-1.ebuild').touch()
        with patch.object(p.shutil, 'which', return_value='/usr/bin/git'), patch.object(p, 'databases', return_value=(None, fake, None)), \
                patch.object(p.Path, 'exists', return_value=True), patch.object(core, 'run', side_effect=clone), \
                patch('builtins.input', return_value='no'), patch.object(p, 'say', side_effect=shown.append):
            with self.assertRaisesRegex(p.Error, 'No overlay was added'):
                p.add_overlay({'url': 'https://github.com/a/b'})
        self.assertIn('app-misc/tool', ''.join(shown))
        self.assertNotIn('\x1b', ''.join(shown))

    def test_overlay_sources_are_limited(self):
        fake = types.SimpleNamespace(settings=types.SimpleNamespace(repositories=[]))
        with patch.object(p.shutil, 'which', return_value='/usr/bin/git'), patch.object(p.Path, 'exists', return_value=True), \
                patch.object(p, 'databases', return_value=(None, fake, None)), patch.object(core, 'run') as run:
            for url in ['', 'http://github.com/a/b', 'https://evil.example/a/b', 'https://github.com/a/..', 'https://github.com/a/b --upload-pack=x']:
                with self.subTest(url=url), self.assertRaises(p.Error):
                    p.add_overlay({'url': url})
            run.assert_not_called()


class Searching(unittest.TestCase):
    def test_ranking(self):
        self.assertEqual(p.rank('www-client/firefox', 'Browser', 'firefox'), 0)
        self.assertEqual(p.rank('www-client/firefox-bin', 'Browser', 'Firefox'), 1)
        self.assertEqual(p.rank('media-video/mpv', 'Media player for the command line', 'media player'), 3)
        self.assertIsNone(p.rank('media-video/mpv', 'Media player', 'browser'))

    def test_masks_use_everyday_words(self):
        self.assertEqual(p.plain_mask(['~amd64 keyword']), 'testing version')
        self.assertIn('blocked', p.plain_mask(['package.mask']))
        self.assertIn('licence', p.plain_mask(['google-chrome license(s)']))
        self.assertIn('not made for', p.plain_mask(['missing keyword']))

    @unittest.skipUnless(GENTOO, 'needs a Gentoo system')
    def test_description_index_refreshes_only_after_a_sync(self):
        with tempfile.TemporaryDirectory() as folder:
            repo, cache = Path(folder) / 'repo', Path(folder) / 'cache'
            (repo / 'app-misc/tool').mkdir(parents=True)
            cache.mkdir()
            (repo / 'app-misc/tool/tool-1.ebuild').write_text('EAPI=8\nDESCRIPTION="A small tool"\n')
            self.assertEqual(p.descriptions([('local', str(repo))], cache), {'local': {'app-misc/tool': 'A small tool'}})
            with patch.object(p, 'read_descriptions', side_effect=AssertionError('should use the saved index')):
                p.descriptions([('local', str(repo))], cache)
            os.utime(repo, (1, 1))
            with patch.object(p, 'read_descriptions', return_value={'app-misc/new': 'New'}):
                self.assertEqual(p.descriptions([('local', str(repo))], cache), {'local': {'app-misc/new': 'New'}})

    def test_waiting_config_files(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'sub').mkdir()
            for name in ['sub/._cfg0000_app.conf', 'sub/._cfg0001_app.conf', 'sub/app.conf']:
                (Path(folder) / name).touch()
            self.assertEqual(p.config_updates([folder]), [folder + '/sub/app.conf'])

    def test_unreadable_config_folders_are_mentioned(self):
        def walk(folder, onerror):
            onerror(PermissionError(13, 'Permission denied', folder + '/private'))
            return []
        with patch.object(p.os, 'walk', side_effect=walk):
            hidden = []
            self.assertEqual(p.config_updates(['/etc'], hidden), [])
        self.assertEqual(hidden, ['/etc/private'])
        with patch.object(p, 'config_updates', side_effect=lambda unreadable: unreadable.append('/etc/private') or []):
            self.assertIn('were not checked', p.config_report())


try:
    import portage  # noqa: F401
    GENTOO = Path('/var/db/repos/gentoo/profiles').is_dir()
except ImportError:
    GENTOO = False


@unittest.skipUnless(GENTOO, 'needs a Gentoo system')
class RealPortage(unittest.TestCase):
    """Read-only checks against the real package tree."""

    def test_search_and_flags(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(p, 'cache_dir', return_value=Path(folder)):
            found = p.search({'terms': ['git'], 'scope': 'gentoo'})['packages']
        self.assertEqual(found[0]['name'], 'dev-vcs/git')
        self.assertTrue(found[0]['version'])
        self.assertTrue(all(row['repo'] == 'gentoo' for row in found))
        result = p.flags({'package': 'dev-vcs/git'})
        self.assertTrue(any(row['flag'] == 'curl' and row['description'] != 'No description provided' for row in result['flags']))

    def test_installed_list(self):
        self.assertTrue(any(row['name'] == 'sys-apps/portage' for row in p.installed_packages(True)))
        json.dumps(p.installed_packages())


if __name__ == '__main__':
    unittest.main()
