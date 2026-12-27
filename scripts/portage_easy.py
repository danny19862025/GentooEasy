"""Everything Gentoo Easy knows about Portage.

Read-only questions use Portage's Python API or `emerge --pretend`. Changes run
only in the user's terminal, after an explanation and an explicit yes.
Settings are written by a small root helper that backs up /etc/portage first.
"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import xml.etree.ElementTree as ElementTree

import management as core

Error = core.OperationError


class Declined(Error):
    """The user answered no to Portage's own question."""


CP = r'[A-Za-z0-9_][A-Za-z0-9+_.-]*/[A-Za-z0-9_][A-Za-z0-9+_-]*'
REPO = r'[A-Za-z0-9_][A-Za-z0-9_-]*'
ATOM = re.compile(rf'{CP}(?:::{REPO})?')
EXACT = re.compile(rf'={CP}-[0-9][A-Za-z0-9._-]*')
FLAG = re.compile(r'[A-Za-z0-9][A-Za-z0-9+_@-]*')
KINDS = {'USE': 'package.use', 'keyword': 'package.accept_keywords',
         'license': 'package.license', 'mask': 'package.unmask'}
EXPLAIN = {
    'package.use': ('Optional features (USE flags)', 'Another package needs these features switched on or off.'),
    'package.accept_keywords': ('Testing versions', 'Gentoo has not marked these versions as stable yet. They usually work, but have had less testing.'),
    'package.license': ('Licences', 'These packages use a licence your system does not accept yet. Accepting it here means you agree to that licence.'),
    'package.unmask': ('Blocked packages', 'Gentoo or an overlay blocked these packages on purpose, for example because they are broken or insecure. Only continue if you know why.'),
}
EMERGE = ['emerge', '--ask=n', '--color=n', '--quiet=n', '--verbose']


def atom(value, exact=False):
    if isinstance(value, str) and (ATOM.fullmatch(value) or (exact and EXACT.fullmatch(value))):
        return value
    raise Error('Invalid Gentoo package name')


def atoms(values, exact=False):
    if not isinstance(values, list) or not values:
        raise Error('Choose at least one package')
    if len(values) > 200:
        raise Error('Choose 200 packages or fewer at a time')
    return list(dict.fromkeys(atom(value, exact) for value in values))


def databases():
    try:
        import portage
    except ImportError as error:
        raise Error('Portage was not found. Gentoo Easy needs a Gentoo system.') from error
    trees = portage.db[portage.root]
    return portage, trees['porttree'].dbapi, trees['vartree'].dbapi


# Search

def cache_dir():
    path = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'gentooeasy'
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def repo_stamp(location):
    """Changes whenever a repository is synced."""
    stamps = []
    for name in ('metadata/timestamp.chk', 'metadata/timestamp.commit', 'metadata/md5-cache', '.git/HEAD', '.git/FETCH_HEAD', '.git/index', 'profiles/repo_name', '.'):
        try:
            stamps.append(os.stat(os.path.join(location, name)).st_mtime_ns)
        except OSError:
            stamps.append(0)
    return stamps


def read_descriptions(location):
    """{category/package: description}, from the metadata cache when there is one."""
    from portage.versions import catpkgsplit
    found = {}
    cache = Path(location) / 'metadata/md5-cache'
    if cache.is_dir():
        for category in os.scandir(cache):
            if not category.is_dir():
                continue
            for entry in os.scandir(category.path):
                parts = catpkgsplit(category.name + '/' + entry.name)
                if not parts:
                    continue
                name = parts[0] + '/' + parts[1]
                if found.get(name):
                    continue
                try:
                    with open(entry.path, encoding='utf-8', errors='replace') as stream:
                        found[name] = next((line[12:].strip() for line in stream if line.startswith('DESCRIPTION=')), '')
                except OSError:
                    pass
        return found
    for ebuild in Path(location).glob('*/*/*.ebuild'):
        name = ebuild.parent.parent.name + '/' + ebuild.parent.name
        if not found.get(name):
            try:
                match = re.search(r'^DESCRIPTION="([^"]*)"', ebuild.read_text(errors='replace'), re.M)
            except OSError:
                continue
            found[name] = match.group(1).strip() if match else ''
    return found


def descriptions(repositories, folder=None):
    """Descriptions per repository; re-read only after that repository changed."""
    path = (folder or cache_dir()) / 'descriptions.json'
    try:
        stored = json.loads(path.read_text())
    except (OSError, ValueError):
        stored = {}
    result, changed = {}, False
    for name, location in repositories:
        stamp = [location, *repo_stamp(location)]
        entry = stored.get(name)
        if not isinstance(entry, dict) or entry.get('stamp') != stamp:
            entry = {'stamp': stamp, 'packages': read_descriptions(location)}
            changed = True
        result[name] = entry
    if changed or set(stored) != set(result):
        temporary = path.with_name(f'descriptions.{os.getpid()}.tmp')
        temporary.write_text(json.dumps(result))
        temporary.replace(path)
    return {name: entry['packages'] for name, entry in result.items()}


def rank(name, text, term):
    """Lower is better; None means no match."""
    short, term = name.split('/')[1].lower(), term.lower()
    if term in (short, name.lower()):
        return 0
    if short.startswith(term):
        return 1
    if term in name.lower():
        return 2
    words = term.split()
    haystack = (name + ' ' + text).lower()
    return 3 if words and all(word in haystack for word in words) else None


def binary_packages(settings, roots=('/var/cache/edb/binhost', '/var/cache/binhost')):
    """Exact versions Gentoo offers ready-made, if this system downloads them."""
    options = settings.get('EMERGE_DEFAULT_OPTS', '') or ''
    if 'getbinpkg' not in settings.features and '--getbinpkg' not in options and not re.search(r'(?:^|\s)-\w*g', options):
        return set()
    found = set()
    for root in roots:
        for path in Path(root).glob('**/Packages'):
            try:
                with open(path, encoding='utf-8', errors='replace') as stream:
                    found.update(line[5:].strip() for line in stream if line.startswith('CPV: '))
            except OSError:
                pass
    return found


def plain_mask(reasons):
    """Portage's masking status in everyday words."""
    words = []
    for reason in reasons:
        if 'license' in reason:
            words.append('needs you to accept its licence')
        elif reason.startswith('~'):
            words.append('testing version')
        elif 'keyword' in reason:
            words.append('unfinished or not made for this kind of computer')
        elif 'package.mask' in reason or 'profile' in reason:
            words.append('blocked by Gentoo or the overlay')
        else:
            words.append(reason)
    return ', '.join(dict.fromkeys(words))


def best_version(portage, tree, name, repo):
    """The version emerge would choose, and why it is held back, if it is."""
    pinned = f'{name}::{repo}'
    best = tree.xmatch('bestmatch-visible', pinned)
    if best:
        return best, ''
    versions = tree.match(pinned) or tree.xmatch('match-all', pinned)
    if not versions:
        return '', ''
    ordinary = [v for v in versions if '9999' not in portage.versions.cpv_getversion(v)]
    best = (ordinary or versions)[-1]
    reasons = portage.getmaskingstatus(best, settings=portage.config(clone=tree.settings), portdb=tree, myrepo=repo)
    return best, plain_mask(reasons) or 'not available for this system'


# Language modules share names with well-known programs (dev-ruby/git); list them later.
LIBRARIES = tuple(f'dev-{name}/' for name in ('go', 'haskell', 'java', 'lisp', 'lua', 'ml', 'perl', 'php', 'python', 'ruby', 'scheme', 'tcltk')) + ('app-emacs/', 'app-vim/', 'virtual/', 'sec-policy/')


def search(request):
    terms, scope = request.get('terms'), request.get('scope')
    if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and 0 < len(t) <= 200 for t in terms):
        raise Error('Type something to search for')
    portage, tree, installed = databases()
    repositories = [(repo.name, repo.location) for repo in tree.settings.repositories if repo.location]
    matches = []
    for repo, packages in descriptions(repositories).items():
        if scope in ('gentoo', 'overlays') and (repo == 'gentoo') != (scope == 'gentoo'):
            continue
        for name, text in packages.items():
            if name.startswith(('acct-user/', 'acct-group/')):
                continue  # System accounts; Portage adds them when needed.
            scores = [score for score in (rank(name, text, term) for term in terms) if score is not None]
            if scores:
                matches.append((min(scores), not installed.cp_list(name), name.startswith(LIBRARIES), name, repo, text))
    matches.sort()
    total = len(matches)
    binaries = binary_packages(tree.settings)
    rows = []
    for *_, name, repo, text in matches[:150]:
        best, blocked = best_version(portage, tree, name, repo)
        if not best:
            continue
        present = installed.match(name)
        rows.append({
            'name': name, 'repo': repo, 'description': text or 'No description',
            'version': portage.versions.cpv_getversion(best),
            'installed': bool(present) and installed.aux_get(present[-1], ['repository'])[0] in (repo, ''),
            'binary': str(best) in binaries, 'prebuilt': name.endswith('-bin'), 'blocked': blocked})
    return {'total': total, 'packages': rows}


# Installed software

def installed_packages(everything=False):
    portage, _, tree = databases()
    if everything:
        names = tree.cp_all()
    else:
        path = Path(portage.settings['EROOT']) / 'var/lib/portage/world'
        try:
            lines = path.read_text().split()
        except FileNotFoundError:
            lines = []
        except OSError as error:
            raise Error(f'Cannot read the list of software you installed: {error}') from error
        names = [portage.dep.Atom(line, allow_repo=True, allow_wildcard=True).cp for line in lines if not line.startswith('@')]
    rows = []
    for name in sorted(set(names)):
        for cpv in tree.match(name):
            repo, slot = tree.aux_get(cpv, ['repository', 'SLOT'])
            rows.append({'name': name, 'version': portage.versions.cpv_getversion(cpv), 'repo': repo, 'slot': slot.split('/')[0]})
    return rows


# USE flags

def flag_descriptions(name, repositories):
    """General descriptions, then more specific ones from the package itself."""
    general, specific = {}, {}
    for _, location in repositories:
        profiles = Path(location) / 'profiles'
        for path in [profiles / 'use.desc', *sorted((profiles / 'desc').glob('*.desc'))]:
            prefix = '' if path.name == 'use.desc' else path.stem + '_'
            try:
                lines = path.read_text(errors='replace').splitlines()
            except OSError:
                continue
            for line in lines:
                if ' - ' in line and not line.startswith('#'):
                    flag, text = line.split(' - ', 1)
                    general.setdefault(prefix + flag.strip(), text.strip())
        try:
            root = ElementTree.parse(Path(location) / name / 'metadata.xml').getroot()
        except (OSError, ElementTree.ParseError):
            continue
        for item in root.iterfind('./use/flag'):
            if item.get('name'):
                specific[item.get('name')] = ' '.join(''.join(item.itertext()).split())
    return {**general, **specific}


def flags(request):
    pinned = atom(request.get('package'))
    name = pinned.split('::')[0]
    portage, tree, installed = databases()
    present = installed.match(name)
    repo = pinned.split('::')[1] if '::' in pinned else (installed.aux_get(present[-1], ['repository'])[0] if present else '')
    if not repo or not tree.xmatch('match-all', f'{name}::{repo}'):
        candidates = tree.cp_list(name)
        if not candidates:
            raise Error(f'{name} is not in any repository on this system')
        repo = tree.aux_get(candidates[-1], ['repository'])[0]
    best, _ = best_version(portage, tree, name, repo)
    settings = portage.config(clone=tree.settings)
    settings.setcpv(best, mydb=tree)
    enabled = set(settings['PORTAGE_USE'].split())
    built = set(installed.aux_get(present[-1], ['USE'])[0].split()) if present else set()
    texts = flag_descriptions(name, [(r.name, r.location) for r in tree.settings.repositories if r.location])
    expand = [value.lower() + '_' for value in settings.get('USE_EXPAND', '').split()]
    mine = managed_flags(name)
    rows = []
    for item in sorted(set(tree.aux_get(best, ['IUSE'], myrepo=repo)[0].split()), key=lambda f: f.lstrip('+-')):
        flag = item.lstrip('+-')
        # A forced flag is always on and a masked flag always off, whatever the user picks.
        locked = 'on' if flag in settings.useforce and flag not in settings.usemask else 'off' if flag in settings.usemask else ''
        rows.append({'flag': flag, 'enabled': flag in enabled, 'installed': flag in built, 'locked': locked,
                     'group': next((prefix[:-1] for prefix in expand if flag.startswith(prefix)), ''),
                     'choice': mine.get(flag, ''), 'description': texts.get(flag, 'No description provided')})
    return {'package': name, 'repo': repo, 'version': portage.versions.cpv_getversion(best), 'installed': bool(present), 'flags': rows}


# Previews

ROW = re.compile(r'^\[(ebuild|binary|blocks|uninstall)\s*([^\]]*)\]\s+(\S+)')
SIZE = re.compile(r'Size of downloads: ([\d,. ]+ ?\w+)')


def allowed_line(kind, line):
    package = rf'(?:>=|<=|=|~|>|<)?{CP}(?:-[0-9][A-Za-z0-9._-]*)?(?::[A-Za-z0-9_./=-]+)?(?:::{REPO})?'
    rest = {'package.use': r'(?:\s+-?[A-Za-z0-9][A-Za-z0-9+_@-]*)+',
            'package.accept_keywords': r'(?:\s+(?:[~-]?[A-Za-z0-9-]+|\*\*|~\*|\*))*',
            'package.license': r'(?:\s+[A-Za-z0-9@][A-Za-z0-9+_.@-]*)+',
            'package.unmask': ''}[kind]
    return bool(re.fullmatch(package + rest, line))


def parse_plan(text):
    """Turn `emerge --pretend` output into packages, needed settings and problems."""
    packages, changes, reasons, problems = [], {}, {}, []
    kind, notes = None, []
    for line in text.splitlines():
        header = re.match(r'^The following (USE|keyword|license|mask) changes are necessary to proceed:', line)
        if header:
            kind, notes = KINDS[header.group(1)], []
            continue
        if kind:
            clean = line.strip()
            if not clean:
                kind = None
            elif clean.startswith('#'):
                notes.append(clean.lstrip('# '))
            elif not clean.startswith('(see '):
                if not allowed_line(kind, clean):
                    raise Error('Portage asked for a setting Gentoo Easy does not understand: ' + clean)
                changes.setdefault(kind, []).append(clean)
                reasons[clean] = next((n for n in notes if n.startswith('required by')), '')
                notes = []
            continue
        row = ROW.match(line)
        if row:
            action, state, name = row.groups()
            state = state.replace('~', '').replace('#', '').replace('*', '')
            if action == 'blocks':
                if 'B' in state:
                    problems.append(f'{name} blocks this change.')
                continue
            packages.append({'name': name, 'binary': action == 'binary', 'action': (
                'Remove' if action == 'uninstall' else 'Downgrade' if 'D' in state else 'Update' if 'U' in state
                else 'Rebuild' if 'R' in state else 'New version' if 'S' in state else 'Install')})
    if 'gui-wm/hyprland' in text and not packages:
        problems.append('Hyprland is not in Gentoo or GURU. It needs an overlay that provides it, such as hyproverlay.')
    for pattern, message in [
        (r'cannot be\s*\n?\s*\*?\s*installed at the same time', 'Some of these packages cannot be installed together.'),
        (r'there are no ebuilds to satisfy', 'A required package is missing from your repositories. Refresh them and try again.'),
        (r'there are no ebuilds built with USE flags to satisfy', 'Portage could not find a set of features that works for every package.'),
        (r'have been masked', 'A required package is blocked and Portage found no way around it.')]:
        if re.search(pattern, text):
            problems.append(message)
    if 'resulting in a slot conflict' in text:
        names = re.findall(r'^([a-z0-9-]+/[\w+-]+):\S+$', text.split('resulting in a slot conflict', 1)[1], re.M)
        problems.append(f"Two versions of {', '.join(dict.fromkeys(names)) or 'the same package'} are needed at once. "
                        'Update your system and try again. If you chose several packages, try them one at a time.')
    size = SIZE.search(text)
    return {'packages': packages, 'changes': changes, 'reasons': reasons, 'problems': list(dict.fromkeys(problems)),
            'download': size.group(1).strip() if size else '0 KiB'}


def pretend(arguments, runner=None):
    runner = runner or core.run
    text = runner([*EMERGE, '--pretend', '--autounmask=y', *arguments], timeout=600, accepted=(0, 1), merge=True)
    plan = parse_plan(text)
    if not plan['packages'] and not plan['changes'] and not plan['problems']:
        if re.search(r'^(?:emerge: |!!! )', text, re.M):
            plan['problems'].append('Portage could not prepare this change.')
    plan['output'] = text[-20000:]
    return plan


WORLD = ['--update', '--deep', '--newuse', '@world']


def preview(request):
    kind = request.get('kind')
    if kind == 'install':
        plan = pretend(['--noreplace', *atoms(request.get('packages'))])
    elif kind == 'update':
        plan = pretend(WORLD)
    else:
        raise Error('Unknown preview')
    plan['explanation'] = explain(plan['changes'], plan['reasons'])
    return plan


def parse_cleanup(text):
    line = re.search(r'^All selected packages: (.*)$', text, re.M)
    if line:
        return [atom(value, exact=True) for value in line.group(1).split()]
    if re.search(r'No packages selected for removal|Number to remove:\s+0', text):
        return []
    raise Error('Portage could not work out what is unused. Update your system first, then try again.\n\n' + text[-3000:])


def unused(runner=None):
    runner = runner or core.run
    return parse_cleanup(runner(['emerge', '--ask=n', '--color=n', '--quiet=n', '--pretend', '--depclean'], timeout=600, accepted=(0, 1), merge=True))


# News and configuration files

def news():
    return ('Gentoo news tells you about changes that need your attention. Unread items: '
            + core.optional(['eselect', '--colour=no', 'news', 'count', 'new']).strip()
            + '\n\n' + core.optional(['eselect', '--colour=no', 'news', 'list']))


def config_updates(folders=None, unreadable=None):
    """Files waiting for review; folders only root can read are added to `unreadable`."""
    if folders is None:
        _, tree, _ = databases()
        folders = shlex.split(tree.settings.get('CONFIG_PROTECT', '/etc'))
    found = []
    for folder in folders:
        for root, _, names in os.walk(folder, onerror=lambda error: unreadable is not None and unreadable.append(error.filename)):
            for name in names:
                match = re.fullmatch(r'\._cfg\d{4}_(.+)', name)
                if match:
                    found.append(os.path.join(root, match.group(1)))
    return sorted(set(found))


def config_report():
    unreadable = []
    waiting = config_updates(unreadable=unreadable)
    hidden = (f'\n\n{len(unreadable)} folders can only be read by an administrator and were not checked. '
              'Review config files checks them too.') if unreadable else ''
    if not waiting:
        return 'No configuration files are waiting for review.' + hidden
    return ('Updates brought new versions of these configuration files. Your own versions are still in use.\n\n'
            + '\n'.join(waiting) + '\n\nChoose Review config files to compare them and pick what to keep.' + hidden)


# Settings in /etc/portage

BEGIN, END = '# BEGIN Gentoo Easy', '# END Gentoo Easy'

# Runs as root with python3 -I. Arguments: JSON {file kind: [lines]}, /etc/portage, backup folder.
ROOT_WRITE = r'''
import json, os, pathlib, sys, tarfile, tempfile, time
BEGIN, END = '# BEGIN Gentoo Easy', '# END Gentoo Easy'
KINDS = {'package.use', 'package.accept_keywords', 'package.license', 'package.unmask'}
changes, base, backups = json.loads(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
if not changes or not set(changes) <= KINDS:
    raise SystemExit('Unexpected settings; nothing was changed')
backups.mkdir(parents=True, exist_ok=True, mode=0o700)
fd, name = tempfile.mkstemp(prefix=time.strftime('portage-%Y%m%d-%H%M%S-'), suffix='.tar.gz', dir=backups)
with os.fdopen(fd, 'wb') as stream, tarfile.open(fileobj=stream, mode='w:gz') as archive:
    archive.add(base, arcname='portage')
print('Backup saved:', name)

def merge(kind, old, new):
    entries = {}
    for line in old + new:
        fields = line.split()
        if not fields or fields[0].startswith('#'):
            continue
        values = entries.setdefault(fields[0], [])
        for value in fields[1:]:
            reset = value.startswith('default:')
            flag = value[8:] if reset else value.lstrip('-')
            if kind == 'package.use':
                values[:] = [v for v in values if v.lstrip('-') != flag]
            if not reset and value not in values:
                values.append(value)
    return [' '.join([key, *values]) for key, values in entries.items() if values or kind in ('package.unmask', 'package.accept_keywords')]

for kind, lines in changes.items():
    target = base / kind
    if not target.exists():
        target.mkdir(mode=0o755)
    if target.is_dir():
        target = target / 'zz-gentoo-easy'
    if target.is_symlink():
        raise SystemExit(f'{target} is a link; nothing was changed there')
    text = target.read_text() if target.exists() else ''
    before, old, after = text, [], ''
    if BEGIN in text and END in text:
        before, rest = text.split(BEGIN, 1)
        block, after = rest.split(END, 1)
        old = block.splitlines()
    body = merge(kind, old, lines)
    before = before.rstrip('\n')
    new = (before + '\n' if before else '') + '\n'.join([BEGIN, *body, END]) + (after if after.strip() else '\n')
    # Beside the target, so replacing also works when package.use links to another disk.
    fd, temporary = tempfile.mkstemp(prefix='.gentoo-easy-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o644)
            if target.exists():
                info = target.stat()
                os.fchown(stream.fileno(), info.st_uid, info.st_gid)
                os.fchmod(stream.fileno(), info.st_mode & 0o7777)
            stream.write(new)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise
    print('Saved:', target)
'''
BACKUPS = '/var/backups/gentoo-easy'


def managed_flags(name, base='/etc/portage'):
    """This app's own choices for one package: {flag: 'on' | 'off'}."""
    path = Path(base) / 'package.use'
    path = path / 'zz-gentoo-easy' if path.is_dir() else path
    try:
        text = path.read_text()
    except OSError:
        return {}
    if BEGIN not in text or END not in text:
        return {}
    result = {}
    for line in text.split(BEGIN, 1)[1].split(END, 1)[0].splitlines():
        fields = line.split()
        if fields and fields[0] == name:
            result.update({flag.lstrip('-'): 'off' if flag.startswith('-') else 'on' for flag in fields[1:]})
    return result


def write_command(changes, prefix=('sudo',), base='/etc/portage', backups=BACKUPS):
    for kind, lines in changes.items():
        if kind not in KINDS.values():
            raise Error('Unknown Portage setting')
        for line in lines:
            if not allowed_line(kind, line.replace(' default:', ' ')):
                raise Error('Refusing to write an unexpected setting: ' + line)
    return [*prefix, '/usr/bin/python3', '-I', '-c', ROOT_WRITE, json.dumps(changes), base, backups]


def explain(changes, reasons=None):
    lines = []
    for kind, entries in changes.items():
        title, text = EXPLAIN[kind]
        lines += ['', title, '  ' + text]
        for entry in entries:
            reason = (reasons or {}).get(entry, '')
            if reason.endswith('(argument)'):
                reason = 'the package you chose'
            lines.append('    ' + entry + (f'   ({reason})' if reason else ''))
    return '\n'.join(lines).strip()


# Terminal operations

def say(text=''):
    print(text, flush=True)


def agree(question):
    return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')


def prepare(arguments):
    """Plan, explain needed settings, save them once approved, and plan again."""
    for _ in range(6):
        say('Working out what needs to change…')
        plan = pretend(arguments)
        if plan['problems']:
            say(plan['output'])
            raise Error(' '.join(plan['problems']) + ' Nothing was installed.')
        if not plan['changes']:
            return plan
        say('\nPortage needs these settings before it can continue:\n\n' + explain(plan['changes'], plan['reasons']))
        say('\n/etc/portage is backed up first. The settings go in files named zz-gentoo-easy, or in a marked section.')
        if 'package.unmask' in plan['changes'] and input('\nUnblocking can break your system. Type UNMASK to allow it: ') != 'UNMASK':
            raise Error('Stopped. No settings were changed.')
        if not agree('\nSave these settings?'):
            raise Error('Stopped. No settings were changed.')
        core.run(write_command(plan['changes']), interactive=True)
        say()
    raise Error('Portage kept asking for more settings. Review the messages above before trying again.')


def emerge(*arguments, prefix=('sudo',)):
    try:
        core.run([*prefix, 'emerge', '--ask', '--verbose', *arguments], interactive=True)
    except Error as error:
        if error.code in (130, -2):  # Portage's status for "No" and Ctrl+C.
            raise Declined('Stopped in Portage. See the messages above for anything that had already finished.') from error
        raise


def check_space():
    note = core.preflight()
    if note != 'Ready':
        say(note + '\n')


def flatpak_install(remote, app):
    """Install for this account if it has the source, otherwise for the whole computer."""
    for scope in ('--user', '--system'):
        if remote in core.run(['flatpak', 'remotes', scope, '--columns=name']).split():
            core.run(['flatpak', 'install', scope, '--', remote, app], interactive=True)
            return
    raise Error(f'The Flatpak source {remote} is not set up. Run Setup Gentoo Easy first.')


def install(request):
    names = atoms(request['packages']) if request.get('packages') else []
    apps = request.get('flatpaks') or []
    if not names and not apps:
        raise Error('Choose at least one package')
    for app in apps:
        if not all(isinstance(app.get(k), str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', app[k]) for k in ('id', 'remote')):
            raise Error('Invalid Flatpak application')
    if names:
        check_space()
        plan = prepare(['--noreplace', *names])
        if plan['packages']:
            built = sum(not p['binary'] for p in plan['packages'])
            say(f"{len(plan['packages'])} packages: {len(plan['packages']) - built} ready-made, {built} built on this computer. Building can take a while.\n")
        emerge('--noreplace', *names)
    for app in apps:
        flatpak_install(app['remote'], app['id'])
    waiting = config_updates() if names else []
    return 'Finished.' + (f' {len(waiting)} configuration files are waiting for review in System Updates.' if waiting else '')


def remove(request):
    name = atom(request.get('package')).split('::')[0]
    core.preflight(building=False)
    say('Portage only removes a package when nothing else needs it.\n')
    emerge('--depclean', name)
    # Portage reports success even when it keeps a package that is still needed.
    if name in core.installed_names():
        raise Error(f'{name} is still installed. Other software needs it, as shown above.')
    if request.get('clean') is True:
        say('\nLooking for packages that nothing needs any more…')
        say(clean({'packages': unused()}))
    return 'Finished. Settings in your home folder were kept.'


def clean(request):
    names = request.get('packages')
    if names == []:
        return 'Nothing is unused.'
    names = atoms(names, exact=True)
    core.preflight(building=False)
    still = set(unused())
    changed = [name for name in names if name not in still]
    if changed:
        raise Error('These are needed again, so nothing was removed: ' + ', '.join(changed))
    emerge('--depclean', *names)
    return 'Finished.'


def set_flags(request):
    name = atom(request.get('package')).split('::')[0]
    choices = request.get('flags')
    if not isinstance(choices, dict) or not choices or not all(FLAG.fullmatch(k) and v in ('on', 'off', 'default') for k, v in choices.items()):
        raise Error('Choose at least one feature to change')
    line = ' '.join([name, *({'on': '', 'off': '-', 'default': 'default:'}[value] + flag for flag, value in sorted(choices.items()))])
    say(f'Features for {name}:\n')
    for flag, value in sorted(choices.items()):
        say(f"  {flag}: {'back to the system default' if value == 'default' else value}")
    if not agree('\nBack up /etc/portage and save these choices?'):
        raise Error('Stopped. No settings were changed.')
    core.run(write_command({'package.use': [line]}), interactive=True)
    _, _, installed = databases()
    if not installed.match(name):
        return 'Saved. The choices apply when you install the package.'
    if not agree('\nRebuild the package now so the choices take effect?'):
        return 'Saved. The choices apply the next time the package is rebuilt or updated.'
    check_space()
    prepare(['--oneshot', '--changed-use', name])
    emerge('--oneshot', '--changed-use', name)
    return 'Finished.'


def sync():
    core.run(['sudo', 'emaint', 'sync', '--auto'], interactive=True)


def update(request):
    check_space()
    provider = request.get('snapshot', 'none')
    if provider not in {'none', 'snapper', 'timeshift'}:
        raise Error('Invalid snapshot provider')
    if provider != 'none':
        if core.snapshot_context()[1] != provider:
            raise Error('The selected snapshot tool is not set up for this system')
        core.dispatch({'action': 'snapshot'}, interactive=True)
    say('Refreshing the package lists…')
    sync()
    unread = core.optional(['eselect', '--colour=no', 'news', 'count', 'new']).strip()
    if unread.isdigit() and int(unread):
        say(f'\nThere are {unread} unread Gentoo news items. They can describe steps you need to take.')
        if agree('Read them now?'):
            core.run(['sudo', 'eselect', 'news', 'read', 'new'], interactive=True)
    plan = prepare(WORLD)
    if plan['packages']:
        emerge(*WORLD)
        try:
            emerge('@preserved-rebuild')
        except Declined:
            say('Skipped. Run the update again later to rebuild programs that still use old libraries.')
    else:
        say('Everything is up to date.')
    waiting = config_updates()
    if waiting:
        say('\nNew versions of these configuration files are waiting:\n  ' + '\n  '.join(waiting))
        if agree('Review them now?'):
            review_configs()
    return 'Update finished. Restart the computer after a kernel, graphics driver or core library update.'


def review_configs():
    unreadable = []
    if not config_updates(unreadable=unreadable) and not unreadable:
        return 'No configuration files are waiting for review.'
    say('For each file you see the differences. Press u to use the new version, z to keep yours, or q to stop.\n')
    core.run(['sudo', 'dispatch-conf'], interactive=True)
    return 'Finished.'


def clean_downloads(_request=None):
    core.preflight(building=False)
    core.run(['eclean', '--pretend', 'distfiles'], interactive=True)
    if not agree('\nDelete the old source downloads listed above?'):
        raise Error('Stopped. Nothing was deleted.')
    core.run(['sudo', 'eclean', 'distfiles'], interactive=True)
    return 'Finished.'


GIT_URL = re.compile(r'https://github\.com/([A-Za-z0-9._][A-Za-z0-9._-]*)/([A-Za-z0-9._][A-Za-z0-9._-]*)')


def add_overlay(request):
    """Enable GURU, or add a GitHub overlay after showing what is inside it."""
    if not shutil.which('git'):
        raise Error('Overlays need Git. Run Setup Gentoo Easy first.')
    if not Path('/usr/share/eselect/modules/repository.eselect').exists():
        raise Error('Overlays need eselect-repository. Run Setup Gentoo Easy first.')
    known = {repo.name for repo in databases()[1].settings.repositories}
    if request.get('name') == 'guru':
        if 'guru' in known:
            return 'GURU is already added.'
        say('GURU is Gentoo’s community overlay. Its packages are written by users and get less review than Gentoo’s own.')
        if not agree('Add GURU?'):
            raise Error('Stopped. No overlay was added.')
        core.run(['sudo', 'eselect', 'repository', 'enable', 'guru'], interactive=True)
        core.run(['sudo', 'emaint', 'sync', '-r', 'guru'], interactive=True)
        return 'GURU added. Search again to see its packages.'
    url = request.get('url', '')
    if not isinstance(url, str) or not GIT_URL.fullmatch(url) or any(part in ('.', '..') for part in url.split('/')[-2:]):
        raise Error('Only overlays on GitHub can be added here')
    with tempfile.TemporaryDirectory(prefix='gentooeasy-overlay-') as folder:
        core.run(['git', '-c', 'core.hooksPath=/dev/null', 'clone', '--depth', '1', '--', url + '.git', folder + '/overlay'], interactive=True)
        root = Path(folder) / 'overlay'
        try:
            name = (root / 'profiles/repo_name').read_text().strip()
        except (OSError, UnicodeDecodeError) as error:
            raise Error('This repository is not a Gentoo overlay') from error
        # Folder names come from strangers: show only real package names, never control characters.
        found = {f'{path.parent.parent.name}/{path.parent.name}' for path in root.glob('*/*/*.ebuild')}
        packages = sorted(package for package in found if ATOM.fullmatch(package))
    if not re.fullmatch(REPO, name) or name == 'gentoo':
        raise Error('This overlay has an unusable name')
    if name in known:
        return f'{name} is already added.'
    say(f'\n{name} contains {len(packages)} packages:\n  ' + '\n  '.join(packages[:60]) + ('\n  …' if len(packages) > 60 else ''))
    say('\nOverlay packages run their own build scripts as part of installing. Gentoo has not reviewed them. Only add overlays from people you trust.')
    if input(f'Type the overlay name ({name}) to add it: ') != name:
        raise Error('Stopped. No overlay was added.')
    core.run(['sudo', 'eselect', 'repository', 'add', name, 'git', url + '.git'], interactive=True)
    core.run(['sudo', 'emaint', 'sync', '-r', name], interactive=True)
    return f'{name} added. Search again to see its packages.'


# What the app itself uses, and why it is worth having.
TOOLS = [
    ('dev-vcs/git', 'git', 'downloads overlays'),
    ('app-eselect/eselect-repository', '/usr/share/eselect/modules/repository.eselect', 'adds overlays'),
    ('app-portage/gentoolkit', 'eclean', 'cleans old downloads'),
    ('sys-apps/flatpak', 'flatpak', 'installs Flatpak apps'),
]


def present(tool):
    return Path(tool).exists() if tool.startswith('/') else bool(shutil.which(tool))


def setup(_request=None):
    say('Gentoo Easy setup. Every step asks before it changes anything.\n')
    missing = [(package, why) for package, tool, why in TOOLS if not present(tool)]
    if missing:
        say('Tools to install:\n' + '\n'.join(f'  {package}: {why}' for package, why in missing) + '\n')
        install({'packages': [package for package, _ in missing]})
    else:
        say('All tools are installed.')
    say('\nReady-made packages: ' + ('on. Portage downloads finished packages when they match your settings.'
        if 'getbinpkg' in databases()[1].settings.features else
        'off. Everything is built on this computer. See https://wiki.gentoo.org/wiki/Gentoo_Binary_Host_Quickstart to turn them on.'))
    if 'guru' not in {repo.name for repo in databases()[1].settings.repositories}:
        try:
            say(add_overlay({'name': 'guru'}))
        except Error as error:
            say(str(error))
    if shutil.which('flatpak') and 'flathub' not in core.optional(['flatpak', 'remotes', '--columns=name']).split():
        if agree('\nAdd Flathub for your account?'):
            core.run(['flatpak', 'remote-add', '--user', '--if-not-exists', 'flathub', 'https://dl.flathub.org/repo/flathub.flatpakrepo'], interactive=True)
    return 'Setup finished. Search again to refresh the results.'


def read_news(_request=None):
    core.run(['sudo', 'eselect', 'news', 'read', 'new'], interactive=True)
    return 'Finished.'


READS = {
    'portage-search': search,
    'portage-installed': lambda request: installed_packages(request.get('all') is True),
    'portage-flags': flags,
    'portage-preview': preview,
    'portage-unused': lambda _: unused(),
}
REPORTS = {'portage-news': lambda _: news(), 'portage-configs': lambda _: config_report()}
CHANGES = {
    'portage-install': install, 'portage-remove': remove, 'portage-clean': clean, 'portage-set-flags': set_flags,
    'portage-update': update, 'portage-review-configs': lambda _: review_configs(), 'portage-clean-downloads': clean_downloads,
    'portage-setup': setup, 'portage-overlay': add_overlay, 'portage-read-news': read_news,
}


def query(request):
    """Read-only answers for the interface; None when the action is not ours."""
    action = request.get('action')
    if action in READS:
        return json.dumps(READS[action](request))
    return REPORTS[action](request) if action in REPORTS else None
