# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""ID-mapped mounts for an agent adopted in place (docs/design/agent-identity.md, "An agent
adopted in place: ID-mapped mount").

An agent adopted in place runs as a Unix user of its own, and its code and state stay where
they are, owned by another user. For each such directory or file the harness writes one
systemd mount unit: a bind mount under /run/nobby-agents-harness/idmap that maps the owner and
the group of the path to the agent's user and group. The agent's unit binds the mount over the
path (BindPaths=), so that inside the unit the agent owns the path, and on disk no owner, no
group and no ACL changes.

    plan(grants, uid, gid)   which paths need a mount, and what the agent's unit needs for them
    write(agent, mounts)     the mount units of an agent -> their names
    start(names)             start them -> None, or what failed
    remove(agent)            stop and delete the mount units of an agent -> the files removed
    of(agent)                the mount units an agent has

A mount maps one UID and one GID. The kernel refuses a write, through the mount, to an entry
whose owner or group is not the mapped one: foreign() counts those, for the command to print.
A path owned by root is never mapped.

Nothing here decides what an agent is granted; the caller gives the grants of the unit.
"""
import os, pwd, re, stat, subprocess
from . import unit_file

_stat, _lstat = os.stat, os.lstat          # tests replace both: the files they make are owned by whoever runs them

ROOT = '/run/nobby-agents-harness/idmap'        # mode 0700, root's: packaging/debian/nobby-agents-harness.tmpfiles
UNITS = '/etc/systemd/system'
MOUNTINFO = '/proc/self/mountinfo'


class Refused(Exception):
    """The paths cannot be mapped as asked. Nothing was written."""


def escape(path):
    """The name systemd gives the unit of a path, without its suffix (systemd.unit(5), "String
    Escaping for Inclusion in Unit Names"), as systemd-escape --path prints it."""
    parts = [p for p in path.split('/') if p]
    if not parts: return '-'
    out = []
    for i, part in enumerate(parts):
        text = ''
        for j, byte in enumerate(part.encode()):
            ch = chr(byte)
            keep = (ch.isascii() and ch.isalnum()) or ch in ':_' or (ch == '.' and not (i == 0 and j == 0))
            text += ch if keep else f'\\x{byte:02x}'
        out.append(text)
    return '-'.join(out)


def _euid(): return os.geteuid()


def owner(path):
    """(uid, gid) of a path, or None when it is not there."""
    try: st = _stat(path)
    except OSError: return None
    return st.st_uid, st.st_gid


def where(agent, n): return os.path.join(ROOT, agent, str(n))
def unit(agent, n): return escape(where(agent, n)) + '.mount'


def _other(path, bits):
    """Whether a user that is neither the owner nor in the group has these permission bits on
    the path, and search permission on every directory above it."""
    try:
        if stat.S_IMODE(_stat(path).st_mode) & bits != bits: return False
        at = os.path.dirname(path)
        while True:
            if not stat.S_IMODE(_stat(at).st_mode) & 0o001: return False
            if at == '/': return True
            at = os.path.dirname(at)
    except OSError: return False


def _closed(path):
    """The first directory above the path, from the root down, that a user who is neither its
    owner nor in its group cannot enter, or None."""
    parts = [p for p in os.path.dirname(path).split('/') if p]
    at = '/'
    for part in [''] + parts:
        at = os.path.join(at, part) if part else '/'
        try:
            if not stat.S_IMODE(_stat(at).st_mode) & 0o001: return at
        except OSError: return None
    return None


def link(path):
    """The first component of a path, from the root down, that is a symbolic link root does not
    own, or that cannot be examined -> that component, or None. The path itself is the last
    component. A link that root owns is the administrator's: /home that is a link to another
    filesystem is one."""
    at = '/'
    for part in [p for p in path.split('/') if p]:
        at = os.path.join(at, part)
        try: st = _lstat(at)
        except OSError: return at
        if stat.S_ISLNK(st.st_mode) and st.st_uid != 0: return at
    return None


def _no_link(path):
    """Refused for a path that gets a mount and is, or lies below, a symbolic link root does not own.
    The mount is of what the link leads to, and the owner that is mapped to the agent is that
    directory's: whoever owns the link would choose whose files the agent gets."""
    at = link(path)
    if at is None: return
    try: leads = os.path.realpath(path)
    except OSError: leads = None
    raise Refused(f'{at} is a symbolic link that root does not own, or could not be examined' + (f', and through it {path} is {leads}' if leads and leads != path else '') +
                  '. A mount there would map the owner of what the link leads to, whoever that is, to the agent, so it is not made. '
                  'Grant the directory itself, by the path that has no such link')


def plan(grants, uid, gid):
    """What an agent that runs as (uid, gid) needs in order to use the paths it is granted.

    grants: (option, path) pairs, option '--ro' or '--rw'; the code directory is among them.
    -> (mounts, closed): mounts is [(path, owner uid, owner gid)] for each path that gets a
    mount, outermost paths only and in order; closed is the directories to put an empty
    TemporaryFileSystem= over, because the agent's user cannot enter them and a mapped path is
    below.

    A path is mapped when its owner is neither root nor the agent's user, and the agent's
    user cannot already use it: read it, for --ro, or write it, for --rw. Raises Refused for a
    path granted --rw that root owns, for a path to map that is or lies below a symbolic link
    root does not own, for a path to map that write() refuses (unit_file.refuses), and, without
    root, for a path whose owner cannot be read."""
    wanted = []
    for option, path in grants:
        if option not in ('--ro', '--rw') or not path: continue
        try: st = _stat(path)
        except PermissionError:
            # Without root, a path below a directory closed to the user who runs the command has an owner
            # that cannot be read. Leaving it out gave the preview a plan without its mount, which root's
            # plan has. Root gets this error from some file systems only, and for root it stays as it was.
            if _euid() != 0:
                raise Refused(f'{path} cannot be read by the user who runs this command, so the mounts the agent needs cannot be '
                              f'computed. Run the command with sudo') from None
            continue
        except OSError: continue
        folder = stat.S_ISDIR(st.st_mode)
        if st.st_uid == uid: continue
        need = (0o007 if folder else 0o006) if option == '--rw' else (0o005 if folder else 0o004)
        if _other(path, need): continue
        if st.st_uid == 0:
            if option == '--rw':
                raise Refused(f'{path} is owned by root, and the agent may write it (--rw). A mount that maps root to the agent would give the agent '
                              f'root\'s files, so it is not made. Give the directory to the user whose agent this is, or grant another path')
            continue
        # The group that is mapped is the path's own. The group root is not mapped, as the user
        # root is not: the owner's primary group is, and entries in the group root stay unmapped.
        group = st.st_gid
        if group == 0:
            try: group = pwd.getpwuid(st.st_uid).pw_gid
            except KeyError: group = 0
            if group == 0: raise Refused(f'{path} is in the group root, and its owner, UID {st.st_uid}, has no other group that could be mapped to the agent\'s')
        _no_link(path)
        if unit_file.refuses(path, mapped=True): raise Refused(unit_file.refuses(path, mapped=True))
        wanted.append((path, st.st_uid, group))
    mounts = []
    for path, owner, group in sorted(set(wanted)):
        if any(path == m or path.startswith(m.rstrip('/') + '/') for m, _, _ in mounts): continue
        mounts.append((path, owner, group))
    closed = []
    for path, _, _ in mounts:
        top = _closed(path)
        if top and not any(top == c or top.startswith(c.rstrip('/') + '/') for c in closed): closed.append(top)
    closed = [c for c in closed if not any(c != d and c.startswith(d.rstrip('/') + '/') for d in closed)]
    return mounts, closed


def foreign(path, owner, group, most=3):
    """The entries under and including a path whose owner or group is not the mapped one
    -> (how many, the first few). Through the mount the agent can read such an entry where
    its mode allows, and cannot change it."""
    count, first = 0, []
    def look(p):
        nonlocal count
        try: st = _lstat(p)
        except OSError: return
        if st.st_uid != owner or st.st_gid != group:
            count += 1
            if len(first) < most: first.append(p)
    look(path)
    if os.path.isdir(path) and not os.path.islink(path):
        for folder, dirs, files in os.walk(path):
            for name in dirs + files: look(os.path.join(folder, name))
    return count, first


def text(agent, n, path, owner, group, uid, gid):
    """The mount unit of one path. systemd creates a source that is missing unless the unit
    asserts it, and an agent would then start with an empty directory. The unit has systemd's
    default dependencies: ordered after systemd-tmpfiles-setup.service it is in an ordering
    cycle with local-fs.target, and systemd then drops the mount at boot."""
    folder = os.path.isdir(path)
    return (f'# Written by nobby for the agent {agent}. The ID-mapped mount of {path}:\n'
            f'# inside the agent\'s unit, what UID {owner} and GID {group} own there is the agent\'s (UID {uid}, GID {gid}).\n'
            f'# On disk nothing changes owner. agent-{agent}.service binds this mount over the path.\n'
            '[Unit]\n'
            f'Description=ID-mapped mount of {path} for the agent {agent}\n'
            f'{"AssertPathIsDirectory" if folder else "AssertPathExists"}={path}\n'
            # The owner of the path can replace it with a symbolic link after the agent is adopted; the mount
            # would then be of what the link leads to. This covers the path itself, not a directory above it.
            f'AssertPathIsSymbolicLink=!{path}\n\n'
            '[Mount]\n'
            f'What={path}\n'
            f'Where={where(agent, n)}\n'
            'Type=none\n'
            f'Options=bind,nosuid,nodev,X-mount.idmap=u:{owner}:{uid}:1 g:{group}:{gid}:1\n')


def lines(agent, mounts, closed):
    """What the agent's unit needs: (the [Unit] lines, the [Service] lines)."""
    if not mounts: return [], []
    points = [where(agent, n) for n in range(1, len(mounts) + 1)]
    return ([f'RequiresMountsFor={" ".join(points)}'],
            [f'TemporaryFileSystem={c}:mode=0755' for c in closed] + [f'BindPaths={" ".join(f"{p}:{path}" for p, (path, _, _) in zip(points, mounts))}'])


def of(agent):
    """The files of the mount units an agent has, sorted."""
    prefix = escape(os.path.join(ROOT, agent)) + '-'
    try: names = os.listdir(UNITS)
    except OSError: return []
    return sorted(os.path.join(UNITS, n) for n in names if n.startswith(prefix) and n.endswith('.mount') and n[len(prefix):-len('.mount')].isdigit())


def write(agent, mounts, uid, gid):
    """Write the mount units -> their names, in the order of mounts. Units of the agent that
    are there already are refused: remove(agent) first."""
    if of(agent): raise Refused(f'the agent "{agent}" has mount units already: {", ".join(os.path.basename(p) for p in of(agent))}')
    for path, _, _ in mounts:
        if unit_file.refuses(path, mapped=True): raise Refused(unit_file.refuses(path, mapped=True))
    names = []
    for n, (path, owner, group) in enumerate(mounts, 1):
        file = os.path.join(UNITS, unit(agent, n))
        with open(file + '.new', 'w') as f: f.write(text(agent, n, path, owner, group, uid, gid))
        os.chmod(file + '.new', 0o644); os.replace(file + '.new', file)
        names.append(unit(agent, n))
    return names


def _systemctl(*argv, wait=120):
    try: r = subprocess.run(['systemctl', *argv], capture_output=True, text=True, timeout=wait)
    except (OSError, subprocess.SubprocessError) as e: return False, getattr(e, 'strerror', None) or type(e).__name__
    said = (r.stderr or r.stdout).strip().splitlines()
    return r.returncode == 0, said[-1] if said else ''


def reason(name):
    """The last line the journal has of a mount unit that failed, for the command to print."""
    try: r = subprocess.run(['journalctl', '-u', name, '-o', 'cat', '--no-pager', '-n', '6'], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError): return ''
    said = [l.strip() for l in r.stdout.splitlines() if l.strip() and not l.startswith(('Mounting ', 'Failed to mount ', name))]
    return said[-1] if said else ''


def mapped(point):
    """Whether the mount at a mount point is ID-mapped: its line in /proc/self/mountinfo has the
    option idmapped."""
    found = False
    try:
        with open(MOUNTINFO) as f:
            for line in f:
                words = line.split()
                if len(words) > 5 and words[4] == point: found = 'idmapped' in words[5].split(',')      # the last mount at the point decides
    except OSError: return False
    return found


def mounted(point):
    """Whether a mount is at a mount point, by /proc/self/mountinfo. None when that cannot be read."""
    try:
        with open(MOUNTINFO) as f: return any(len(words) > 4 and words[4] == point for words in (line.split() for line in f))
    except OSError: return None


def parse(text):
    """What a mount unit written by text() states -> (source, mount point, owner, group, uid, gid), or
    None for a text that does not have each of them in that form."""
    found = {}
    for line in text.splitlines():
        key, _, value = line.partition('=')
        if key in ('What', 'Where', 'Options') and not line.startswith('#'): found[key] = value.strip()
    m = re.search(r'X-mount\.idmap=u:(\d+):(\d+):1 g:(\d+):(\d+):1(?:,|$)', found.get('Options', ''))
    if not m or not found.get('What') or not found.get('Where'): return None
    owner, uid, group, gid = (int(n) for n in m.groups())
    return found['What'], found['Where'], owner, group, uid, gid


def check(point, source, owner, group, uid, gid):
    """Compare a mount that systemd reports as started with what its unit states -> None, or what differs.
    systemd reports a start as done for a mount point that already had another mount, and mount(8) can
    make a bind mount without the mapping, so the mount is read back: it is ID-mapped, it is of the
    source (the same device and inode), the source is owned by the user the unit maps and is reached
    through no symbolic link root does not own, and what the mapped owner and group own in the source
    is the agent's through it."""
    if not mapped(point): return 'the mount was made without the ID mapping: the filesystem of its source does not support one'
    try: at, of_ = _stat(point), _stat(source)
    except OSError as e: return f'{e.filename or point} could not be read after the mount was started: {e.strerror or type(e).__name__}'
    if (at.st_dev, at.st_ino) != (of_.st_dev, of_.st_ino): return f'what is mounted at {point} is not {source}'
    through = link(source)
    if through: return f'{through} is a symbolic link that root does not own, or could not be examined, so what is mounted at {point} is not established to be the path that was granted'
    if of_.st_uid != owner: return f'{source} is owned by UID {of_.st_uid}, and its mount unit maps UID {owner} to the agent: the path changed after the mounts were planned'
    if (of_.st_uid == owner and at.st_uid != uid) or (of_.st_gid == group and at.st_gid != gid):
        return (f'{source} is mounted at {point} with another mapping than its unit states: its owner there is UID {at.st_uid}, GID {at.st_gid}, '
                f'and the agent is UID {uid}, GID {gid}')
    return None


def start(names, points=(), mounts=(), uid=None, gid=None):
    """systemd reads the units and starts each -> None, or (the unit that failed, why). The
    mount itself is the test of whether the filesystem supports an ID-mapped mount. On one that
    does not, mount(8) can make the bind mount without the mapping and report success, so
    each mount point in `points`, in the order of `names`, is then read back. With `mounts`,
    the (path, owner, group) of each in that order, and the agent's uid and gid, each mount is
    compared with them (check())."""
    ok, why = _systemctl('daemon-reload')
    if not ok: return 'systemctl daemon-reload', why
    for i, name in enumerate(names):
        ok, why = _systemctl('start', name)
        if not ok: return name, reason(name) or why
        if i < len(points) and i < len(mounts) and uid is not None:
            differs = check(points[i], mounts[i][0], mounts[i][1], mounts[i][2], uid, gid)
            if differs: return name, differs
        elif i < len(points) and not mapped(points[i]):
            return name, 'the mount was made without the ID mapping: the filesystem of its source does not support one'
    return None


def point_of(file):
    """The mount point a mount unit file states (Where=), or None when the file cannot be read or states none."""
    try:
        with open(file) as f: lines = f.read().splitlines()
    except OSError: return None
    found = [l.partition('=')[2].strip() for l in lines if l.startswith('Where=')]
    return found[-1] if found and found[-1] else None


def stopped(file):
    """Whether the mount of a mount unit file is gone -> True when its mount point is known and no mount is
    there; False when one is there; None when that cannot be established: the unit states no mount point,
    or /proc/self/mountinfo cannot be read. None is not True: nothing is concluded from what was not read."""
    point = point_of(file)
    if point is None: return None
    there = mounted(point)
    return None if there is None else not there


def why_left(file):
    """What to say of a mount unit that remove() kept."""
    state = stopped(file)
    name = os.path.basename(file)
    if state is False: return f'{name} could not be stopped: its mount is still there'
    if point_of(file) is None: return f'{name} states no mount point, so whether its mount stopped could not be verified'
    return f'whether the mount of {name} stopped could not be verified: {MOUNTINFO} could not be read'


def said_left(files):
    """One sentence for mount units remove() kept, with the command that shows the first."""
    names = [os.path.basename(f) for f in files]
    if all(stopped(f) is False for f in files):
        return (f'{", ".join(names)} could not be stopped, and {"its mount is" if len(files) == 1 else "their mounts are"} still there. '
                f'A process that has a file open there keeps it: systemctl status {names[0]}')
    return f'{"; ".join(why_left(f) for f in files)}. No mount unit is removed or replaced on that basis: systemctl status {names[0]}'


def restore(agent, earlier):
    """Put back the mount units an agent had: earlier is {file: text}, read before they were removed
    -> what was not restored, a sentence each; [] when each unit is written, systemd has read them, and
    each mount is started and is what its unit states. Every step is tried, whatever failed before it."""
    missing = []
    remove(agent)
    for file in of(agent):
        if file not in earlier: missing.append(f'{why_left(file)}, so {file} is left')
    for file, text_ in earlier.items():
        try:
            with open(file + '.new', 'w') as f: f.write(text_)
            os.chmod(file + '.new', 0o644); os.replace(file + '.new', file)
        except OSError as e: missing.append(f'{file} could not be written: {e.strerror or type(e).__name__}')
    ok, why = _systemctl('daemon-reload')
    if not ok: missing.append(f'systemctl daemon-reload failed{": " + why if why else ""}, so systemd may not have read the units')
    for file, text_ in sorted(earlier.items()):
        name = os.path.basename(file)
        ok, why = _systemctl('start', name)
        if not ok: missing.append(f'{name} could not be started{": " + (reason(name) or why) if (reason(name) or why) else ""}'); continue
        stated = parse(text_)
        # A unit that cannot be read as one nobby wrote was started and cannot be compared: that is not a verification.
        differs = check(stated[1], stated[0], *stated[2:]) if stated else 'it does not have the form nobby writes, so its mount could not be compared with it'
        if differs: missing.append(f'{name}: {differs}')
    return missing


def remove(agent):
    """Stop and delete the mount units of an agent -> the files removed. The agent's unit is
    stopped first by the caller: stopping a mount stops a unit that requires it. systemd is
    not asked to reload here. A unit is deleted only when its mount is confirmed absent: its mount
    point is read from the unit and /proc/self/mountinfo has no mount there. A mount that is still
    there, a unit whose mount point cannot be read, and mount information that cannot be read all
    keep the unit: systemd would otherwise have a mount and no unit of it. of(agent) then still
    has it."""
    gone = []
    for file in of(agent):
        _systemctl('stop', os.path.basename(file))
        if stopped(file) is not True: continue
        try: os.unlink(file); gone.append(file)
        except OSError: continue
        # A mount unit whose start failed stays loaded in the failed state after its file is removed, and
        # systemctl --failed lists it until a reboot. For a unit that is not failed this changes nothing.
        _systemctl('reset-failed', os.path.basename(file))
    # The mount points systemd created: a directory each, or a file for the mount of a file.
    folder = os.path.join(ROOT, agent)
    if gone and os.path.isdir(folder) and not os.path.islink(folder):
        for n in os.listdir(folder):
            point = os.path.join(folder, n)
            if not n.isdigit() or os.path.ismount(point): continue
            try: os.rmdir(point) if os.path.isdir(point) and not os.path.islink(point) else os.unlink(point)
            except OSError: pass
        try: os.rmdir(folder)
        except OSError: pass
    return gone
