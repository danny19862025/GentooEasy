"""Gentoo Easy management backend. JSON requests; no shell evaluation or live rollback.
All mutating operations are interactive terminal jobs, never GUI privilege escalation.
"""
import datetime
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import termios
import tempfile
import time

TERMINAL_LOG = None


class OperationError(Exception):
    code = None  # Exit status, when a command failed.


def run(args, cancel=None, timeout=45, accepted=(0,), interactive=False, merge=False):
    """Bounded diagnostics; atomic terminal transactions deliberately cannot be cancelled."""
    if cancel is not None and cancel.is_set():
        raise OperationError('Cancelled before command started')
    try:
        if interactive:
            return run_terminal(args, accepted)
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stdout if merge else stderr,
                                     env={**os.environ, 'LC_ALL': 'C'})
            started = time.monotonic()
            while child.poll() is None:
                if os.fstat(stdout.fileno()).st_size + os.fstat(stderr.fileno()).st_size > 2 * 1024 * 1024:
                    child.kill()
                    child.wait()
                    raise OperationError('Diagnostic output exceeded 2 MiB; inspect with the native tool')
                if (cancel and cancel.is_set()) or time.monotonic() - started > timeout:
                    child.terminate()
                    try:
                        child.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                    raise OperationError('Cancelled or timed out; diagnostic did not complete')
                time.sleep(.05)
            stdout.seek(0)
            stderr.seek(0)
            text = stdout.read(2 * 1024 * 1024).decode('utf-8', 'replace')
            error = stderr.read(65536).decode('utf-8', 'replace')
            if child.returncode not in accepted:
                raise OperationError(f'{args[0]} failed (exit {child.returncode}): {error or text}')
            return text.strip()
    except OSError as error:
        raise OperationError(f'{args[0]} unavailable: {error}') from error


def run_terminal(args, accepted):
    # A terminal output descriptor lets tools render and flush progress bars.
    # Keep stdin and the controlling terminal inherited: never relay or log
    # keyboard input, including sudo passwords and transaction responses.
    master, slave = os.openpty()
    with os.fdopen(master, 'rb', buffering=0) as output, os.fdopen(slave, 'wb', buffering=0) as terminal:
        attributes = termios.tcgetattr(terminal)
        attributes[1] &= ~termios.OPOST  # The outer terminal handles newlines.
        termios.tcsetattr(terminal, termios.TCSANOW, attributes)
        try:
            size = fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, bytes(8))
            fcntl.ioctl(terminal.fileno(), termios.TIOCSWINSZ, size)
        except (OSError, ValueError):
            fcntl.ioctl(terminal.fileno(), termios.TIOCSWINSZ,
                        struct.pack('HHHH', 24, 80, 0, 0))
        child = subprocess.Popen(args, stdin=None, stdout=terminal, stderr=subprocess.STDOUT,
                                 env={**os.environ, 'LC_ALL': 'C'})
        terminal.close()  # The reader must see EOF when the child closes its tty.
        with open(TERMINAL_LOG, 'ab') if TERMINAL_LOG else tempfile.TemporaryFile() as log:
            while True:
                try:
                    block = output.read(4096)
                except OSError as error:
                    if error.errno != errno.EIO:  # Linux PTY end of stream.
                        raise
                    break
                if not block:
                    break
                sys.stdout.buffer.write(block)
                sys.stdout.buffer.flush()
                log.write(block)
                log.flush()
        child.wait()
        if child.returncode not in accepted:
            error = OperationError(f'{args[0]} failed (exit {child.returncode}); review terminal output and View Logs')
            error.code = child.returncode
            raise error
        return ''


def optional(args):
    try:
        return run(args)
    except OperationError as error:
        return f'Unavailable: {error}'


def filesystem(runner=run):
    data = json.loads(runner(['findmnt', '--json', '--target', '/', '--output', 'TARGET,SOURCE,FSTYPE,OPTIONS']))
    mounts = data.get('filesystems', [])
    if len(mounts) != 1 or mounts[0].get('target') != '/':
        raise OperationError('Root mount could not be identified')
    return mounts[0]


def snapshot_backend(fs, snapper_config, timeshift_config):
    # Do not silently select a provider when both own configurations.
    if snapper_config and timeshift_config:
        return 'conflict'
    if fs.get('fstype') == 'btrfs' and snapper_config:
        return 'snapper'
    if timeshift_config:
        return 'timeshift'
    return 'files'


def snapshot_context():
    fs = filesystem()
    snapper = False
    try:
        config = Path('/etc/snapper/configs/root').read_text()
        snapper = bool(re.search(r'^SUBVOLUME="/"\s*$', config, re.M)) and bool(re.search(r'^FSTYPE="btrfs"\s*$', config, re.M))
    except OSError:
        pass
    timeshift_path = Path('/etc/timeshift/timeshift.json')
    timeshift = timeshift_path.exists()
    backend = snapshot_backend(fs, snapper, timeshift)
    if Path('/etc/snapper/configs/root').exists() and timeshift:
        backend = 'conflict'
    elif backend == 'timeshift':
        try:
            config = json.loads(timeshift_path.read_text())
            if not config.get('backup_device_uuid'):
                backend = 'files'
            elif str(config.get('btrfs_mode')).lower() == 'true' and (
                fs.get('fstype') != 'btrfs' or not re.search(r'(?:^|,)subvol=/@(?:,|$)', fs.get('options', ''))
            ):
                backend = 'files'
        except (ValueError, OSError):
            backend = 'files'
    return fs, backend


def snapshot_unavailable(fs, backend):
    """Plain-language reason a manual root snapshot cannot run, or None."""
    if backend in ('snapper', 'timeshift'):
        return None
    if backend == 'conflict':
        return ('Both Snapper and Timeshift are configured for this system. Pick one and remove the '
                'other configuration in its own tool; Gentoo Easy will not choose between them.')
    fstype = fs.get('fstype') or 'unknown'
    if fstype == 'btrfs':
        how = ('Install snapper and create a root config (sudo snapper -c root create-config /), '
               'or install Timeshift and set it up in BTRFS mode.')
    else:
        how = (f'Your root filesystem is {fstype}, which has no built-in snapshots. Install Timeshift '
               '(search for it in Software Centre; it comes from the GURU overlay), open it once and set it up in RSYNC mode with a backup drive.')
    return (f'No system snapshot tool is set up. {how} Then try Create Snapshot again. '
            'To back up just your config files, use Cloud Backup → Save to local file.')


def backups():
    fs, backend = snapshot_context()
    details = [f'Root filesystem: {fs}', f'Snapshot backend: {backend}',
               'Local snapshots do not protect against disk failure. Size may be shared, not reclaimable space.',
               'Portable ZIP backups work on ext4, XFS and other readable filesystems; they are file backups, not native snapshots.']
    if fs.get('fstype') == 'btrfs':
        details += [optional(['btrfs', 'subvolume', 'show', '/']), optional(['btrfs', 'subvolume', 'list', '/']), optional(['btrfs', 'filesystem', 'usage', '/'])]
    if backend == 'snapper':
        details.append(optional(['snapper', '-c', 'root', 'list']))
    elif backend == 'timeshift':
        details.append(optional(['timeshift', '--list']))
    elif backend == 'conflict':
        details.append('Both configurations exist. Resolve ownership in their tools before creating snapshots. No configuration is changed by Gentoo Easy.')
    else:
        details.append(snapshot_unavailable(fs, backend))
    return '\n\n'.join(details)


def package_managers(text):
    """Running Portage commands, from `ps -eo args=`."""
    names = {'emerge', 'ebuild', 'emaint', 'eclean', 'dispatch-conf', 'etc-update', 'packagekitd'}
    found = set()
    for line in text.splitlines():
        if '--pretend' in line.split():
            continue  # Previews change nothing, and this app runs them itself.
        for word in line.split()[:3]:
            if word.startswith('-'):
                continue
            if Path(word).name in names:
                found.add(Path(word).name)
    return found


def preflight(free=None, runner=run, building=True):
    """Cleaning up passes building=False: it must work on a full disk."""
    if not shutil.which('emerge'):
        raise OperationError('Portage was not found. Gentoo Easy needs a Gentoo system.')
    active = package_managers(runner(['ps', '-eo', 'args=']))
    if active:
        raise OperationError('Another package tool is running (' + ', '.join(sorted(active)) + '). Wait for it to finish.')
    if not building:
        return 'Ready'
    if free is None:
        folders = [path for path in ['/', '/var/tmp', '/var/cache/distfiles'] if Path(path).is_dir()]
        free = min(shutil.disk_usage(path).free for path in folders)
    if free < 2 * 1024**3:
        raise OperationError('Less than 2 GiB is free for downloads and builds. Free some space first.')
    if free < 10 * 1024**3:
        return 'Less than 10 GiB is free. Large packages may not fit while they are being built.'
    return 'Ready'


def updates():
    import portage_easy
    sections = []
    try:
        sections.append(preflight())
    except (OperationError, OSError) as error:
        sections.append('Not ready: ' + str(error))
    try:
        plan = portage_easy.preview({'kind': 'update'})
        rows = plan['packages']
        built = sum(not row['binary'] for row in rows)
        sections.append('This preview uses the package lists already on this computer. Updating refreshes them first.')
        sections.append(f"{len(rows)} package changes: {len(rows) - built} ready-made, {built} built on this computer. Download: {plan['download']}.\n"
                        + '\n'.join(f"{row['action']}: {row['name']}" for row in rows))
        if plan['changes']:
            sections.append('Settings Portage needs first:\n' + portage_easy.explain(plan['changes'], plan['reasons']))
        if plan['problems']:
            sections.append('Problems:\n' + '\n'.join(plan['problems']) + '\n\nPortage output:\n' + plan['output'])
    except OperationError as error:
        sections.append('Preview unavailable: ' + str(error))
    sections += [portage_easy.config_report(), portage_easy.news()]
    for scope in ['--user', '--system']:
        sections.append(f'Flatpak {scope[2:]} updates:\n' + optional(['flatpak', 'remote-ls', '--updates', scope, '--columns=application,version']))
    return '\n\n'.join(sections)


def driver_advice(pci, packages, video_cards):
    """Recommendations are evidence-based and never install a driver."""
    packages, cards = set(packages), set(video_cards.split())
    text = [f"VIDEO_CARDS in use: {' '.join(sorted(cards)) or 'not set'}"]
    lower = pci.lower()
    wanted = []
    if 'amd' in lower or 'advanced micro devices' in lower:
        wanted.append(('AMD', {'amdgpu', 'radeonsi'}, 'media-libs/mesa'))
    if 'intel' in lower:
        wanted.append(('Intel', {'intel'}, 'media-libs/mesa'))
    if 'nvidia' in lower:
        text.append('NVIDIA: either x11-drivers/nvidia-drivers with VIDEO_CARDS="nvidia", or the open nouveau driver with Mesa. Check which driver supports your card before changing anything.')
        if 'x11-drivers/nvidia-drivers' in packages:
            text.append('nvidia-drivers is installed. Rebuild it after every kernel change (emerge @module-rebuild), or set USE="dist-kernel" with a distribution kernel.')
        text.append('Secure Boot may need signed kernel modules.')
    for vendor, needed, package in wanted:
        missing = needed - cards
        if missing:
            text.append(f"{vendor}: consider adding {' '.join(sorted(missing))} to VIDEO_CARDS, depending on the age of the card.")
        if package not in packages:
            text.append(f'{vendor}: {package} is not installed.')
    if 'sys-kernel/linux-firmware' not in packages:
        text.append('sys-kernel/linux-firmware is not installed. Many graphics, Wi-Fi and Bluetooth devices need it.')
    text.append('32-bit games need abi_x86_32 graphics libraries. The Flatpak versions of Steam and Lutris bring their own.')
    return '\n'.join(text)


def installed_names(root=Path('/var/db/pkg')):
    names = set()
    for path in root.glob('*/*-[0-9]*'):
        match = re.fullmatch(r'(.+)-[0-9][^-]*(?:-r[0-9]+)?', path.name)
        if match and not path.name.startswith('-MERGING-'):
            names.add(f'{path.parent.name}/{match[1]}')
    return sorted(names)


def read_file(path):
    try:
        return Path(path).read_text(errors='replace')[:65536].strip()
    except OSError as error:
        return f'Unavailable: {error}'


def graphics_devices(pci):
    """lspci -nnk has one unindented device line followed by indented details."""
    blocks = []
    current = []
    for line in pci.splitlines():
        if line and not line[0].isspace():
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append(current)
    return '\n\n'.join('\n'.join(block) for block in blocks
                        if any(key in block[0] for key in ['VGA', '3D controller', 'Display controller']))


def hardware():
    pci = optional(['lspci', '-nnk'])
    graphics = graphics_devices(pci)
    packages = installed_names()
    cards = optional(['portageq', 'envvar', 'VIDEO_CARDS'])
    sections = ['CPU:\n' + optional(['lscpu']), 'RAM:\n' + read_file('/proc/meminfo'),
                'Motherboard: ' + read_file('/sys/class/dmi/id/board_name'),
                'Firmware: ' + read_file('/sys/class/dmi/id/bios_vendor') + ' ' + read_file('/sys/class/dmi/id/bios_version'),
                'Kernel: ' + optional(['uname', '-r']), 'PCI hardware / active drivers (graphics, network, audio):\n' + pci,
                'USB / Bluetooth:\n' + optional(['lsusb']), 'Network interfaces:\n' + optional(['ip', '-details', 'link']),
                'Bluetooth:\n' + optional(['bluetoothctl', 'list']),
                'Storage:\n' + optional(['lsblk', '--json', '-o', 'NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,MODEL']),
                'Driver review:\n' + driver_advice(graphics, packages, '' if cards.startswith('Unavailable') else cards),
                'Kernel warnings and errors (permission may be required):\n' + optional(['dmesg', '--level=err,warn'])[-20000:],
                'Secure Boot:\n' + optional(['mokutil', '--sb-state'])]
    return '\n\n'.join(sections)


def destination(value, must_exist=False):
    if not isinstance(value, str) or not value or '\x00' in value or '\n' in value:
        raise OperationError('Choose an absolute local path')
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts:
        raise OperationError('Choose an absolute local path without parent traversal')
    for part in [path, *path.parents]:
        if part.is_symlink():
            raise OperationError('Symlinked destinations are not supported')
    if path == Path('/') or path == Path.home() or not path.parent.is_dir():
        raise OperationError('Use a dedicated backup or new restore folder')
    if must_exist and not path.is_dir():
        raise OperationError('Repository folder must already exist')
    if not must_exist and path.exists():
        raise OperationError('Restore destination must not exist')
    return str(path)


def state_dir():
    path = Path(os.environ.get('XDG_STATE_HOME', Path.home() / '.local/state')) / 'gentooeasy/management'
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def history():
    rows = []
    for path in sorted(state_dir().glob('*.json'))[-30:]:
        try:
            record = json.loads(path.read_text())
            rows.append(json.dumps(record, indent=2))
            log = path.with_suffix('.log')
            if log.exists():
                with open(log, 'rb') as stream:
                    stream.seek(max(0, log.stat().st_size - 65536))
                    rows.append(stream.read().decode('utf-8', 'replace'))
        except (ValueError, OSError):
            rows.append(f'Unreadable record: {path.name}')
    return '\n\n'.join(rows) or 'No recorded management operations.'


def record_write(path, record):
    temporary = path.with_suffix('.tmp')
    with open(temporary, 'w', encoding='utf-8') as stream:
        os.chmod(temporary, 0o600)
        json.dump(record, stream, indent=2)
    temporary.replace(path)


RECOVERY = '''Root snapshot restoration is an offline guided operation.
1. Export important current files to a different disk. A snapshot is not a full-disk backup.
2. Record findmnt /, lsblk -f, /etc/fstab, subvolume IDs and the bootloader actually in use. Boot/EFI and nested subvolumes may not be captured.
3. Boot a compatible Gentoo live USB. Identify the correct device and mount the snapshot read-only for inspection. Verify its files and required boot/kernel data before proceeding.
4. Follow the configured provider's recovery guide for this exact layout. Root data/configuration captured in that snapshot will replace newer versions; excluded home/boot data needs separate recovery. Do not run a generic live rollback or assume changing the default subvolume changes boot entries.
5. Confirm the selected snapshot, scope, integrity, bootloader and target devices with an experienced administrator before applying recovery. A reboot is required to use the recovered root.
Gentoo Easy never changes bootloader configuration or performs a live root rollback.'''

POLICY = '''Automatic snapshots and retention are managed by the existing provider, not a second Gentoo Easy scheduler.
Review Snapper root configuration and its timers or cron jobs, or Timeshift scheduling and exclusions in its own interface. Do not enable two providers for the same root.
No retention policy is installed or executed by Gentoo Easy. Explicitly configure limits in your chosen provider only after verifying an external recovery copy. Preserve at least one validated recovery snapshot; provider cleanup may not enforce this for you.
Snapshot deletion: inspect the provider list and validate another recovery point first. Use its native interface for selected deletion; Gentoo Easy does not bulk-delete or enforce retention.
Pre-update backup is selected explicitly in Review Updates; failure stops the update.'''


def dispatch(request, interactive=False):
    action = request.get('action')
    if action == 'backups':
        return backups()
    if action == 'updates':
        return updates()
    if action == 'hardware':
        return hardware()
    if action == 'history':
        return history()
    if action == 'recovery':
        return RECOVERY
    if action == 'policy':
        return POLICY
    if action == 'compare':
        first, second = request.get('first', ''), request.get('second', '')
        if not all(re.fullmatch(r'[1-9][0-9]{0,9}', value) for value in [first, second]):
            raise OperationError('Enter two positive Snapper IDs from View Snapshots')
        if snapshot_context()[1] != 'snapper':
            raise OperationError('Comparison requires a verified, unambiguous Snapper root configuration')
        return run(['snapper', '-c', 'root', 'status', first + '..' + second])
    if action == 'acceleration':
        return optional(['glxinfo', '-B']) + '\n\n' + optional(['vulkaninfo', '--summary']) + '\nSoftware renderers such as llvmpipe/lavapipe indicate software rendering. A headless session may be unable to test graphics.'
    if action == 'firmware':
        return optional(['fwupdmgr', 'get-devices']) + '\n\n' + optional(['fwupdmgr', 'get-updates']) + '\nNo firmware is installed. Availability may use cached metadata; review fwupd and vendor instructions separately.'
    if action == 'snapshot-check':
        return snapshot_unavailable(*snapshot_context()) or 'ok'
    if not interactive:
        raise OperationError('This operation requires an explicitly approved interactive terminal')
    if os.geteuid() == 0:
        raise OperationError('Run Gentoo Easy as your normal user; elevate only individual commands')
    if action == 'snapshot':
        fs, backend = snapshot_context()
        if backend == 'snapper':
            return run(['sudo', 'snapper', '-c', 'root', 'create', '--type', 'single', '--description', 'Gentoo Easy manual snapshot'], interactive=True)
        if backend == 'timeshift':
            return run(['sudo', 'timeshift', '--create', '--comments', 'Gentoo Easy manual snapshot', '--tags', 'O'], interactive=True)
        raise OperationError(snapshot_unavailable(fs, backend))
    if action == 'flatpak':
        for scope in ['--user', '--system']:
            run(['flatpak', 'update', scope], interactive=True)
        return 'Flatpak operations completed'
    if action in {'restic-check', 'restic-export', 'restic-restore', 'restic-list'}:
        repository = destination(request.get('repository'), must_exist=True)
        # Do not inherit plaintext password or arbitrary shell password commands.
        for name in ['RESTIC_PASSWORD', 'RESTIC_PASSWORD_FILE', 'RESTIC_PASSWORD_COMMAND', 'RESTIC_REPOSITORY', 'RESTIC_REPOSITORY_FILE']:
            os.environ.pop(name, None)
        args = ['restic', '--repo', repository]
        if action == 'restic-check':
            args += ['check', '--read-data']
        elif action == 'restic-list':
            args += ['snapshots']
        elif action == 'restic-export':
            source = Path(request.get('source', '')).resolve(strict=True)
            home = Path.home().resolve()
            if source == home or not source.is_relative_to(home) or not source.is_dir():
                raise OperationError('Select a dedicated source folder inside your home; it may contain secrets')
            repo = Path(repository).resolve()
            if source == repo or repo.is_relative_to(source) or source.is_relative_to(repo):
                raise OperationError('Backup source and repository overlap')
            args += ['backup', '--', str(source)]
        else:
            snapshot = request.get('snapshot', '')
            if not re.fullmatch(r'[a-f0-9]{8,64}', snapshot):
                raise OperationError('Select a hexadecimal Restic snapshot ID')
            target = destination(request.get('destination'))
            # Create exclusively before restic so a pre-existing target cannot be overwritten.
            os.mkdir(target, 0o700)
            args += ['restore', snapshot, '--target', target, '--verify']
        return run(args, interactive=True)
    raise OperationError('Unknown management operation')


def execute(request, interactive=False):
    global TERMINAL_LOG
    if request.get('action') == 'history':
        return history()
    directory = state_dir()
    with open(directory / 'operation.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise OperationError('Another management operation is running') from error
        path = directory / f'{time.time_ns()}.json'
        record = {'action': request.get('action'), 'started': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  'status': 'running; if left in this state, completion is unknown after interruption'}
        if interactive:
            TERMINAL_LOG = path.with_suffix('.log')
            fd = os.open(TERMINAL_LOG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            record['terminal_log'] = str(TERMINAL_LOG)
            print('Persistent tool output:', TERMINAL_LOG, flush=True)
        record_write(path, record)
        try:
            result = dispatch(request, interactive)
            record.update(status='completed', output=result[:131072])
            return result or 'Completed; review terminal output.'
        except Exception as error:
            if TERMINAL_LOG:
                with open(TERMINAL_LOG, 'a') as log:
                    log.write(f'Operation failed: {error}\n')
            record.update(status='failed; transaction completion must be inspected', error=str(error),
                          recovery='Read the messages above and the build log Portage names, fix the reported problem, then try again. Packages that finished are kept.')
            raise
        finally:
            record_write(path, record)


if __name__ == '__main__':
    terminal = False
    exit_code = 0
    try:
        terminal = len(sys.argv) == 3 and sys.argv[1] == '--terminal'
        request = json.loads(sys.argv[2]) if terminal else json.load(sys.stdin)
        if terminal:
            print('Review operation and paths:', json.dumps(request, indent=2), flush=True)
            print('Atomic operations cannot be safely cancelled. Passwords are prompted by the tool and are never saved by Gentoo Easy.', flush=True)
            if request['action'] not in {'restic-check', 'restic-list'} and input('Type YES to proceed: ') != 'YES':
                raise OperationError('Cancelled before operation')
        print(execute(request, interactive=terminal))
    except Exception as error:
        print(f'Operation failed: {error}', file=sys.stderr)
        exit_code = 1
    finally:
        if terminal and sys.stdin.isatty():
            try:
                input('Press Enter to close this session. Persistent results are available in View Logs…')
            except (EOFError, KeyboardInterrupt):
                pass
    sys.exit(exit_code)
