"""Gaming backend. JSON-lines protocol; no GTK and no shell execution.

Requests on stdin: {"answer": "..."}, {"cancel": true}.
Portage remains interactive: every answer comes from the user, never defaults here.
"""
import fcntl
import glob
import json
import os
import errno
import pty
import re
import termios
from pathlib import Path
import queue
import selectors
import shutil
import subprocess
import sys
import threading

import management as core
import portage_easy

# id, title, Gentoo packages, Flathub app, recommended
CATALOG = [
    ('steam', 'Steam', ['games-util/steam-launcher'], 'com.valvesoftware.Steam', True),
    ('heroic', 'Heroic Games Launcher', ['games-util/heroic-bin'], 'com.heroicgameslauncher.hgl', True),
    ('lutris', 'Lutris', ['games-util/lutris'], 'net.lutris.Lutris', True),
    ('faugus', 'Faugus Launcher (optional)', ['games-util/faugus-launcher'], 'io.github.Faugus.faugus-launcher', False),
    ('mangohud', 'MangoHud', ['games-util/mangohud'], None, True),
    ('goverlay', 'GOverlay (advanced)', ['games-util/goverlay'], None, False),
    ('gamescope', 'Gamescope (advanced)', ['gui-wm/gamescope'], None, False),
    ('gamemode', 'GameMode', ['games-util/gamemode'], None, True),
    ('wine', 'Wine and Winetricks (advanced)', ['virtual/wine', 'app-emulation/winetricks'], None, False),
    ('protontricks', 'Protontricks (advanced)', ['app-emulation/protontricks'], 'com.github.Matoking.protontricks', False),
    ('umu', 'UMU Launcher (advanced)', ['games-util/umu-launcher'], None, False),
    ('vulkan', 'Vulkan tools and dependencies', ['dev-util/vulkan-tools', 'media-libs/vulkan-loader'], None, True),
]
# As root through the graphical password prompt, never through a terminal fallback.
ADMIN = ('pkexec', '--disable-internal-agent')
FLATPAK = 'sys-apps/flatpak'


def emit(**event):
    print(json.dumps(event), flush=True)


def query(*args):
    try:
        p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45, env={**os.environ, 'LC_ALL': 'C'})
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, '', str(e)


def supported(text):
    fields = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    return fields.get('ID', '').strip('"\'') == 'gentoo' or 'gentoo' in fields.get('ID_LIKE', '').strip('"\'').split()


def graphics(devices):
    """Require an existing bound driver; never select or replace kernel drivers."""
    packages = ['sys-apps/pciutils', 'dev-util/vulkan-tools', 'media-libs/vulkan-loader']
    for vendor, driver in devices:
        if (vendor, driver) in {('0x1002', 'amdgpu'), ('0x8086', 'i915'), ('0x8086', 'xe'), ('0x10de', 'nouveau')}:
            packages.append('media-libs/mesa')
        elif (vendor, driver) == ('0x10de', 'nvidia'):
            packages.append('x11-drivers/nvidia-drivers')
        else:
            raise RuntimeError(f'Unsupported GPU/driver {vendor}/{driver or "unbound"}. Configure a working Vulkan driver first; Gentoo Easy will not replace it.')
    if not devices:
        raise RuntimeError('No supported display GPU detected. Check the graphics driver before installing.')
    return list(dict.fromkeys(packages))


def devices():
    found = []
    for name in glob.glob('/sys/bus/pci/devices/*'):
        p = Path(name)
        if (p / 'class').read_text().strip().startswith('0x03'):
            driver = (p / 'driver').resolve().name if (p / 'driver').exists() else ''
            found.append(((p / 'vendor').read_text().strip(), driver))
    return found


def installed():
    native = set(core.installed_names())
    flat = set()
    if shutil.which('flatpak'):
        for scope in ('--user', '--system'):
            code, text, error = query('flatpak', 'list', scope, '--app', '--columns=application')
            if code:
                raise RuntimeError(f'Cannot inspect {scope} Flatpaks: {error}')
            flat.update(text.splitlines())
    return native, flat


def availability(names=None):
    """'ready' packages install as they are; 'blocked' ones need a setting first."""
    _, tree, _ = portage_easy.databases()
    if names is None:
        names = {name for item in CATALOG for name in item[2]} | {FLATPAK}
    result = {}
    for name in names:
        if tree.xmatch('bestmatch-visible', name):
            result[name] = 'ready'
        elif tree.cp_list(name):
            result[name] = 'blocked'
    return result


def plan(selected, native, flat, available, dependencies):
    """Gentoo packages first, Flathub when Gentoo has no ready package."""
    targets, fallbacks, missing = [p for p in dependencies if p not in native], [], []
    for key, title, packages, app, _ in CATALOG:
        if key not in selected or all(p in native for p in packages) or (app and app in flat):
            continue
        needed = [p for p in packages if p not in native]
        if all(available.get(p) == 'ready' for p in needed):
            targets += needed
        elif app:
            fallbacks.append((title, app))
        elif all(p in available for p in needed):
            targets += needed
        else:
            missing.append(title)
    if fallbacks and FLATPAK not in native:
        targets.insert(0, FLATPAK)
    return list(dict.fromkeys(targets)), fallbacks, missing


def install_packages(session, names):
    """Show Portage's plan, save approved settings, then let Portage ask once more."""
    for _ in range(6):
        session.checkpoint()
        emit(log='\nWorking out what needs to change…\n')
        result = portage_easy.pretend(['--noreplace', *names])
        if result['problems']:
            emit(log=result['output'] + '\n')
            raise RuntimeError(' '.join(result['problems']) + ' Nothing was installed.')
        changes = result['changes']
        if not changes:
            break
        explanation = portage_easy.explain(changes, result['reasons'])
        if 'package.unmask' in changes:
            raise RuntimeError('This needs a package that Gentoo or an overlay blocked on purpose. Install it from Software Search if you are sure.\n' + explanation)
        session.consent('Portage needs these settings before it can continue. /etc/portage is backed up first. Approve to save them.\n\n' + explanation)
        session.run(portage_easy.write_command(changes, prefix=ADMIN))
    else:
        raise RuntimeError('Portage kept asking for more settings. Nothing was installed.')
    rows = [f"{row['action']}: {row['name']} ({'ready-made' if row['binary'] else 'built on this computer'})" for row in result['packages']]
    session.consent('Install these packages? Download: ' + result['download'] + '. Building can take a while. Approve to continue. Portage then asks once more; answer below.\n\n' + '\n'.join(rows or names))
    session.run([*ADMIN, '/usr/bin/emerge', '--ask', '--verbose', '--noreplace', *names])


class Session:
    def __init__(self):
        self.messages = queue.Queue()
        self.cancelled = False
        def read():
            # Raw reads avoid buffered stdin locks during interpreter shutdown.
            pending = b''
            while True:
                chunk = os.read(sys.stdin.fileno(), 4096)
                if not chunk:
                    break
                pending += chunk
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    try:
                        message = json.loads(line)
                        if isinstance(message, dict):
                            self.messages.put(message)
                    except ValueError:
                        pass
            self.messages.put({'cancel': True, 'disconnect': True})
        threading.Thread(target=read, daemon=True).start()

    def checkpoint(self):
        while not self.messages.empty():
            self.cancelled |= bool(self.messages.get().get('cancel'))
        if self.cancelled:
            raise RuntimeError('Cancelled between stages. Completed transactions are preserved; retry to install the remaining packages.')

    def consent(self, message):
        self.checkpoint()
        emit(prompt=message)
        while True:
            msg = self.messages.get()
            if msg.get('cancel') or msg.get('answer', '').lower() not in ('y', 'yes'):
                raise RuntimeError('Stage declined. No further installation stages started.')
            return

    def run(self, args):
        self.checkpoint()
        emit(log='\nStage: ' + ('Save Portage settings (with backup)' if '/usr/bin/python3' in args[:3] and args[0] == ADMIN[0] else ' '.join(args)) + '\n')
        # A private PTY keeps native package-manager prompts interactive without
        # opening a terminal window. Polkit's terminal password fallback is disabled.
        master, slave = pty.openpty()
        settings = termios.tcgetattr(slave)
        settings[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, settings)
        selector = selectors.DefaultSelector()
        try:
            with subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave,
                                  env={**os.environ, 'LC_ALL': 'C', 'TERM': 'dumb', 'NO_COLOR': '1'}) as child:
                os.close(slave)
                slave = -1
                selector.register(master, selectors.EVENT_READ)
                while selector.get_map():
                    for key, _ in selector.select(.1):
                        try:
                            data = os.read(master, 4096)
                        except OSError as error:
                            if error.errno != errno.EIO:
                                raise
                            data = b''  # Linux PTY slave closed after process exit.
                        if data:
                            text = data.decode(errors='replace').replace('\r\n', '\n').replace('\r', '\n')
                            emit(log=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text))
                        else:
                            selector.unregister(master)
                    while not self.messages.empty():
                        msg = self.messages.get()
                        self.cancelled |= bool(msg.get('cancel'))
                        if msg.get('disconnect') and master != -1:
                            if selector.get_map():
                                selector.unregister(master)
                            os.close(master)
                            master = -1
                        if 'answer' in msg and master != -1:
                            try:
                                os.write(master, (msg['answer'] + '\n').encode())
                            except OSError as error:
                                if error.errno != errno.EIO:
                                    raise
                    # Never kill an active transaction for a stage cancellation.
                if child.wait():
                    raise RuntimeError('Installation command failed or authentication was cancelled. Ensure a desktop polkit authentication agent is running for administrator requests. Review the log, resolve the reported issue, and retry. Installed packages will be skipped.')
        finally:
            selector.close()
            if master != -1:
                os.close(master)
            if slave != -1:
                os.close(slave)
        self.checkpoint()


def check():
    if not supported(Path('/etc/os-release').read_text()):
        raise RuntimeError('Gaming setup needs Gentoo Linux.')
    if os.uname().machine != 'x86_64':
        raise RuntimeError('Gaming setup currently supports 64-bit Intel and AMD computers only.')
    native, flat = installed()
    gpu = devices()
    code, model, _ = query('lspci', '-nnk')
    display_lines = []
    in_gpu = False
    for line in model.splitlines():
        if line and not line[0].isspace():
            in_gpu = any(s in line for s in ('VGA ', '3D controller', 'Display controller'))
        if in_gpu:
            display_lines.append(line)
    display = '\n'.join(display_lines)
    emit(log='GPU model / graphics driver:\n' + (display or 'Model unavailable (installing pciutils will enable model lookup); detected vendor/driver: ' + str(gpu)) + '\n')
    code, text, error = query('vulkaninfo', '--summary')
    emit(log='Vulkan: ' + ('available\n' + text if code == 0 else 'unavailable or unverified: ' + error) + '\n')
    for _, title, packages, app, _ in CATALOG:
        state = 'installed' if all(p in native for p in packages) else 'Flatpak installed' if app in flat else 'missing: ' + ', '.join(p for p in packages if p not in native)
        emit(log=f'{title}: {state}\n')
    deps = graphics(gpu)
    if any(d == 'nvidia' for _, d in gpu) and 'x11-drivers/nvidia-drivers' not in native:
        raise RuntimeError('The NVIDIA driver in use was not installed through Portage. Gentoo Easy will not replace it.')
    emit(log='Missing graphics dependencies: ' + (', '.join(p for p in deps if p not in native) or 'none') + '\n')
    return native, flat, deps


def main(mode, selected):
    if mode == 'catalog':
        emit(catalog=[{'id': k, 'title': t, 'recommended': r} for k, t, _, _, r in CATALOG])
        return
    if mode not in ('check', 'install') or not set(selected) <= {x[0] for x in CATALOG}:
        raise RuntimeError('Invalid gaming request')
    native, flat, deps = check()
    if mode == 'check':
        return
    if not selected:
        raise RuntimeError('Select at least one gaming application.')
    session = Session()
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR', str(Path(os.environ.get('XDG_CACHE_HOME', str(Path.home() / '.cache'))) / 'gentooeasy')))
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Same lock as Gentoo Easy system updates; held throughout native and Flatpak stages.
    with (runtime / 'gentooeasy-packages.lock').open('a') as lock, (runtime / 'gentooeasy-update.lock').open('a') as update_lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(update_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('A Gentoo Easy package operation is already active.')
        session.checkpoint()
        core.preflight()
        targets, fallbacks, unavailable = plan(selected, native, flat, availability(), deps)
        emit(log='Gentoo packages: ' + (', '.join(targets) or 'none') + '\nFrom Flathub: ' + (', '.join(t for t, _ in fallbacks) or 'none') + '\n')
        if unavailable:
            note = 'Not in your package lists: ' + ', '.join(unavailable) + '. They are in the GURU overlay. Add it with Setup Gentoo Easy, then try again.'
            if not targets and not fallbacks:
                raise RuntimeError(note)
            emit(log=note + '\n')
        if targets:
            install_packages(session, targets)
        if fallbacks:
            # Never trust a user-defined remote just because it is named flathub.
            for title, app in fallbacks:
                session.checkpoint()
                code, info, err = query('flatpak', 'remotes', '--user', '--columns=name,url')
                if code:
                    raise RuntimeError('Cannot inspect Flatpak remotes: ' + err)
                remotes = dict(line.split('\t', 1) for line in info.splitlines() if '\t' in line)
                if 'flathub' not in remotes:
                    session.consent('Add the official Flathub remote to your user account for ' + title + '? Approve to allow.')
                    session.run(['flatpak', 'remote-add', '--user', '--if-not-exists', 'flathub', 'https://dl.flathub.org/repo/flathub.flatpakrepo'])
                elif remotes['flathub'].rstrip('/') != 'https://dl.flathub.org/repo':
                    raise RuntimeError('The flathub remote has an unexpected URL; verify it manually before retrying.')
                code, _, err = query('flatpak', 'remote-info', '--user', 'flathub', app)
                if code:
                    raise RuntimeError(f'{title} is unavailable from Flathub: {err}')
                session.consent(f'Install {title} from official Flathub for your user account? Approve to continue, then answer Flatpak prompts below.')
                session.run(['flatpak', 'install', '--user', 'flathub', app])
        native, flat = installed()
        done = [item for item in CATALOG if item[0] in selected and item[1] not in unavailable]
        incomplete = [t for _, t, ps, app, _ in done if not (all(p in native for p in ps) or app in flat)]
        incomplete += [p for p in deps if p not in native]
        if incomplete:
            raise RuntimeError('Still missing after installation: ' + ', '.join(incomplete))
        emit(completed=[item[1] for item in done])
        emit(log='\nCompleted applications:\n' + '\n'.join(item[1] for item in done) + '\n')
        code, text, error = query('vulkaninfo', '--summary')
        emit(log='Final Vulkan check: ' + ('available' if code == 0 else 'not verified; restart your session and check again: ' + error) + '\n')
        if unavailable:
            emit(warning=note)
        elif code:
            emit(warning='Applications installed, but Vulkan is not verified. Restart your session and run Gaming System Check; review graphics errors in the log.')
        emit(log='Steam Play / Proton: Open Steam → Settings → Compatibility. Enable Steam Play for other titles if offered and select Proton. Per game: Properties → Compatibility → Force a specific Steam Play compatibility tool. Steam downloads Proton when needed. No Steam configuration was overwritten.\n')


if __name__ == '__main__':
    try:
        main(sys.argv[1], sys.argv[2:])
        emit(done=True)
    except Exception as e:
        emit(error=str(e))
        sys.exit(1)
