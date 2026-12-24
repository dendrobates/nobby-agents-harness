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
    of(agent)                the user an agent runs as: systemd's answer, else stated()
    identity(agent)          that user, its group, which of the two sources gave them, and where they differ
    stated(agent)            the User= of an agent's unit file, with the drop-ins of agent-NAME.service.d
    agents_of(user)          the agents that run as a user
    every()                  {user: [agents]} for every agent unit
    check(name)              refuse, before anything is asked or written, a user that create() would refuse
    unused()                 the users the harness created that no agent's unit names
    open_state_root()        make the state root passable for a user other than nobby-agents

The file in /etc/sysusers.d is the record that the harness created a user. The package removes
those files when it is purged, and the users stay, so a user with no file is also the harness's
when its entry is the one the harness writes: the name _nobby-agent-NAME, the comment
"Agent NAME" and the shell /usr/sbin/nologin (docs/design/agent-identity.md, decision 17,
amended 2026-12-23). create() writes the file of such a user again. Any other user without a
file is the owner's, and nothing here alters or removes it. A user is looked up with getpwnam(), so
one that a directory service supplies (authd, SSSD) is found; /etc/passwd is never read.

systemd-sysusers accepts a user name of 31 characters and rejects 32 (systemd 259), so the
harness creates a user only for an agent name of at most 18. The name starts with an underscore,
as Debian Policy 9.2.1 recommends for a system user, so that it cannot be a local account's name.
"""
import collections, glob, grp, os, pwd, re, stat, subprocess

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


def recorded(user):
    """Whether the file in /etc/sysusers.d of `user` names it."""
    try:
        with open(record(user)) as f: lines = [l.split() for l in f if l.strip() and not l.startswith('#')]
    except OSError: return False
    return any(len(w) >= 2 and w[0] == 'u' and w[1] == user for w in lines)


def entry(user):
    """The user's (comment, home, shell) through NSS; None when there is no such user."""
    try: p = pwd.getpwnam(user)
    except KeyError: return None
    return p.pw_gecos, p.pw_dir, p.pw_shell


def created(user):
    """Whether the harness created `user`: its file in /etc/sysusers.d names it, or, with no file, its entry is
    the one the harness writes for an agent: the name _nobby-agent-NAME, the comment "Agent NAME" and the shell
    nologin. The package removes the files at a purge and leaves the users
    (https://github.com/dendrobates/nobby-agents-harness/issues/106). The home is not compared: it is the agent's
    state directory, the home of the owner of an agent adopted in place, or /nonexistent."""
    if recorded(user): return True
    if not user.startswith(PREFIX) or os.path.lexists(record(user)): return False     # a file that names another user is no record, and decides
    found = entry(user)
    return found is not None and found[0] == f'Agent {user[len(PREFIX):]}' and found[2] == NOLOGIN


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
        if not created(user): raise Refused(f'there is a user "{user}" that the harness did not create. To run the agent as it: --user {user}')
        if not recorded(user):
            # Its file was removed, as a purge of the package does: written again with the home the user has, so that
            # the file states the user as it is and systemd-sysusers, which is not run here, finds nothing to change.
            try:
                os.makedirs(SYSUSERS, 0o755, exist_ok=True)
                with open(record(user), 'w') as f: f.write(text(user, name, (entry(user) or (None, home))[1]))
                os.chmod(record(user), 0o644)
            except PermissionError: raise Refused(f'the user "{user}" has no file in {SYSUSERS}, and writing it again needs root. Run it as root.') from None
            except OSError as e: raise Refused(f'the file of the user "{user}" could not be written again: {record(user)}: {e.strerror}') from None
        return user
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
    try: names = {f[:-5] for f in os.listdir(SYSUSERS) if f.startswith(PREFIX) and f.endswith('.conf')}
    except OSError: names = set()
    names |= set(local())              # a user whose file a purge removed
    named = every(units)
    return [u for u in sorted(names) if created(u) and u not in named]


def local():
    """The users of /etc/passwd whose name the harness would give an agent. getpwall() lists local users only,
    which is where systemd-sysusers creates one."""
    return [p.pw_name for p in pwd.getpwall() if p.pw_name.startswith(PREFIX)]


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


def stated(agent, units=None, key='User'):
    """The User= (or Group=) that the files of an agent's unit state: the unit file, then the drop-ins of
    agent-NAME.service.d in the order of their names, the last assignment deciding. None when there is
    no such unit or it names none. This is nobby's own reading of the files. systemd also applies
    drop-ins of agent-.service.d and service.d, and runs the unit as it last loaded it: of() asks it."""
    units = units or UNITS
    unit = unit_file.find(agent, units)
    if unit is None or not os.path.isfile(unit): return None
    value = None
    for path in [unit] + unit_file.dropins(agent, units):
        for k, v in _service_lines(path):
            if k == key: value = v or None
    return value


# Who an agent runs as. source: 'systemd', its answer for the loaded unit, or 'unit_files', nobby's reading of
# the files when systemd was not asked or gave no answer. file_user: the User= of the unit file alone. set_in:
# the drop-ins that assign User= or Group=. reload: systemd reports that the files changed since it loaded them.
Identity = collections.namedtuple('Identity', 'user group source file_user set_in reload')


def _shown(names):
    """systemctl show for agent units -> {agent: {property: value}}, or None when systemd gave no answer.
    One process for every agent. A unit that is not loaded has LoadState not-found or masked."""
    if not names: return {}
    try:
        r = subprocess.run(['systemctl', 'show', *(f'agent-{n}.service' for n in names), '-p', 'Id', '-p', 'LoadState', '-p', 'User', '-p', 'Group',
                            '-p', 'DropInPaths', '-p', 'NeedDaemonReload'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError): return None
    if r.returncode != 0: return None
    found = {}
    for block in r.stdout.split('\n\n'):
        got = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
        m = AGENT.match(got.get('Id', ''))
        if m: found[m.group(1)] = got
    return found


def _asks_systemd(units):
    """Whether systemd is asked: on an installed machine. With the directories of a test, the files are read."""
    return unit_file.dirs(units or UNITS) == unit_file.UNIT_DIRS


def identities(names, units=None):
    """{agent: Identity} for agents, with one question to systemd for all of them."""
    units = units or UNITS
    shown = (_shown(list(names)) if _asks_systemd(units) else None) or {}
    found = {}
    for n in names:
        unit = unit_file.find(n, units)
        file_user = None
        if unit and os.path.isfile(unit):
            for k, v in _service_lines(unit):
                if k == 'User': file_user = v or None
        got = shown.get(n)
        if got is not None and got.get('LoadState') == 'loaded':
            paths_ = got.get('DropInPaths', '').split()
            found[n] = Identity(got.get('User') or None, got.get('Group') or None, 'systemd', file_user,
                                [p for p in paths_ if any(k in ('User', 'Group') for k, _ in _service_lines(p))], got.get('NeedDaemonReload') == 'yes')
        else:
            found[n] = Identity(stated(n, units), stated(n, units, 'Group'), 'unit_files', file_user,
                                [p for p in unit_file.dropins(n, units) if any(k in ('User', 'Group') for k, _ in _service_lines(p))], False)
    return found


def identity(agent, units=None): return identities([agent], units)[agent]


def _reload():
    """systemctl daemon-reload -> whether it succeeded."""
    try: return subprocess.run(['systemctl', 'daemon-reload'], capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError): return False


def current(agent, units=None, reload=False):
    """The Identity of an agent for a command that changes it. When systemd reports NeedDaemonReload=yes for
    the unit and `reload` is given, systemd is reloaded first and its answer is read after that: the user and group it reported
    were those it last read, and a command that makes mounts or gives directories for them, and then reloads
    systemd as each such command does, would leave the agent running as another user than it acted for.
    systemd reports NeedDaemonReload=yes for every unit when any unit was enabled without a reload, as snapd
    does when it refreshes a snap, so that answer is not a reason to refuse. Refused when the reload fails
    or systemd still reports it afterwards. Without `reload`, for a preview, the Identity as reported."""
    who = identity(agent, units)
    if not reload or who.source != 'systemd' or not who.reload: return who
    failed = (f'systemd has unit files it has not read, and systemctl daemon-reload {{}}, so the user and group it reports for the agent "{agent}" '
              f'may be those of earlier files. Nothing was changed. Run sudo systemctl daemon-reload, then run this command again.')
    if not _reload(): raise Refused(failed.format('failed'))
    who = identity(agent, units)
    if who.source == 'systemd' and who.reload: raise Refused(failed.format('did not change that'))
    return who


def resolve_as(who):
    """(uid, gid, the name of the group) an agent runs with: the user of its Identity, and the group its unit
    assigns with Group=, a name or a number, where it assigns one; otherwise the user's primary group.
    Refused as resolve() is, and when the machine has no such group."""
    uid, gid, group = resolve(who.user)
    stated = (who.group or '').strip()
    if not stated or stated == group: return uid, gid, group
    try: g = grp.getgrgid(int(stated)) if stated.isdigit() else grp.getgrnam(stated)
    except KeyError: raise Refused(f'there is no group "{stated}" on this machine, and the unit of the agent assigns it with Group=') from None
    return uid, g.gr_gid, g.gr_name


def of(agent, units=None):
    """The user an agent runs as: what systemd reports for its unit, which is the unit file, every drop-in
    systemd applies and the state it last loaded. When systemd is not asked or does not answer: stated().
    None when there is no such unit or it names no user (systemd then runs it as root)."""
    return identity(agent, units).user


def differs(agent, who):
    """What to print when the unit file of an agent names another user than it runs as, else None."""
    if who.source != 'systemd' or who.file_user == who.user: return None
    why = (f'{", ".join(who.set_in)} sets it' if who.set_in else
           'systemd has not read the unit file since it changed: sudo systemctl daemon-reload' if who.reload else 'a drop-in or a setting of systemd outside the unit file sets it')
    return (f'the agent "{agent}" runs as {who.user or "root"}, and its unit file names {who.file_user or "no user"}: {why}')


def every(units=None):
    """{user: [agents]} for every agent unit, the agents in order, by the user each runs as (of()). An
    agent that runs as root, its unit naming no user, is under None."""
    found = {}
    units = units or UNITS
    try: names = unit_file.names(units)
    except OSError: return found
    names = [n for n in names if AGENT.match(f'agent-{n}.service')]
    for n, who in identities(names, units).items(): found.setdefault(who.user, []).append(n)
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
