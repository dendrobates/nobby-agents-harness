# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby user set: change the Unix user of one installed agent
(docs/design/agent-identity.md, "Commands").

An agent of release 0.8.3 or earlier runs as nobby-agents, with every other such agent. set
gives one agent the user nobby new gives a new one, or a user the owner names, and changes
what depends on the user. In order:

    1  the user is created (users.create) or looked up
    2  the unit and its timer are stopped
    3  the state root is made passable for a user other than nobby-agents (users.open_state_root)
    4  /etc/nobby-agents/AGENT becomes root's and the new group's, mode 0750
    5  a copy nobby adopt --copy made changes group, where the old group has it
    6  the approval requests directory, where there is one, changes owner
    7  a shared service the unit grants gets the current tmpfiles.d line, where it has the
       one release 0.8.3 wrote
    8  User= and Group= are set in the unit, and systemd reloads
    9  what step 2 stopped is started

The state directory is not changed here: systemd gives a StateDirectory= to the unit's User=,
recursively, when the unit next starts (systemd.exec(5)).

A failure in steps 4 to 8 puts back what steps 4 to 6 and 8 changed, and starts what was
stopped. A failure in step 9 leaves the new user: the command that sets the earlier one again
is printed. Steps 1, 3 and 7 are not put back: each leaves a state the current release
creates anyway, and none stops an agent of release 0.8.3 from running.

Not changed: an agent adopted in place, which has no StateDirectory= and runs as a person;
a unit the harness did not write; a path the unit grants with --rw outside the state
directory, which is listed with its owner.
"""
import glob, os, pwd, subprocess

from . import paths, unit_file, users


class Refused(Exception):
    """The command changed nothing, and says why."""


UNITS = unit_file.UNITS
CODE = '/usr/local/share/nobby-agents'
_chown = os.chown               # tests replace both: they are not run as root
_lchown = os.lchown


def _systemctl(*argv, wait=150):
    try: return subprocess.run(['systemctl', *argv], capture_output=True, timeout=wait).returncode == 0
    except (OSError, subprocess.SubprocessError): return False


def _state(name):
    """What systemd says of a unit: active, activating, inactive, failed. None when it does not say."""
    try: r = subprocess.run(['systemctl', 'show', name, '-p', 'ActiveState', '--value'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError): return None
    return r.stdout.strip() or None if r.returncode == 0 else None


def _transient(agent):
    """The transient units of nobby run AGENT that are running now."""
    try:
        r = subprocess.run(['systemctl', 'list-units', '--plain', '--no-legend', '--state=active,activating,deactivating',
                            f'agent-{agent}.run-*.service', f'agent-{agent}.cmd-*.service'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError): return []
    return [l.split()[0] for l in r.stdout.splitlines() if l.split()]


def _root(): return os.geteuid() == 0


def _name(uid):
    try: return pwd.getpwuid(uid).pw_name
    except KeyError: return str(uid)


def _dropin_user(agent):
    """The drop-in of the unit that sets User=, or None. systemd reads drop-ins after the unit
    file, so with one the unit's own line decides nothing."""
    for path in sorted(glob.glob(unit_file.path(agent, UNITS) + '.d/*.conf')):
        if any(key == 'User' for key, _ in users._service_lines(path)): return path
    return None


def outside(agent):
    """The paths the unit grants with --rw outside the agent's state directory and its approval
    requests -> [(path, owner or None when it is not there)]."""
    from . import approval
    own = (paths.state(agent), approval.directory(agent, 'requests'))
    found = []
    for option, path in unit_file.grants(agent, UNITS) or []:
        if option != '--rw' or not path or any(path == p or path.startswith(p + '/') for p in own): continue
        try: found.append((path, _name(os.stat(path).st_uid)))
        except OSError: found.append((path, None))
    return found


def services(agent):
    """The shared services whose socket directory the unit grants, sorted."""
    root = paths.service('run') + '/'
    names = set()
    for option, path in unit_file.grants(agent, UNITS) or []:
        if path and path.startswith(root):
            name = path[len(root):].split('/')[0]
            if name: names.add(name)
    return sorted(names)


def _tree(top, uid=None, gid=None):
    """Every path under and including `top` that is owned by `uid`, or has the group `gid`,
    symbolic links included and not followed."""
    found = []
    for folder, dirs, files in os.walk(top):
        for path in [folder] + [os.path.join(folder, n) for n in files] + [os.path.join(folder, d) for d in dirs if os.path.islink(os.path.join(folder, d))]:
            try: st = os.lstat(path)
            except OSError: continue
            if (uid is not None and st.st_uid == uid) or (gid is not None and st.st_gid == gid): found.append(path)
    return found


def run(agent, asked, sure, out, stdin):
    """Change the user of `agent` to the default one (asked None) or to the user `asked`
    -> 0 done or nothing to do, 1 not done."""
    def say(text=''): print(text, file=out, flush=True)
    from . import approval, service_cli
    unit, service, timer = unit_file.path(agent, UNITS), f'agent-{agent}.service', f'agent-{agent}.timer'
    if not os.path.isfile(unit): raise Refused(f'there is no agent "{agent}": no {unit}.')
    now = users.of(agent, UNITS)
    if unit_file.grants(agent, UNITS) is None or now is None:
        raise Refused(f'{unit} does not have the form the harness writes, so it is not changed. To change its user, set these lines in it:\n'
                      f'    User={asked or users.default(agent)}\n    Group=GROUP\nthen: sudo systemctl daemon-reload')
    if not unit_file.state_directory(agent, UNITS):
        raise Refused(f'the agent "{agent}" was adopted in place: it runs as {now} from a directory of that user, and its unit has no StateDirectory=. '
                      'set does not change such an agent.')
    held = _dropin_user(agent)
    if held: raise Refused(f'{held} sets User= for the agent "{agent}". systemd reads it after the unit, so the unit\'s own line decides nothing. Change the user there.')
    if not _root(): raise Refused('set changes a unit and the owners of directories. Run it as root.')
    running = _transient(agent)
    if running: raise Refused(f'{", ".join(running)} is running: a command of nobby run {agent}. Wait until it has ended, then run this again.')

    # The user it gets. One the owner names is only looked up; the default one is created after the yes.
    make = asked is None and not users.exists(users.default(agent))
    try:
        if asked is None: users.check(agent)
        else: users.resolve(asked)
    except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was changed.') from None
    user = asked or users.default(agent)
    try: old_uid, old_gid, _ = users.resolve(now)
    except users.Refused: old_uid = old_gid = None                         # the unit names a user this machine does not have

    was = {what: _state(what) for what in (service, timer)}
    etc, code, requests = paths.etc(agent), os.path.join(CODE, agent), approval.directory(agent, 'requests')
    rest, served = outside(agent), services(agent)
    earlier = [n for n in served if user != users.SHARED and service_cli._tmpfile_earlier(_text(service_cli.tmpfile(n)), n)]

    if user == now: say(f'The agent "{agent}" runs as {user} already. This sets what depends on its user again:')
    else: say(f'This changes the Unix user of the agent "{agent}" from {now} to {user}:')
    if make: say(f'  {users.record(user)}    the user {user} is created')
    if was[service] in ('active', 'activating', 'reloading'):
        say(f'  {service}    stopped, then started' if was[service] != 'activating' or _stays(unit) else f'  {service}    its run in progress is stopped and is not restarted')
    if was[timer] == 'active': say(f'  {timer}    stopped, then started')
    if user != now: say(f'  {unit}    User= and Group=')
    say(f'  {etc}/    root and the group of {user}, mode 0750')
    if os.path.isdir(code) and old_gid is not None and _tree(code, gid=old_gid): say(f'  {code}/    the group of {user}, where the group of {now} has it')
    if os.path.isdir(requests): say(f'  {requests}/    owned by {user}')
    for n in earlier: say(f'  {service_cli.tmpfile(n)}    the socket directory of the shared service {n} is opened to every user; the service admits a caller by its unit')
    say(f'  {paths.state(agent)}/    not changed now: systemd gives it to {user} when the unit next starts')
    if rest:
        say('It does not change these, which the unit grants with --rw:')
        for path, owner in rest: say(f'  {path}    ' + (f'owned by {owner}' if owner else 'not there'))
        if any(path == paths.state('harness') or path.startswith(paths.state('harness') + '/') for path, _ in rest) and user != users.SHARED:
            say(f'  {paths.state("harness")} holds the usage logs of claude_call.py and local_call.py, which {users.SHARED} writes. As {user} the agent cannot write them.')
    beside = users.agents_of(user, UNITS, but=agent)
    if beside:
        say(f'The user {user} also runs: {", ".join(beside)}. The kernel does not separate agents of one user')
        say('from each other: each can read the other\'s files and signal its processes.')
    if not sure:
        out.write('Change it? [y/N]: '); out.flush()
        if not stdin.readline().strip().lower().startswith('y'):
            say(); say('Nothing was changed.')
            return 1

    # 1. The user.
    try:
        if asked is None: users.create(agent, paths.state(agent))
        uid, gid, group = users.resolve(user)
    except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was changed.') from None

    # 2. Stopped, and nothing is changed until systemd reports that neither is running.
    def start():
        ok = True
        if was[service] == 'active' or (was[service] == 'activating' and _stays(unit)): ok = _systemctl('start', service)
        if was[timer] == 'active': ok = _systemctl('start', timer) and ok
        return ok
    if was[timer] == 'active': _systemctl('stop', timer)
    if was[service] not in ('inactive', 'failed'): _systemctl('stop', service)
    for what in (service, timer):
        runs = _state(what)
        if runs not in ('inactive', 'failed'):
            start()
            say(); say(f'{what} could not be stopped: systemd ' + (f'reports it as {runs}' if runs else 'did not report whether it is running') + '. Nothing was changed.')
            return 1

    # 3. The state root. Not put back: it is the mode the current release creates.
    opened = users.open_state_root() if user != users.SHARED else []

    done, before, opened_services = [], None, []            # done: what puts back steps 4 to 6, in the order they were made
    try:
        # 4. Its settings.
        os.makedirs(etc, 0o750, exist_ok=True)
        st = os.stat(etc)
        done.append((lambda: (_chown(etc, st.st_uid, st.st_gid), os.chmod(etc, st.st_mode & 0o7777))))
        _chown(etc, 0, gid); os.chmod(etc, 0o750)
        # 5. A copy: only what the old group has, so a file its author gave to another group is left.
        if os.path.isdir(code) and old_gid is not None and old_gid != gid:
            for path in _tree(code, gid=old_gid):
                _lchown(path, -1, gid); done.append((lambda path=path: _lchown(path, -1, old_gid)))
        # 6. Its approval requests: the directory and the requests the agent filed as the old user.
        if os.path.isdir(requests) and old_uid is not None and old_uid != uid:
            for path in _tree(requests, uid=old_uid):
                _lchown(path, uid, -1); done.append((lambda path=path: _lchown(path, old_uid, -1)))
        elif os.path.isdir(requests) and old_uid is None:
            _lchown(requests, uid, -1)
        # 7. Shared services. Not put back: the line is the one the current release writes.
        opened_services = [n for n in earlier if service_cli.open_directory(n)]
        # 8. The unit.
        before = unit_file.set_user(agent, user, group, UNITS)
        if before is None: raise Refused(f'{unit} has no single User= line')
        if not _systemctl('daemon-reload', wait=60):
            raise Refused('systemctl daemon-reload failed')
    except (OSError, Refused, service_cli.Refused) as e:
        if before: unit_file.put_back(agent, before, UNITS); _systemctl('daemon-reload', wait=60)
        for undo in reversed(done):
            try: undo()
            except OSError: pass
        again = start()
        why = f'{e.filename}: {e.strerror}' if isinstance(e, OSError) else str(e).rstrip('.')
        say(); say(f'It was not changed: {why}.')
        say(f'The unit, its settings, its copy and its approval requests are as they were. {"What was running was restarted." if again else f"It could not be restarted: systemctl status {service}"}')
        return 1

    # 9. Started as the new user.
    started = start()
    say(); say(f'The agent "{agent}" runs as {user}.' if user != now else f'The agent "{agent}" runs as {user}, as before.')
    if opened:
        say(f'{opened[-1]} is now mode 0751, so that a user other than {users.SHARED} reaches its own state directory.')
        if len(opened) > 1: say(f'Before that, {len(opened) - 1} entr{"y" if len(opened) == 2 else "ies"} in it lost all access for other users.')
    for n in opened_services: say(f'The socket directory of the shared service {n} is open to every user now ({service_cli.tmpfile(n)}). The service was not restarted.')
    if not started:
        say(f'It could not be started as {user}. See: systemctl status {service}    journalctl -u {service} -n 50')
        if user != now: say(f'To set the earlier user again:  sudo nobby user set {agent} --user {now}')
        return 1
    if was[service] == 'active' or (was[service] == 'activating' and _stays(unit)): say(f'{service} was restarted.')
    else: say(f'{service} was not running. systemd gives {paths.state(agent)} to {user} when it next starts.')
    if user != now and now != users.SHARED and users.created(now) and not users.agents_of(now, UNITS):
        say(f'No agent runs as {now} any more. The harness leaves the user (nobby user list).')
    if user != now: say(f'To set the earlier user again:  sudo nobby user set {agent} --user {now}')
    return 0


def _text(path):
    try:
        with open(path) as f: return f.read()
    except OSError: return None


def _stays(unit):
    """Whether a unit file is that of a long-running agent: its ExecStart= line says so."""
    try:
        with open(unit) as f: return any(line.strip().rstrip('\\').strip() in ('--long-running', '--stays-up') for line in f)
    except OSError: return False
