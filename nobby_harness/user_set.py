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

An agent adopted in place has no state directory: its code and what it writes stay where they
are, with their owner. For it, between steps 2 and 4, the mount units it has are removed and
those for the new user are written, started and read back (nobby_harness/idmap.py); step 8
also sets RequiresMountsFor=, BindPaths=, TemporaryFileSystem= and HOME in the unit. With the
owner of its directories as the user, no mount is needed and the lines are taken out: the
form release 0.8.3 wrote. When a mount cannot be made, the earlier mount units are put back
and nothing else has changed.

Not changed: a unit the harness did not write; a path the unit grants with --rw outside the state
directory, which is listed with its owner.
"""
import glob, grp, os, pwd, subprocess

from . import agent_config, idmap, paths, unit_file, users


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
    """The ActiveState systemd reports for a unit: active, reloading, activating, deactivating,
    inactive, failed. None when it does not report one."""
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


def _group(gid):
    try: return grp.getgrgid(gid).gr_name
    except KeyError: return str(gid)


def _home_of(uid):
    """The home directory of a UID, or None."""
    try: return pwd.getpwuid(uid).pw_dir.rstrip('/') or None
    except KeyError: return None


def _workdir(unit):
    """The WorkingDirectory= of a unit file: for an agent adopted in place, its code directory."""
    try:
        with open(unit) as f: found = [l.split('=', 1)[1].strip() for l in f if l.startswith('WorkingDirectory=')]
    except OSError: return None
    return found[-1] if found else None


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
    # The unit is read from the file systemd uses and written in the directory nobby writes in. For a packaged unit
    # those are two files: the write is then a copy of the package's file with the change made, and what undoes the
    # write deletes the copy (docs/design/unit-location.md, decision 1).
    read, copy_of = unit_file.source(agent, UNITS), unit_file.packaged(agent, UNITS)
    if not os.path.isfile(read): raise Refused(f'there is no agent "{agent}": {unit_file.absent(agent, UNITS)}.')
    # With a reload pending, systemd is reloaded before its answer is read and anything is decided for the user it reports
    # (users.current): the directories would otherwise be taken from a user the agent no longer runs as after this command's reload.
    try: who = users.current(agent, UNITS, reload=_root())
    except users.Refused as e: raise Refused(str(e)) from None
    now = who.user
    if who.set_in:
        # The command writes User= and Group= in the unit file. A drop-in that assigns either is applied after it, so the
        # agent would go on running as the drop-in's user while its files were given to the new one.
        raise Refused(f'{", ".join(who.set_in)} sets User= or Group= for the agent "{agent}", and systemd applies a drop-in after the unit file. '
                      f'nobby user set writes the unit file, so the agent would still run as {now or "root"}. Nothing was changed. '
                      f'Remove those lines from the drop-in, run sudo systemctl daemon-reload, then run this command again.')
    if unit_file.grants(agent, UNITS) is None or now is None:
        raise Refused(f'{read} does not have the form the harness writes, so it is not changed. To change its user, set these lines in it:\n'
                      f'    User={asked or users.default(agent)}\n    Group=GROUP\nthen: sudo systemctl daemon-reload')
    # An agent adopted in place has no state directory: its code and what it writes are where they
    # were, owned by another user, and it reaches them through ID-mapped mounts (nobby_harness/idmap.py).
    in_place = not unit_file.state_directory(agent, UNITS)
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
    try: old_uid, old_gid, _ = users.resolve_as(who)                       # the group the unit assigns with Group=, where it assigns one
    except users.Refused:
        try: old_uid, old_gid, _ = users.resolve(now)                      # a Group= this machine does not have: the user's own group
        except users.Refused: old_uid = old_gid = None                     # the unit names a user this machine does not have

    mounts, closed, used, home, code_owner = [], [], [], None, None
    if in_place:
        code_at = _workdir(read)
        used = ([('--ro', code_at)] if code_at else []) + [(o, p) for o, p in unit_file.grants(agent, UNITS) if o in ('--ro', '--rw') and p]
        try: mounts, closed = idmap.plan(used, *(users.resolve(user)[:2] if users.exists(user) else (-1, -1)))
        except idmap.Refused as e: raise Refused(f'{e}. Nothing was changed.') from None
        code_owner = idmap.owner(code_at) if code_at else None
        home = _home_of(code_owner[0]) if code_owner and code_owner[0] else None
    earlier_mounts = idmap.of(agent)

    was = {what: _state(what) for what in (service, timer)}
    # Whether the service is restarted after the change: the lines printed before the question,
    # start() and the last lines all read this. A run in progress of a scheduled agent is not.
    restart = was[service] in ('active', 'reloading') or (was[service] == 'activating' and bool(agent_config.stays(agent, UNITS)))
    etc, code, requests = paths.etc(agent), os.path.join(CODE, agent), approval.directory(agent, 'requests')
    rest, served = outside(agent), services(agent)
    rest = [(path, o) for path, o in rest if not any(path == m or path.startswith(m.rstrip('/') + '/') for m, _, _ in mounts)]
    earlier = [n for n in served if user != users.SHARED and service_cli._tmpfile_earlier(_text(service_cli.tmpfile(n)), n)]

    if user == now: say(f'The agent "{agent}" runs as {user} already. This sets what depends on its user again:')
    else: say(f'This changes the Unix user of the agent "{agent}" from {now} to {user}:')
    if make: say(f'  {users.record(user)}    the user {user} is created')
    if was[service] in ('active', 'activating', 'reloading'):
        say(f'  {service}    stopped, then started' if restart else f'  {service}    its run in progress is stopped and is not restarted')
    if was[timer] == 'active': say(f'  {timer}    stopped, then started')
    if user != now: say(f'  {unit}    User= and Group=' + (f', in a copy of {copy_of}' if copy_of else ''))
    say(f'  {etc}/    root and the group of {user}, mode 0750')
    if os.path.isdir(code) and old_gid is not None and _tree(code, gid=old_gid): say(f'  {code}/    the group of {user}, where the group of {now} has it')
    if os.path.isdir(requests): say(f'  {requests}/    owned by {user}')
    for n in earlier: say(f'  {service_cli.tmpfile(n)}    the socket directory of the shared service {n} is opened to every user; the service admits a caller by its unit')
    if not in_place: say(f'  {paths.state(agent)}/    not changed now: systemd gives it to {user} when the unit next starts')
    for file in earlier_mounts: say(f'  {file}    removed' + (', and written again for the new user' if mounts else ''))
    if mounts:
        say(f'These stay where they are, with their owner, and are mounted for the agent with that owner mapped to {user}:')
        for path, o, g in mounts:
            say(f'  {path}    owned by {_name(o)}, group {_group(g)}')
            count, first = idmap.foreign(path, o, g)
            if count:
                say(f'    {count} entr{"y" if count == 1 else "ies"} there {"has" if count == 1 else "have"} another owner or group. The agent cannot change {"it" if count == 1 else "them"}, and it reads one that another user owns only where every user can:')
                for p in first: say(f'      {p}')
    elif in_place: say(f'Its directories need no mount: {user} can use each path the unit grants.')
    if rest:
        say('It does not change these, which the unit grants with --rw:')
        for path, path_owner in rest: say(f'  {path}    ' + (f'owned by {path_owner}' if path_owner else 'not there'))
        if any(path == paths.state('harness') or path.startswith(paths.state('harness') + '/') for path, _ in rest) and user != users.SHARED:
            say(f'  {paths.state("harness")} holds the usage logs of claude_call.py and local_call.py, which {users.SHARED} writes. As {user} the agent cannot write them.')
    beside = users.agents_of(user, UNITS, but=agent)
    if beside:
        say(f'The user {user} also runs: {", ".join(beside)}. The kernel does not separate agents of one user')
        say('from each other: each can read the other\'s files and signal its processes.')
    # Whether the unit's text changes is not known before the question when the user stays the same: its group and,
    # for an agent in place, the lines for its mounts are computed after the user exists. So the copy is stated as
    # what the command does when the text changes, and the last lines state whether it was made.
    if copy_of:
        for line in unit_file.copy_said(agent, UNITS): say(line)
        if user == now: say('The copy is made only when a line of the unit changes.')
    if not sure:
        out.write('Change it? [y/N]: '); out.flush()
        if not stdin.readline().strip().lower().startswith('y'):
            say(); say('Nothing was changed.')
            return 1

    # 1. The user.
    try:
        if asked is None: users.create(agent, (home or '/nonexistent') if in_place else paths.state(agent))
        uid, gid, group = users.resolve(user)
    except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was changed.') from None

    # 2. Stopped, and nothing is changed until systemd reports that neither is running.
    def start():
        ok = True
        if restart: ok = _systemctl('start', service)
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

    # 3. The state root. Not put back: it is the mode the current release creates. An agent in
    # place has no directory under it.
    opened = users.open_state_root() if user != users.SHARED and not in_place else []

    # The mounts of an agent in place, before anything else is changed: the earlier ones are
    # removed, since each names the earlier user's UID, and the new ones are written, started and
    # read back. When one cannot be made the earlier ones are put back and nothing else has changed.
    kept = {file: _text(file) for file in earlier_mounts}
    def restored(missing, as_they_were):
        """Say what the earlier mount units are after idmap.restore(), and start the agent again only over
        mounts that are as they were -> the exit status."""
        if not missing:
            again = start()
            say(f'{as_they_were} {"What was running was restarted." if again else f"It could not be restarted: systemctl status {service}"}')
            return 1
        say('Not restored:')
        for m in missing: say(f'  {m}')
        say('The agent is left stopped, and its timer with it: it is not started over mounts that are not as they were.')
        say(f'What systemd has: systemctl status {service} {" ".join(os.path.basename(f) for f in sorted(set(kept) | set(idmap.of(agent))))}'.rstrip())
        return 1
    mapped = None
    if in_place:
        idmap.remove(agent)
        left = idmap.of(agent)
        if left:
            # A mount that is still there keeps its mount point: a new mount started at it would be reported
            # as started while the earlier one is what the agent gets.
            missing = idmap.restore(agent, kept)
            say(); say(f'It was not changed: {idmap.said_left(left)}')
            return restored(missing, 'The unit and its mount units are as they were.')
        try:
            mounts, closed = idmap.plan(used, uid, gid)
            failed = idmap.start(idmap.write(agent, mounts, uid, gid), [idmap.where(agent, n) for n in range(1, len(mounts) + 1)], mounts, uid, gid) if mounts else None
            if not mounts: _systemctl('daemon-reload', wait=60)
        except (idmap.Refused, OSError) as e: failed = ('the mount units', getattr(e, 'strerror', None) or str(e))
        if failed:
            missing = idmap.restore(agent, kept)
            why = failed[1] or 'systemd gave no reason'
            say(); say(f'It was not changed: the ID-mapped mount {failed[0]} could not be made: {why}.' + ('' if 'does not support' in why else ' The filesystem of the path may not support such a mount.'))
            return restored(missing, 'The mount units written for it were removed. The unit is as it was.')
        ul, sl = idmap.lines(agent, mounts, closed)
        mapped = (ul, sl, home if home and code_owner and code_owner[0] != uid else None)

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
        before = unit_file.set_user(agent, user, group, UNITS, mapped=mapped, root=os.path.join(idmap.ROOT, agent))
        if before is None: raise Refused(f'{read} has no single User= line')
        if not _systemctl('daemon-reload', wait=60):
            raise Refused('systemctl daemon-reload failed')
    except (OSError, Refused, service_cli.Refused) as e:
        missing, noted = [], None
        if before:
            try: unit_file.put_back(agent, before, UNITS, copy_of=copy_of)
            except OSError as x: missing.append(f'{unit} could not be ' + ('deleted' if copy_of else 'written back') + f': {x.strerror or type(x).__name__}')
        if in_place: missing += idmap.restore(agent, kept)
        elif not _systemctl('daemon-reload', wait=60):
            # No mount is involved and the unit file is as it was, so the agent is started. What systemd has loaded is stated.
            noted = 'systemctl daemon-reload failed once more. The unit file is as it was; run sudo systemctl daemon-reload so that systemd reads it.'
        for undo in reversed(done):
            try: undo()
            except OSError as x: missing.append(f'{x.filename}: its owner or mode could not be put back: {x.strerror}')
        why = f'{e.filename}: {e.strerror}' if isinstance(e, OSError) else str(e).rstrip('.')
        say(); say(f'It was not changed: {why}.')
        if noted: say(noted)
        return restored(missing, 'The unit, its settings, its copy and its approval requests are as they were.')

    # 9. Started as the new user.
    started = start()
    say(); say(f'The agent "{agent}" runs as {user}.' if user != now else f'The agent "{agent}" runs as {user}, as before.')
    if opened:
        say(f'{opened[-1]} is now mode 0751, so that a user other than {users.SHARED} reaches its own state directory.')
        if len(opened) > 1: say(f'Before that, {len(opened) - 1} entr{"y" if len(opened) == 2 else "ies"} in it lost all access for other users.')
    for n in opened_services: say(f'The socket directory of the shared service {n} is open to every user now ({service_cli.tmpfile(n)}). The service was not restarted.')
    if copy_of and before: say(f'{unit} is a copy of {copy_of} with the change, and systemd uses it now (nobby show {agent}).')
    elif copy_of: say(f'No line of the unit changed, so no copy was made: systemd uses {copy_of}.')
    if not started:
        say(f'It could not be started as {user}. See: systemctl status {service}    journalctl -u {service} -n 50')
        if user != now: say(f'To set the earlier user again:  sudo nobby user set {agent} --user {now}')
        return 1
    if restart: say(f'{service} was restarted.')
    elif in_place: say(f'{service} was not running.')
    else: say(f'{service} was not running. systemd gives {paths.state(agent)} to {user} when it next starts.')
    if mounts: say(f'{len(mounts)} mount unit{"" if len(mounts) == 1 else "s"} under {idmap.UNITS} map{"s" if len(mounts) == 1 else ""} {", ".join(path for path, _, _ in mounts)} to {user}. On disk no owner changed.')
    elif in_place and kept: say(f'Its {len(kept)} mount unit{"" if len(kept) == 1 else "s"} {"was" if len(kept) == 1 else "were"} removed: {user} owns its directories.')
    if user != now and now != users.SHARED and users.created(now) and not users.agents_of(now, UNITS):
        say(f'No agent runs as {now} any more. The harness leaves the user (nobby user list).')
    if user != now: say(f'To set the earlier user again:  sudo nobby user set {agent} --user {now}')
    return 0


def _text(path):
    try:
        with open(path) as f: return f.read()
    except OSError: return None
