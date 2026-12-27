"""Developer setup policy and planning; shared interactive runner is provided by Gentoo Easy.

MANIFEST is injected from data/developer-tools.json by the Rust process adapter.
No shell commands are assembled by the GUI. All subprocess arguments are arrays.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

import management as core
from gentooeasy_setup import ADMIN, FLATPAK, Session, availability, emit, install_packages, installed, supported

REGISTRY = 'https://registry.npmjs.org'
PREFIX = Path.home() / '.local/share/gentooeasy/developer/npm'
NAME = re.compile(r'^[a-z0-9][a-z0-9+_.-]*$')
PACKAGE = re.compile(r'^[a-z0-9-]+/[a-z0-9][a-z0-9+_-]*(\|[a-z0-9-]+/[a-z0-9][a-z0-9+_-]*)*$')


def query(*args, timeout=45):
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=timeout, env={**os.environ, 'LC_ALL': 'C', 'RUSTUP_AUTO_INSTALL': '0', 'RUSTUP_NO_UPDATE_CHECK': '1'})
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, '', str(e)


def tools():
    return {item['id']: item for item in MANIFEST['tools']}


def sources(item):
    choices = ['official'] if item['packages'] else []
    choices += [key for key in ('flatpak', 'upstream') if item.get(key)]
    return choices


def validate_manifest():
    items = tools()
    if len(items) != len(MANIFEST['tools']):
        raise ValueError('Duplicate developer tool ID')
    for item in items.values():
        if not NAME.fullmatch(item['id']) or not sources(item):
            raise ValueError('Invalid developer tool manifest')
        for name in item['packages']:
            if not PACKAGE.fullmatch(name):
                raise ValueError('Invalid package name in manifest')
        if not set(item.get('requires', [])) <= items.keys():
            raise ValueError('Unknown manifest dependency')
    for values in MANIFEST['presets'].values():
        if not set(values) <= items.keys():
            raise ValueError('Unknown preset item')


def expand(selected):
    items, result, visiting = tools(), [], set()
    def visit(key):
        if key in visiting:
            raise ValueError('Cyclic developer dependency')
        if key in result:
            return
        if key not in items:
            raise ValueError('Unknown selected tool: ' + key)
        visiting.add(key)
        for dep in items[key].get('requires', []):
            visit(dep)
        visiting.remove(key)
        result.append(key)
    for key in selected:
        visit(key)
    return result


def have(package, native):
    """'a/x|a/y' means either one is enough."""
    return any(name in native for name in package.split('|'))


def is_installed(item, source, native, flat):
    if source == 'flatpak':
        return item.get('flatpak') in flat
    if source == 'upstream':
        return (PREFIX / 'node_modules/.bin/codex').is_file() and query(str(PREFIX / 'node_modules/.bin/codex'), '--version')[0] == 0
    return bool(item['packages']) and all(have(p, native) for p in item['packages'])


def selected_source(item, choices):
    source = choices.get(item['id'], item.get('default_source', 'official'))
    if source not in sources(item):
        raise ValueError('Unsupported source for ' + item['title'])
    return source


def plan(request, native, flat, available):
    items = tools()
    requested = request.get('selected', [])
    if not isinstance(requested, list) or any(not isinstance(key, str) for key in requested):
        raise ValueError('Invalid tool selection')
    selected = expand(requested)
    choices = request.get('sources', {})
    if not isinstance(choices, dict) or not set(choices) <= items.keys():
        raise ValueError('Invalid developer source choices')
    if not selected:
        raise ValueError('Select at least one developer tool')
    # Explicit prerequisites are part of the review, never silently installed.
    selected_sources = {key: selected_source(items[key], choices) for key in selected}
    extra = []
    if 'distrobox' in selected and not native.intersection({'app-containers/docker', 'app-containers/podman'}) and not set(selected).intersection({'docker', 'podman'}):
        extra.append('podman')
    if 'upstream' in selected_sources.values():
        extra += ['node']
    selected = expand(extra + selected)
    for key in selected:
        selected_sources.setdefault(key, selected_source(items[key], choices))
    targets, steps = [], []
    for key in selected:
        item, source = items[key], selected_sources[key]
        if is_installed(item, source, native, flat):
            continue
        if source == 'official':
            missing = [p for p in item['packages'] if not have(p, native)]
            # The first name that exists is the one to install.
            names = [next((n for n in p.split('|') if n in available), None) for p in missing]
            if None in names:
                gone = ', '.join(p for p, n in zip(missing, names) if n is None)
                raise ValueError(f"{item['title']} is not in your package lists ({gone}). Choose another source for it, or add the GURU overlay with Setup Gentoo Easy.")
            targets += names
        elif source == 'flatpak':
            if FLATPAK not in native:
                targets.append(FLATPAK)
            steps.append(dict(id=key, kind='flatpak', app=item['flatpak']))
        else:
            steps.append(dict(id=key, kind='upstream'))
    targets = list(dict.fromkeys(targets))
    operations = []
    if targets:
        operations.append([*ADMIN, '/usr/bin/emerge', '--ask', '--verbose', '--noreplace', *targets])
    for step in steps:
        if step['kind'] == 'flatpak':
            operations.append(['flatpak', 'install', '--user', 'flathub', step['app']])
        else:
            operations.append(['npm', 'install', '--prefix', str(PREFIX), '--ignore-scripts', '--no-audit', '--no-fund', '--registry=' + REGISTRY, '--@openai:registry=' + REGISTRY, '@openai/codex@<verified version>'])
    return dict(selected=selected, sources=selected_sources, targets=targets, steps=steps, operations=operations)


VERSIONS = [('Git', ['git', '--version']), ('GCC', ['gcc', '--version']), ('Clang', ['clang', '--version']), ('LLVM', ['llvm-config', '--version']), ('Python', ['python', '--version']), ('pip', ['python', '-m', 'pip', '--version']), ('uv', ['uv', '--version']), ('Rust', ['rustc', '--version']), ('Cargo', ['cargo', '--version']), ('Go', ['go', 'version']), ('Node.js', ['node', '--version']), ('npm', ['npm', '--version']), ('OpenJDK', ['java', '-version']), ('Ruby', ['ruby', '--version']), ('PHP', ['php', '--version']), ('Docker', ['docker', '--version']), ('Podman', ['podman', '--version']), ('Codex', ['codex', '--version']), ('Neovim', ['nvim', '--version']), ('Emacs', ['emacs', '--version']), ('Visual Studio Code', ['code', '--version']), ('VSCodium', ['codium', '--version'])]


def report(native, flat, choices):
    lines = []
    def record(text):
        lines.append(text)
        emit(log=text)
    record('Development readiness report\n')
    for title, command in VERSIONS:
        if title == 'Codex' and choices.get('codex') == 'upstream':
            command = [str(PREFIX / 'node_modules/.bin/codex'), '--version']
        code, text, error = query(*command, timeout=8)
        result = (text or error).strip().splitlines()
        record(title + ': ' + (result[0] if code == 0 and result else 'not available / not configured') + '\n')
    for item in MANIFEST['tools']:
        source = selected_source(item, choices)
        status = 'Installed' if is_installed(item, source, native, flat) else 'Not Installed'
        emit(tool_status={'id': item['id'], 'state': status})
        record(f'{item["title"]} [{source}]: {status}\n')
    missing = [p for item in MANIFEST['tools'] if item.get('recommended') for p in item['packages'] if not have(p, native)]
    record('Missing essential development dependencies: ' + (', '.join(missing) or 'none') + '\n')
    for name, packages in [('GTK4/libadwaita', ['gui-libs/gtk', 'gui-libs/libadwaita']), ('Qt6', ['dev-qt/qtbase', 'dev-qt/qttools', 'dev-qt/qtdeclarative'])]:
        if all(p in native for p in packages):
            for module in (['gtk4', 'libadwaita-1'] if name == 'GTK4/libadwaita' else ['Qt6Core']):
                code, version, _ = query('pkg-config', '--modversion', module, timeout=8)
                if not code:
                    record(module + ' version: ' + version.strip() + '\n')
        record(name + ': ' + ('installed' if all(p in native for p in packages) else 'missing ' + ', '.join(p for p in packages if p not in native)) + '\n')
    record('Readiness describes installed tools, not running services. No shell, service, database, account or group configuration was changed.\n')

    emit(readiness_report=''.join(lines), missing_dependencies=missing)

@contextlib.contextmanager
def operation_lock():
    directory = Path(os.environ.get('XDG_RUNTIME_DIR', str(Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'gentooeasy')))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / 'gentooeasy-packages.lock').open('a') as lock, (directory / 'gentooeasy-update.lock').open('a') as update:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(update, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another Gentoo Easy package operation is active. Wait for it to finish and retry.')
        yield


def flathub(session, app):
    code, text, error = query('flatpak', 'remotes', '--user', '--columns=name,url')
    if code:
        raise RuntimeError('Cannot inspect Flatpak remotes: ' + error)
    remotes = dict(line.split('\t', 1) for line in text.splitlines() if '\t' in line)
    if 'flathub' not in remotes:
        session.consent('Add official Flathub for your account?\nExact operation: flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo')
        session.run(['flatpak', 'remote-add', '--user', '--if-not-exists', 'flathub', 'https://dl.flathub.org/repo/flathub.flatpakrepo'])
        code, text, error = query('flatpak', 'remotes', '--user', '--columns=name,url')
        remotes = dict(line.split('\t', 1) for line in text.splitlines() if '\t' in line)
    if code or remotes.get('flathub', '').rstrip('/') != 'https://dl.flathub.org/repo':
        raise RuntimeError('Refusing an unverified Flathub remote URL')
    code, info, error = query('flatpak', 'remote-info', '--user', 'flathub', app)
    if code:
        raise RuntimeError('Flatpak app unavailable: ' + app + ': ' + error)
    command = ['flatpak', 'install', '--user', 'flathub', app]
    session.consent(info + '\nInstall this sandboxed app?\n' + shlex.join(command))
    session.run(command)


def npm_install(session):
    code, text, error = query('npm', 'view', '@openai/codex', 'name', 'version', 'dist.integrity', '--json', '--registry=' + REGISTRY, '--@openai:registry=' + REGISTRY, '--ignore-scripts')
    if code:
        raise RuntimeError('Cannot validate official Codex npm package: ' + error)
    metadata = json.loads(text)
    version = metadata.get('version', '')
    if metadata.get('name') != '@openai/codex' or not re.fullmatch(r'\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?', version) or not metadata.get('dist.integrity', '').startswith('sha512-'):
        raise RuntimeError('Unexpected Codex npm metadata')
    command = ['npm', 'install', '--prefix', str(PREFIX), '--ignore-scripts', '--no-audit', '--no-fund', '--registry=' + REGISTRY, '--@openai:registry=' + REGISTRY, '@openai/codex@' + version]
    session.consent('Install the official Codex npm package at the pinned version below? Lifecycle scripts are disabled. No shell profile or global npm configuration changes are made.\nIntegrity: ' + metadata['dist.integrity'] + '\n' + shlex.join(command))
    session.run(command)
    code, text, error = query(str(PREFIX / 'node_modules/.bin/codex'), '--version')
    if code:
        raise RuntimeError('Codex installation did not pass its version check. No downloaded lifecycle script will be run automatically. ' + error)
    emit(log='Codex installed at ' + str(PREFIX / 'node_modules/.bin/codex') + '\n' + text)


def main(mode, request):
    validate_manifest()
    if mode == 'catalog':
        emit(catalog=MANIFEST['tools'], presets=MANIFEST['presets'])
        return
    if mode not in ('check', 'install') or not isinstance(request, dict):
        raise ValueError('Invalid developer request')
    if not supported(Path('/etc/os-release').read_text()):
        raise RuntimeError('Developer setup needs Gentoo Linux')
    native, flat = installed()
    if mode == 'check':
        report(native, flat, request.get('sources', {}))
        return
    session = Session()
    active = []
    with operation_lock():
        try:
            session.checkpoint()
            native, flat = installed()
            core.preflight()
            wanted = {n for item in tools().values() for p in item['packages'] for n in p.split('|')} | {FLATPAK}
            result = plan(request, native, flat, availability(wanted))
            for key in result['selected']:
                emit(tool_status={'id': key, 'state': 'Installed' if is_installed(tools()[key], result['sources'][key], native, flat) else 'Not Installed'})
            active = result['selected']
            review = 'Selected tools and required prerequisites:\n' + '\n'.join(tools()[key]['title'] + ' [' + result['sources'][key] + ']' for key in active)
            review += '\n\nExact operations (details are confirmed again when known):\n' + '\n'.join(shlex.join(args) for args in result['operations'])
            review += '\n\nPortage works out the full package list next and shows it before anything is installed. Services, shell profiles, databases, user groups and your own settings are not changed.'
            emit(log=review + '\n')
            session.consent(review)
            stages = len(result['steps']) + bool(result['targets'])
            finished = 0
            if result['targets']:
                install_packages(session, result['targets'])
                finished += 1
                emit(progress=finished / max(1, stages))
            for step in result['steps']:
                session.checkpoint()
                if step['kind'] == 'flatpak':
                    flathub(session, step['app'])
                else:
                    npm_install(session)
                finished += 1
                emit(progress=finished / max(1, stages))
            native, flat = installed()
            missing = [key for key in active if not is_installed(tools()[key], result['sources'][key], native, flat)]
            if missing:
                raise RuntimeError('Still missing after installation: ' + ', '.join(missing))
            for key in active:
                emit(tool_status={'id': key, 'state': 'Installed'})
            emit(completed=[tools()[key]['title'] for key in active], progress=1.0)
            emit(log='Developer setup complete. Services remain disabled unless you had already enabled them. Existing shell settings and user groups are preserved.\n')
        except Exception:
            # Recover from partial success by querying actual state, never assuming rollback.
            try:
                native, flat = installed()
                pending = []
                for key in active or expand(request.get('selected', [])):
                    source = selected_source(tools()[key], request.get('sources', {}))
                    complete = is_installed(tools()[key], source, native, flat)
                    emit(tool_status={'id': key, 'state': 'Installed' if complete else 'Failed'})
                    if not complete:
                        pending.append(key)
                emit(failed=pending)
            except Exception:
                emit(failed=active or request.get('selected', []))
            raise


if __name__ == '__main__':
    import sys
    try:
        main(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {})
        emit(done=True)
    except Exception as error:
        emit(error=str(error))
        sys.exit(1)
