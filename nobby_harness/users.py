# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The Unix user of an agent (docs/design/agent-identity.md, "The Unix user of an agent").

An agent has a user of its own, _nobby-agent-NAME, unless its owner names another with --user.
The kernel then separates it from every other agent: its files, its processes and its
signals. A user identifies no agent to a harness service; the systemd unit does (peer.py).

    default(name)            the name of the user the harness creates for an agent
    create(name, home)       create that user: a file in /etc/sysusers.d and systemd-sysusers
    resolve(user)            (uid, gid, the name of its primary group), through NSS
    created(user)            whether the harness created the user
    of(agent)                the User= of an agent's unit, drop-ins included
    agents_of(user)          the agents whose units run as a user
    every()                  {user: [agents]} for every agent unit
    check(name)              refuse, before anything is asked or written, a user that create() would refuse
    unused()                 the users the harness created that no agent's unit names
    open_state_root()        make the state root passable for a user other than nobby-agents

The file in /etc/sysusers.d is the record that the harness created a user. A user without one
is the owner's, and nothing here alters or removes it. A user is looked up with getpwnam(), so
one that a directory service supplies (authd, SSSD) is found; /etc/passwd is never read.

systemd-sysusers accepts a user name of 31 characters and rejects 32 (systemd 259), so the
harness creates a user only for an agent name of at most 18. The name starts with an underscore,
as Debian Policy 9.2.1 recommends for a system user, so that it cannot be a local account's name.
"""
import glob, grp, os, pwd, re, stat, subprocess

from . import paths, unit_file

PREFIX = '_nobby-agent-'
SHARED = 'nobby-agents'            # the user of every agent of release 0.8.3 or earlier; the package creates it
SYSUSERS = '/etc/sysusers.d'       # absent on an Ubuntu cloud image until something creates it
UNITS = '/etc/systemd/system'
MOST = 31                          # the longest user name systemd-sysusers accepts
NOLOGIN = '/usr/sbin/nologin'
AGENT = re.compile(r'agent-([a-z0-9][a-z0-9-]*)\.service\Z')


class Refused(Exception):
    """One line for the person at the terminal."""


def default(name):
    return PREFIX + name


def fits(name):
    """Whether systemd-sysusers accepts the user the harness would create for this agent."""
    return len(default(name)) <= MOST


def record(user):
    """The file that records that the harness created `user`."""
    return os.path.join(SYSUSERS, f'{user}.conf')


def text(user, name, home):
    """The sysusers.d file of an agent's user. The comment field has no colon: systemd-sysusers
    rejects one."""
    return (f'# Written by nobby for the agent {name}: its Unix user, which no other agent runs as.\n'
            f'# This file is the record that the harness created the user (nobby user list).\n'
            f'u {user} - "Agent {name}" {home} {NOLOGIN}\n')


def created(user):
    """Whether the harness created `user`: its file in /etc/sysusers.d names it."""
    try:
        with open(record(user)) as f: lines = [l.split() for l in f if l.strip() and not l.startswith('#')]
    except OSError: return False
    return any(len(w) >= 2 and w[0] == 'u' and w[1] == user for w in lines)


def resolve(user):
    """(uid, gid, the name of the primary group) of a user, through NSS. Refused when there is
    no such user or its group has no name."""
    try: p = pwd.getpwnam(user)
    except KeyError: raise Refused(f'there is no user "{user}" on this machine') from None
    try: return p.pw_uid, p.pw_gid, grp.getgrgid(p.pw_gid).gr_name
    except KeyError: raise Refused(f'the primary group of the user "{user}" (GID {p.pw_gid}) has no name on this machine') from None


def exists(user):
    try: pwd.getpwnam(user); return True
    except KeyError: return False


def create(name, home):
    """Create the user of the agent `name` -> its name. A user the harness created for that name
    earlier is used again. Refused when the name is too long, when a user of that name exists
    that the harness did not create, or when systemd-sysusers fails; then nothing is left."""
    user = default(name)
    if not fits(name):
        raise Refused(f'the user of the agent would be "{user}", {len(user)} characters, and systemd-sysusers accepts {MOST}. '
                      f'Choose a name of at most {MOST - len(PREFIX)} characters, or give a user that exists with --user USER.')
    if exists(user):
        if created(user): return user
        raise Refused(f'there is a user "{user}" that the harness did not create. To run the agent as it: --user {user}')
    path, wrote = record(user), False
    try:
        os.makedirs(SYSUSERS, 0o755, exist_ok=True)
        if not created(user):
            with open(path, 'w') as f: f.write(text(user, name, home))
            os.chmod(path, 0o644); wrote = True
        r = subprocess.run(['systemd-sysusers', path], capture_output=True, text=True, timeout=120)
        said = (r.stderr or r.stdout).strip().splitlines()
        failed = None if r.returncode == 0 else (said[-1] if said else f'exit status {r.returncode}')
    except PermissionError: raise Refused(f'creating the user "{user}" writes in {SYSUSERS}. Run it as root.') from None
    except (OSError, subprocess.SubprocessError) as e: failed = getattr(e, 'strerror', None) or type(e).__name__
    if failed is None and not exists(user): failed = 'it reported success and there is no such user'
    if failed is not None:
        if wrote:
            try: os.unlink(path)
            except OSError: pass
        raise Refused(f'the user "{user}" could not be created: systemd-sysusers: {failed}')
    return user


def check(name):
    """Refused when create(name) would be refused for a reason that is known before it runs: the
    name is too long, or a user of that name exists that the harness did not create."""
    user = default(name)
    if not fits(name):
        raise Refused(f'the user of the agent would be "{user}", {len(user)} characters, and systemd-sysusers accepts {MOST}. '
                      f'Choose a name of at most {MOST - len(PREFIX)} characters, or give a user that exists with --user USER.')
    if exists(user) and not created(user):
        raise Refused(f'there is a user "{user}" that the harness did not create. To run the agent as it: --user {user}')


def unused(units=None):
    """The users the harness created that no agent's unit names, sorted. The harness never
    deletes a user, so the user of a removed agent stays until the owner deletes it."""
    try: names = sorted(f[:-5] for f in os.listdir(SYSUSERS) if f.startswith(PREFIX) and f.endswith('.conf'))
    except OSError: return []
    named = every(units)
    return [u for u in names if created(u) and u not in named]


def _service_lines(path):
    """The assignments of [Service] in one unit file or drop-in, in order: (key, value)."""
    try:
        with open(path) as f: lines = f.read().split('\n')
    except OSError: return []
    found, inside = [], False
    for line in lines:
        line = line.strip()
        if line.startswith('['): inside = line == '[Service]'; continue
        if inside and line and line[0] not in '#;' and '=' in line:
            key, value = line.split('=', 1); found.append((key.strip(), value.strip()))
    return found


def of(agent, units=None):
    """The User= of an agent's unit, as systemd reads it: the unit file, then its drop-ins in the
    order of their names, the last assignment deciding. None when there is no such unit or it
    names no user (systemd then runs it as root)."""
    units = units or UNITS
    unit = unit_file.find(agent, units)
    if unit is None or not os.path.isfile(unit): return None
    user = None
    for path in [unit] + unit_file.dropins(agent, units):
        for key, value in _service_lines(path):
            if key == 'User': user = value or None
    return user


def every(units=None):
    """{user: [agents]} for every agent unit, the agents in order. An agent whose unit names no
    user is under None."""
    found = {}
    units = units or UNITS
    try: names = unit_file.names(units)
    except OSError: return found
    for n in names:
        if AGENT.match(f'agent-{n}.service'): found.setdefault(of(n, units), []).append(n)
    return found


def agents_of(user, units=None, but=None):
    """The agents whose units run as `user`, in order, without the agent `but`."""
    return [a for a in every(units).get(user, []) if a != but]


def open_state_root(root=None):
    """Make the state root passable for a user other than nobby-agents -> the entries whose mode
    changed, the root last. A release up to 0.8.3 created the root with mode 0750, which only
    nobby-agents passes, and state directories with 0755. First every entry directly under the
    root loses all access for other users; then the root is set to 0751: other users pass through
    it to a directory they are given and cannot list it. In that order, so that no entry is
    readable by a user that the root has just admitted. A root that is 0751 already is left as it
    is, and so is everything under it."""
    root = root or paths.STATE
    try: mode = stat.S_IMODE(os.stat(root).st_mode)
    except OSError: return []
    if mode & 0o001: return []
    changed = []
    for n in sorted(os.listdir(root)):
        path = os.path.join(root, n)
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_IMODE(st.st_mode) & 0o007: continue
        os.chmod(path, stat.S_IMODE(st.st_mode) & ~0o007); changed.append(path)
    os.chmod(root, (mode & ~0o007) | 0o001); changed.append(root)
    return changed
