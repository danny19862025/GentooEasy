"""Isolated desktop checks using made-up Portage answers; requires a graphical session."""
from pathlib import Path
import json, os, tempfile, subprocess
from concurrent.futures import ThreadPoolExecutor
ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix='gentooeasy-ui-') as directory:
 root=Path(directory); tools=root/'tools'; tools.mkdir()
 commands={
 'du':'#!/bin/bash\nfor ((i=0;i<100;i++)); do printf "du: Permission denied\\n" >&2; done\nprintf "2.5G /var/cache/distfiles\\n"\nexit 1\n',
 'flatpak':'#!/bin/bash\nexit 0\n',
 'curl':'#!/bin/bash\nif [[ "$*" == *releases/latest* ]]; then printf \'{"tag_name":"v9.0.0"}\'; else printf \'{"results": []}\'; fi\n',
 }
 for name,text in commands.items():
  p=tools/name;p.write_text(text);p.chmod(0o755)
 row=lambda name,repo='gentoo',**more: dict(name=name,repo=repo,version='1.2.3',description='Fixture',installed=False,binary=True,prebuilt=False,blocked='',slot='0',**more)
 ghostty={**row('gui-terms/ghostty'),'installed':True}
 plan=dict(packages=[dict(name='gui-terms/ghostty-1.2.3::gentoo',binary=True,action='Update'),dict(name='app-shells/fish-4.0::gentoo',binary=False,action='Update')],changes={},reasons={},problems=[],download='5 MiB',output='',explanation='')
 fixture=root/'portage.json'
 fixture.write_text(json.dumps({
  'portage-search':{'total':0,'packages':[]},
  'portage-search gentoo fire':{'total':1,'packages':[row('www-client/firefox')]},
  'portage-search gentoo ghost':{'total':1,'packages':[ghostty]},
  'portage-installed':[ghostty,row('app-shells/fish'),row('app-misc/local-tool','guru')],
  'portage-preview':plan,'portage-unused':['=virtual/old-1'],
  'portage-flags':dict(package='gui-terms/ghostty',repo='gentoo',version='1.2.3',installed=True,flags=[
   dict(flag='X',enabled=True,installed=True,locked='',group='',choice='',description='Add support for X11'),
   dict(flag='wayland',enabled=False,installed=False,locked='',group='',choice='off',description='Enable Wayland'),
   dict(flag='python_single_target_python3_14',enabled=True,installed=True,locked='on',group='PYTHON_SINGLE_TARGET',choice='',description='Build for Python 3.14')])}))
 env={**os.environ,'PATH':str(tools)+':'+os.environ['PATH'],'XDG_CONFIG_HOME':str(root/'config'),'XDG_DATA_HOME':str(root/'data'),'XDG_CACHE_HOME':str(root/'cache'),'GENTOOEASY_UI_FIXTURE':'1','GENTOOEASY_PORTAGE_FIXTURE':str(fixture),'GENTOOEASY_UI_SCREENSHOT':os.environ.get('GENTOOEASY_UI_SCREENSHOT', '/tmp/gentooeasy-native-preview.png')}
 # A private runtime folder hides the compositor's socket, so name it in full.
 display=env.get('WAYLAND_DISPLAY')
 if display and not display.startswith('/'): env['WAYLAND_DISPLAY']=str(Path(os.environ['XDG_RUNTIME_DIR'])/display)
 def check(item):
  i, test = item
  case_env={**env,'XDG_CONFIG_HOME':str(root/f'config-{i}'),'XDG_DATA_HOME':str(root/f'data-{i}'),'XDG_CACHE_HOME':str(root/f'cache-{i}')}
  home = root/f'home-{i}'
  runtime = root/f'runtime-{i}'
  home.mkdir()
  runtime.mkdir(mode=0o700)
  case_env.update(HOME=str(home), XDG_RUNTIME_DIR=str(runtime), GSETTINGS_BACKEND='memory', CARGO_HOME=os.environ.get('CARGO_HOME', str(Path.home()/'.cargo')), RUSTUP_HOME=os.environ.get('RUSTUP_HOME', str(Path.home()/'.rustup')))
  if test == 'appcleaner::tests::embedded_cleaner_workflow':
   isolated = home/'.cache/gentooeasy-cleaner-smoke-ci'
   isolated.mkdir(parents=True)
   case_env.update(GENTOOEASY_CLEANER_TEST_ROOT=str(isolated), XDG_DATA_HOME=str(isolated/'data'))
  if os.environ.get('GENTOOEASY_PREBUILT_TESTS') == '1':
   # Rust 1.100+ moved test binaries from target/debug/deps to target/debug/build.
   candidates = [*(ROOT/'target/debug/deps').glob('gentooeasy-*'), *(ROOT/'target/debug/build/gentooeasy').glob('*/out/gentooeasy-*')]
   binaries = [p for p in candidates if p.is_file() and os.access(p, os.X_OK)]
   binary = max(binaries, key=lambda p: p.stat().st_mtime_ns)
   command = [str(binary), test, '--ignored', '--exact', '--test-threads=1', '--nocapture']
  else:
   command = ['cargo', 'test', '--offline', test, '--', '--ignored', '--exact', '--test-threads=1', '--nocapture']
  result = subprocess.run(command, env=case_env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
  passed = result.returncode == 0 and '1 passed' in result.stdout
  return test, passed, result.stdout
 TESTS = ['ux_tests::native_search_and_guided_flows', 'management::tests::management_pages_build_without_system_operations', 'workbench::tests::pages_build_without_changes', 'gaming::tests::gaming_defaults_and_controls', 'developer::tests::developer_presets_sources_and_selection', 'github_release::tests::release_page_controls_and_invalid_url', 'portage::tests::preview_and_feature_windows', 'configs::workflow_tests::configs_workflow_ui', 'appcleaner::tests::embedded_cleaner_workflow', 'cloud::tests::cloud_tab_workflow', 'store::installed::tests::installed_rings_animate_settle_and_respect_reduced_motion', 'snapshots::tests::snapshot_dialog_selection_and_empty_backup_guard', 'snapshots::tests::delete_and_restore_windows_list_backups']
 subprocess.run(['cargo', 'test', '--offline', '--no-run'], check=True, cwd=ROOT)
 with ThreadPoolExecutor(4) as pool:
  results = list(pool.map(check, enumerate(TESTS)))
 for test, passed, output in results:
  print(('ok      ' if passed else 'FAILED  ') + test)
  if not passed: print(output)
 if not all(passed for _, passed, _ in results): raise SystemExit(1)
