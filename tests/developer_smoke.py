"""Pure planning and fixture integration tests. Never use a real package manager."""
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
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
runtime = load('gentooeasy_setup', 'scripts/gaming.py')
d = load('developer', 'scripts/developer.py')
d.MANIFEST = json.loads((ROOT / 'data/developer-tools.json').read_text())
AVAILABLE = {n: 'ready' for item in d.MANIFEST['tools'] for p in item['packages'] for n in p.split('|')}
DOCKER, PODMAN, FLATPAK = 'app-containers/docker', 'app-containers/podman', 'sys-apps/flatpak'
GIT, LFS = 'dev-vcs/git', 'dev-vcs/git-lfs'


def planned(changes=None, problems=()):
    return {'packages': [{'name': 'a/b-1', 'binary': False, 'action': 'Install'}], 'changes': changes or {}, 'reasons': {}, 'problems': list(problems), 'download': '1 KiB', 'output': 'emerge output'}


def emerge(*names):
    return ['pkexec', '--disable-internal-agent', '/usr/bin/emerge', '--ask', '--verbose', '--noreplace', *names]


def request(*selected, **kwargs):
    return dict(selected=list(selected), sources={}, **kwargs)


class PlanningTests(unittest.TestCase):
    def test_manifest_defaults_and_presets(self):
        d.validate_manifest()
        self.assertEqual(sum(i.get('recommended', False) for i in d.MANIFEST['tools']), 8)
        for name in ['Recommended', 'Advanced', 'Basic Developer', 'Full Stack Developer', 'Linux App Developer', 'AI Developer']:
            plan = d.plan(request(*d.MANIFEST['presets'][name]), set(), set(), AVAILABLE)
            self.assertTrue(plan['selected'])
        self.assertNotIn('ollama', d.MANIFEST['presets']['AI Developer'])
        self.assertEqual(len(d.tools()), 50)

    def test_only_selected_and_required_dependencies(self):
        plan = d.plan(request('compose'), set(), set(), AVAILABLE)
        self.assertEqual(plan['selected'], ['docker', 'compose'])
        self.assertEqual(plan['targets'], [DOCKER, 'app-containers/docker-cli', 'app-containers/docker-compose'])
        self.assertNotIn('git', plan['selected'])
        self.assertEqual(d.plan(request('pip'), set(), set(), AVAILABLE)['selected'], ['python', 'pip'])
        self.assertEqual(d.plan(request('distrobox'), {DOCKER}, set(), AVAILABLE)['selected'], ['distrobox'])
        self.assertEqual(d.plan(request('distrobox'), set(), set(), AVAILABLE)['selected'], ['podman', 'distrobox'])

    def test_partial_packages_are_skipped_and_targets_deduplicated(self):
        plan = d.plan(request('git', 'git'), {GIT}, set(), AVAILABLE)
        self.assertEqual(plan['targets'], [LFS])
        self.assertEqual(plan['selected'], ['git'])
        self.assertEqual(d.plan(request('git'), {GIT, LFS}, set(), AVAILABLE)['operations'], [])

    def test_missing_package_is_never_substituted(self):
        with self.assertRaisesRegex(ValueError, 'not in your package lists'):
            d.plan(request('redis'), set(), set(), {})

    def test_either_rust_package_counts(self):
        self.assertEqual(d.plan(request('rust'), set(), set(), AVAILABLE)['targets'], ['dev-lang/rust-bin'])
        self.assertEqual(d.plan(request('rust'), set(), set(), {'dev-lang/rust': 'ready'})['targets'], ['dev-lang/rust'])
        for name in ['dev-lang/rust', 'dev-lang/rust-bin']:
            self.assertEqual(d.plan(request('rust'), {name}, set(), AVAILABLE)['targets'], [])

    def test_codex_sources(self):
        plan = d.plan(request('codex'), set(), set(), AVAILABLE)
        self.assertEqual(plan['selected'], ['node', 'codex'])
        self.assertEqual(plan['targets'], ['net-libs/nodejs'])
        self.assertIn('--ignore-scripts', plan['operations'][-1])
        self.assertNotIn('sudo', str(plan))
        req = request('codex'); req['sources']['codex'] = 'official'
        self.assertEqual(d.plan(req, set(), set(), AVAILABLE)['targets'], ['dev-util/codex'])

    def test_invalid_empty_and_unsupported_source_requests(self):
        for req in [request(), request('--root=/tmp'), request('missing'), {'selected': 'git'}, {'selected': [4]}, {'selected': ['git'], 'sources': {'git': 'shell'}}]:
            with self.subTest(req=req), self.assertRaises(ValueError):
                d.plan(req, set(), set(), AVAILABLE)

    def test_dependency_cycles_are_rejected(self):
        manifest = json.loads(json.dumps(d.MANIFEST))
        manifest['tools'][0]['requires'] = ['git']
        with patch.object(d, 'MANIFEST', manifest), self.assertRaisesRegex(ValueError, 'Cyclic'):
            d.expand(['git'])

    def test_manifest_injection_and_invalid_package(self):
        manifest = json.loads(json.dumps(d.MANIFEST)); manifest['tools'][0]['packages'] = ['--root=/tmp']
        with patch.object(d, 'MANIFEST', manifest), self.assertRaises(ValueError): d.validate_manifest()


class IntegrationTests(unittest.TestCase):
    @contextlib.contextmanager
    def environment(self, req, native=None, flat=None, fail=False, decline=False):
        installed = set(native or [])
        apps = set(flat or [])
        events, commands, permissions = [], [], []
        class Session:
            def checkpoint(self): pass
            def consent(self, message):
                permissions.append(message)
                if decline: raise RuntimeError('declined')
            def run(self, args):
                commands.append(args)
                if fail:
                    installed.add(GIT)
                    raise RuntimeError('fixture transaction failed')
                if '/usr/bin/emerge' in args:
                    installed.update(args[args.index('--noreplace') + 1:])
                elif args[:2] == ['flatpak', 'install']:
                    apps.add(args[-1])
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_RUNTIME_DIR=directory), patch.object(d, 'Session', Session), patch.object(d, 'installed', side_effect=lambda: (installed.copy(), apps.copy())), patch.object(d, 'availability', return_value=AVAILABLE), patch.object(core, 'preflight'), patch.object(runtime, 'emit'), patch.object(portage_easy, 'pretend', return_value=planned()), patch.object(d, 'emit', side_effect=lambda **event: events.append(event)), patch.object(Path, 'read_text', return_value='ID=gentoo'):
            yield installed, apps, events, commands, permissions

    def test_full_install_review_and_repeat_skips(self):
        req = request('git')
        with self.environment(req) as (native, flat, events, commands, permissions):
            d.main('install', req)
            self.assertEqual(commands, [emerge(GIT, LFS)])
            self.assertIn(LFS, permissions[0])
            self.assertIn('--ask', commands[0])
            self.assertTrue(any('completed' in event for event in events))
            commands.clear(); d.main('install', req); self.assertEqual(commands, [])

    def test_decline_no_mutations(self):
        req = request('git')
        with self.environment(req, decline=True) as (_, _, events, commands, _):
            with self.assertRaisesRegex(RuntimeError, 'declined'): d.main('install', req)
            self.assertEqual(commands, [])
            self.assertEqual(next(e['failed'] for e in events if 'failed' in e), ['git'])

    def test_partial_failure_recovers_and_retries_missing_only(self):
        req = request('git')
        with self.environment(req, fail=True) as (native, _, events, commands, _):
            with self.assertRaisesRegex(RuntimeError, 'fixture transaction'): d.main('install', req)
            self.assertIn(GIT, native)
            self.assertIn({'tool_status': {'id': 'git', 'state': 'Failed'}}, events)
        with self.environment(req, native={GIT}) as (_, _, _, commands, _):
            d.main('install', req)
            self.assertEqual(commands[0][-1], LFS)
            self.assertNotIn(GIT, commands[0])

    def test_native_finishes_before_flatpak(self):
        req = request('vscode'); req['sources']['vscode'] = 'flatpak'
        with self.environment(req) as (_, _, _, commands, permissions):
            def q(*args):
                if args[:2] == ('flatpak', 'remotes'): return 0, 'flathub\thttps://dl.flathub.org/repo/\n', ''
                return 0, 'Microsoft Visual Studio Code', ''
            with patch.object(d, 'query', side_effect=q): d.main('install', req)
            self.assertEqual(commands[0][-1], FLATPAK)
            self.assertEqual(commands[1], ['flatpak', 'install', '--user', 'flathub', 'com.visualstudio.code'])
            self.assertEqual(len(commands), 2)

    def test_shared_lock_prevents_developer_and_gaming_overlap(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_RUNTIME_DIR=directory):
            with open(Path(directory) / 'gentooeasy-packages.lock', 'a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(RuntimeError, 'Another Gentoo Easy'):
                    with d.operation_lock(): self.fail('must not acquire')

    def test_untrusted_flatpak_remote_and_unavailable_app(self):
        session = unittest.mock.Mock()
        with patch.object(d, 'query', return_value=(0, 'flathub\thttps://untrusted.invalid/repo\n', '')), self.assertRaisesRegex(RuntimeError, 'unverified'):
            d.flathub(session, 'com.visualstudio.code')
        session.run.assert_not_called()
        with patch.object(d, 'query', side_effect=[(0, 'flathub\thttps://dl.flathub.org/repo/\n', ''), (1, '', 'missing')]), self.assertRaisesRegex(RuntimeError, 'unavailable'):
            d.flathub(session, 'com.visualstudio.code')
        session.run.assert_not_called()

    def test_official_flathub_added_only_after_permission_and_reverified(self):
        session = unittest.mock.Mock()
        with patch.object(d, 'query', side_effect=[(0, '', ''), (0, 'flathub\thttps://dl.flathub.org/repo\n', ''), (0, 'verified app', '')]):
            d.flathub(session, 'com.visualstudio.code')
        self.assertEqual(session.consent.call_count, 2)
        self.assertEqual(session.run.call_args_list[0].args[0], ['flatpak', 'remote-add', '--user', '--if-not-exists', 'flathub', 'https://dl.flathub.org/repo/flathub.flatpakrepo'])

    def test_npm_pins_version_disables_scripts_and_rejects_invalid_metadata(self):
        session = unittest.mock.Mock()
        metadata = json.dumps({'name': '@openai/codex', 'version': '1.2.3', 'dist.integrity': 'sha512-example'})
        with patch.object(d, 'query', side_effect=[(0, metadata, ''), (0, 'codex-cli 1.2.3', '')]), patch.object(d, 'emit'):
            d.npm_install(session)
        args = session.run.call_args.args[0]
        self.assertIn('--ignore-scripts', args); self.assertEqual(args[-1], '@openai/codex@1.2.3')
        self.assertNotIn('sudo', args); self.assertNotIn('-g', args)
        for invalid in ['{}', '{"name":"other","version":"1.2.3"}']:
            with patch.object(d, 'query', return_value=(0, invalid, '')), self.assertRaisesRegex(RuntimeError, 'Unexpected'):
                d.npm_install(session)

    def test_broken_upstream_binary_is_not_treated_as_installed(self):
        with patch.object(Path, 'is_file', return_value=True), patch.object(d, 'query', return_value=(1, '', 'missing executable dependency')):
            self.assertFalse(d.is_installed(d.tools()['codex'], 'upstream', set(), set()))

    def test_readiness_versions_toolkits_editors_and_missing_dependencies(self):
        events = []
        with patch.object(d, 'query', return_value=(0, 'fixture version 1.0', '')), patch.object(d, 'emit', side_effect=lambda **event: events.append(event)):
            d.report({GIT, LFS, 'gui-libs/gtk', 'gui-libs/libadwaita'}, {'com.visualstudio.code'}, {'vscode': 'flatpak'})
        text = ''.join(e.get('log', '') for e in events)
        for word in ['GCC', 'Python', 'Rust', 'Go', 'Node.js', 'Docker', 'Podman', 'Neovim', 'GTK4/libadwaita: installed', 'Missing essential development dependencies:']:
            self.assertIn(word, text)
        self.assertIn({'tool_status': {'id': 'vscode', 'state': 'Installed'}}, events)

    def test_readiness_panel_receives_report_and_probes_user_local_codex(self):
        events = []
        with patch.object(d, 'query', return_value=(0, 'fixture 1.0', '')) as probe, patch.object(Path, 'is_file', return_value=True), patch.object(d, 'emit', side_effect=lambda **event: events.append(event)):
            d.report(set(), set(), {'codex': 'upstream'})
        report = next(e for e in events if 'readiness_report' in e)
        self.assertIn('Codex: fixture 1.0', report['readiness_report'])
        self.assertIn('dev-build/make', report['missing_dependencies'])
        self.assertEqual(report['readiness_report'], ''.join(e.get('log', '') for e in events))
        self.assertTrue(any(call.args == (str(d.PREFIX / 'node_modules/.bin/codex'), '--version') for call in probe.call_args_list))

    def test_cancellation_after_native_stage_prevents_flatpak(self):
        req = request('vscode'); req['sources']['vscode'] = 'flatpak'
        with self.environment(req) as (native, _, events, commands, _):
            with patch.object(d.Session, 'checkpoint', side_effect=[None, None, RuntimeError('cancelled between stages')]):
                with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                    d.main('install', req)
            self.assertEqual(len(commands), 1)
            self.assertIn(FLATPAK, native)
            self.assertIn({'failed': ['vscode']}, events)


if __name__ == '__main__':
    unittest.main()
