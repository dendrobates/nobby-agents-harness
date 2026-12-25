# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby paths: the directories and files an agent may read and write
(docs/design/desktop-operations.md, "nobby paths").

    nobby paths add AGENT [--ro PATH]... [--rw PATH]... [--yes] [--preview] [--expect SHA256] [--json]
                                                             let an agent read (--ro) or write (--rw) a directory or a file (root)
    nobby paths remove AGENT PATH... [--yes] [--preview] [--expect SHA256] [--json]
                                                             take such a path from an agent (root)

An agent sees the read-only system and what its unit grants: one line of ExecStart= for each
path, --ro PATH or --rw PATH. add writes such a line, and remove takes one out. Each lists what
it will change and asks. nobby show AGENT prints the paths an agent has.

add of a path the agent has with the same option changes nothing. --rw for a path it has with
--ro sets the line to --rw; --ro for a path it has with --rw changes nothing, since it may read
what it may write. A path goes after every path it is inside, the order the sandbox applies
them in.

add refuses a path with %, $, a backslash, a quotation mark, whitespace or a control character
in its name, which systemd interprets in ExecStart=, and a path with a colon that needs an
ID-mapped mount (unit_file.refuses). It names the character and the path; --preview refuses it
too. A path of that kind that the unit has already is written again as it is.

remove refuses the paths the agent runs from: its settings directory, its state directory and
its code directory. It refuses a path another command granted and names the command that
removes it: the directories and the rules file of nobby approvals on, and the plugin directory
of nobby telemetry on.

A running agent keeps the paths it started with until it is restarted; neither command restarts
it, except as follows. An agent adopted in place reaches a path of another user through an
ID-mapped mount (nobby_harness/idmap.py). When a change alters which paths need one, the agent
and its timer are stopped, its mount units are written again, started and read back, the
unit's lines for them are set, and what was running is started. When a mount cannot be made,
the earlier mount units and the unit are put back.

--preview works the change out, prints it and writes nothing; it requires no root. With --json
it prints one JSON document with the text the unit would have and its SHA-256. --expect SHA256
writes the change only when the unit it would write has that SHA-256. --json without --preview
prints the result as one JSON document and requires --yes (nobby_harness/change.py).

Neither changes a unit the harness did not write, nor the unit of an agent that a package
installed (docs/design/unit-location.md).

Exit status: 0 done or nothing to do, 1 not done, 2 a wrong command line.
"""
import os, pwd, subprocess, sys

from . import agent_config, idmap, paths, unit_file, user_set, users

USAGE = __doc__.split('\n\n')[1]
UNITS = unit_file.UNITS


class Refused(Exception):
    """The command changed nothing, and says why."""


def _root(): return os.geteuid() == 0


def _inside(path, top): return path == top or path.startswith(top.rstrip('/') + '/')


def _text(file):
    try:
        with open(file) as f: return f.read()
    except OSError: return ''


def _can(uid, gid, how, path):
    """Whether the user can reach ('-e'), read ('-r'), search ('-x') or write ('-w') a path, by its
    owner, its groups and its ACL: access(2) in a process with that user's UID, GID and
    supplementary groups. For a directory, to read is also to search it. None when that could not
    be run. test(1) is not used: the test of uutils coreutils decides from the mode bits and
    reports a path that an ACL grants as not readable."""
    mode = {'-e': os.F_OK, '-r': os.R_OK | (os.X_OK if os.path.isdir(path) else 0), '-x': os.X_OK, '-w': os.W_OK}[how]
    try:
        groups = os.getgrouplist(pwd.getpwuid(uid).pw_name, gid)
        r = subprocess.run([sys.executable, '-c', 'import os, sys; sys.exit(0 if os.access(sys.argv[1], int(sys.argv[2])) else 1)', path, str(mode)],
                           user=uid, group=gid, extra_groups=groups, capture_output=True, timeout=30)
    except (OSError, KeyError, subprocess.SubprocessError): return None
    return r.returncode == 0 if r.returncode in (0, 1) else None


def _home(unit):
    """The value of Environment=HOME= in a unit file, or None."""
    found = [l.split('=', 2)[2].strip() for l in _text(unit).split('\n') if l.startswith('Environment=HOME=')]
    return found[-1] if found else None


def _mapped_now(agent):
    """The paths the agent's mount units map, in the order of the units."""
    found = []
    for file in sorted(idmap.of(agent), key=lambda f: int(f[:-len('.mount')].rsplit('-', 1)[1])):
        found += [l.split('=', 1)[1].strip() for l in _text(file).split('\n') if l.startswith('What=')]
    return found


def kept(agent, units=None):
    """The paths remove refuses for an agent -> [(path, what it is, the command that removes it or
    None)]: a path equal to one of these or inside it is not removed. With no command, the path
    is one the agent runs from."""
    from . import approve_cli, telemetry_cli
    found = [(paths.etc(agent), 'its settings directory', None), (paths.state(agent), 'its state directory', None)]
    code = user_set._workdir(unit_file.source(agent, units))
    if code: found.append((code, 'its code directory', None))
    found.append((paths.approvals(agent), 'a directory of its approval requests', f'sudo nobby approvals off {agent}'))
    found.append((paths.etc(approve_cli.RULES), 'the file of approval rules', f'sudo nobby approvals off {agent}'))
    plugin = telemetry_cli.directory(agent, units)
    if plugin: found.append((plugin, 'the directory of the telemetry plugin', f'sudo nobby telemetry off {agent}'))
    return found


def plan(agent, add, remove, units=None):
    """What the change is -> (entries, did): entries is every grant of the unit that names a
    path, (option, path), as it is to be written; did is [(path, option, what)] in the order
    asked, what one of 'added', 'set to --rw', 'present', 'writable already', 'removed',
    'absent'. Refused for a path that cannot be added or removed.
    add: (option, path) pairs, option --ro or --rw. remove: paths."""
    from . import agent_cli
    units = units or UNITS
    grants = unit_file.grants(agent, units)
    entries = [(o, p) for o, p in grants if p and p.startswith('/')]
    did = []
    for option, path in add:
        if not os.path.isabs(path): raise Refused(f'"{path}" does not begin with /. Nothing was changed.')
        path = path.rstrip('/') or '/'
        why = unit_file.refuses(path)
        if why: raise Refused(f'{why}. Nothing was changed.')
        try: os.lstat(path)
        except PermissionError: raise Refused(f'{path} cannot be examined by this user: a directory above it is closed to it. Run the command as root. Nothing was changed.') from None
        except OSError: raise Refused(f'there is no {path}. Nothing was changed.') from None
        has = [o for o, p in entries if p == path and o in ('--ro', '--rw')]
        if option in has: did.append((path, option, 'present'))
        elif '--rw' in has: did.append((path, option, 'writable already'))
        elif has:
            entries = [('--rw', p) if p == path and o == '--ro' else (o, p) for o, p in entries]
            did.append((path, option, 'set to --rw'))
        else:
            entries.append((option, path)); did.append((path, option, 'added'))
    refused = kept(agent, units)
    for path in remove:
        path = path.rstrip('/') or '/'
        why = [(what, command) for top, what, command in refused if _inside(path, top)]
        if why and why[0][1]: raise Refused(f'{path} is not removed: it is {why[0][0]}, which another command granted. Nothing was changed. To remove it: {why[0][1]}')
        if why: raise Refused(f'{path} is not removed: it is {why[0][0]}, which the agent runs from. Nothing was changed. To remove the agent: sudo nobby remove {agent}')
        has = [(o, p) for o, p in entries if p == path and o in ('--ro', '--rw')]
        if not has: did.append((path, None, 'absent')); continue
        entries = [e for e in entries if e not in has]
        did.append((path, has[0][0], 'removed'))
    return agent_cli._ordered(entries), did


def run(agent, add, remove, sure, out, stdin, err=None, flags=None):
    """Add and remove path grants of `agent` -> 0 done or nothing to do, 1 not done.
    flags: the options of nobby_harness/change.py, --preview, --expect and --json."""
    from . import change, json_document as jd
    todo = change.Run('paths add' if add else 'paths remove', out, err or sys.stderr, flags)
    try: return _run(agent, add, remove, sure, todo, stdin)
    except Refused as e: return todo.refused(str(e))
    except change.Changed as e: return todo.refused(str(e), 'preview_changed')


def _run(agent, add, remove, sure, todo, stdin):
    from . import change, json_document as jd
    out = todo.out
    def say(text=''): print(text, file=out, flush=True)
    unit, service, timer = unit_file.path(agent, UNITS), f'agent-{agent}.service', f'agent-{agent}.timer'
    # The unit is read from the file systemd uses and written in the directory nobby writes in. For a packaged unit
    # those are two files: the write is then a copy of the package's file with the change made, and what undoes the
    # write deletes the copy (docs/design/unit-location.md, decision 1).
    read, copy_of = unit_file.source(agent, UNITS), unit_file.packaged(agent, UNITS)
    if not os.path.isfile(read): raise Refused(f'there is no agent "{agent}": {unit_file.absent(agent, UNITS)}.')
    if agent_config.sandboxed(agent, UNITS) is False:
        raise Refused(agent_config.NO_SANDBOX.format(name=agent, what='there is no sandbox path to grant or to remove'))
    if unit_file.grants(agent, UNITS) is None:
        lines = [f'    {o} {p} \\' for o, p in add] or [f'    --ro {p} \\    or    --rw {p} \\' for p in remove]
        raise Refused(f'{read} does not have the form the harness writes, so it is not changed. '
                      f'{"Add to" if add else "Take from"} its ExecStart=, before the line of the command:\n' + '\n'.join(lines) + '\nthen: sudo systemctl daemon-reload')
    entries, did = plan(agent, add, remove, UNITS)
    changed = [d for d in did if d[2] in ('added', 'set to --rw', 'removed')]
    def report(path, option, what):
        if what == 'present': return f'  {path}    the agent has it already, {option}'
        if what == 'writable already': return f'  {path}    the agent may write it already (--rw), so it may read it'
        if what == 'absent': return f'  {path}    the unit grants no such path'
        if what == 'set to --rw': return f'  {path}    --rw, in place of --ro'
        return f'  {path}    {option}, {what}'
    changes = [{'path': path, 'option': option, 'change': what} for path, option, what in did]
    if not changed:
        now_text = _text(read)
        same = change.plan(todo.command, files=[(read, now_text)], changed=False)
        todo.check(same)
        say(f'Nothing to change for the agent "{agent}":')
        for d in did: say(report(*d))
        if todo.preview:
            return todo.document({'changes': jd.ok(changes=changes), 'unit': jd.ok(path=read, text=now_text, timer_path=None, timer_text=None, sha256=same, changed=False, copy_of=None),
                                  'mounts': jd.ok(replaced=False, mounts=[]), 'access': jd.ok(paths=[]), 'effects': jd.ok(effects=[])})
        return todo.result(0, changed=False)
    if not todo.preview and not _root(): raise Refused('paths changes a unit. Run it as root.')

    # The user and the group systemd runs the agent with decide the mounts and what the agent can reach. When
    # systemd has a reload pending, what it reports may not be what the agent runs as after the reload this
    # command makes: systemd is reloaded first, and its answer is read after that (users.current). A preview reloads nothing.
    try: who = users.current(agent, UNITS, reload=not todo.preview)
    except users.Refused as e: raise Refused(str(e)) from None
    user = who.user
    try: uid, gid, group = users.resolve_as(who) if user else (None, None, None)
    except users.Refused: uid = gid = group = None
    in_place = not unit_file.state_directory(agent, UNITS)
    if in_place and uid is None: raise Refused(f'the unit of the agent "{agent}" names ' + (f'the user {user}, which this machine does not have' if user else 'no user') + '. Nothing was changed.')
    used = [(o, p) for o, p in entries if o in ('--ro', '--rw')]
    mounts, closed, notes, access = [], [], [], []
    if in_place and uid is not None:
        code = user_set._workdir(read)
        try: mounts, closed = idmap.plan(([('--ro', code)] if code else []) + used, uid, gid)
        except idmap.Refused as e: raise Refused(f'{e}. Nothing was changed.') from None
    elif uid is not None:
        # An agent that runs from a copy has no mount: a path its user cannot use stays unusable, and that is said.
        for path, option, what in changed:
            if what == 'removed': continue
            writes = what == 'set to --rw' or option == '--rw'
            st = os.stat(path)
            has = f'owned by {user_set._name(st.st_uid)}, group {user_set._group(st.st_gid)}, mode {st.st_mode & 0o7777:04o}'
            reach = _can(uid, gid, '-e', path)
            if reach is False:
                # The sandbox cannot bind a path its user cannot reach, and the agent would not start
                # (docs/design/desktop-operations.md, decision 11): nothing is written.
                above, at = [], os.path.dirname(path)
                while at != '/': above.insert(0, at); at = os.path.dirname(at)
                shut = next((d for d in above if _can(uid, gid, '-x', d) is False), None)
                raise Refused(f'{user}, the user of the agent "{agent}", cannot reach {path} ({has}): it cannot search {shut or "a directory above it"}. '
                              f'The sandbox cannot bind such a path, and the agent would not start. Nothing was changed. Give {user} access first, for example:\n'
                              + (f'    sudo setfacl -m u:{user}:x {shut}\n' if shut else '')
                              + f'    sudo setfacl -R -m u:{user}:{"rwX" if writes else "rX"} {path}')
            reads = _can(uid, gid, '-r', path) if reach else None
            can_write = _can(uid, gid, '-w', path) if reach and writes else None
            access.append({'path': path, 'reach': reach, 'read': reads, 'write': can_write})
            if reads is False: notes.append(f'{user} cannot read {path} ({has}). The agent gets "Permission denied" there until that is changed.')
            elif can_write is False: notes.append(f'{user} cannot write {path} ({has}). The agent gets "Permission denied" when it writes there until that is changed.')
            elif reach is None: notes.append(f'Whether {user} can use {path} was not tested: the test runs as that user, which requires root. The command run as root refuses a path that user cannot reach.')
    now = _mapped_now(agent) if in_place else []
    remount = in_place and [p for p, _, _ in mounts] != now
    was = {what: user_set._state(what) for what in (service, timer)}
    restart = was[service] in ('active', 'reloading') or (was[service] == 'activating' and bool(agent_config.stays(agent, UNITS)))
    if remount:
        running = user_set._transient(agent)
        if running: raise Refused(f'{", ".join(running)} is running: a command of nobby run {agent}. Wait until it has ended, then run this again.')
    mapped = (*idmap.lines(agent, mounts, closed), _home(read)) if remount else None
    texts = unit_file.paths_text(agent, entries, UNITS, mapped=mapped, root=os.path.join(idmap.ROOT, agent) if remount else None)
    if texts is None: raise Refused(f'{read} could not be changed. Nothing was changed.')
    say(f'This changes the paths of the agent "{agent}" in {unit}' + (f', a copy of {copy_of}:' if copy_of else ':'))
    for d in did: say(report(*d))
    for line in unit_file.copy_said(agent, UNITS): say(line)
    effects, described = [], []
    if remount:
        if was[service] in ('active', 'activating', 'reloading'):
            say(f'  {service}    stopped, then started' if restart else f'  {service}    its run in progress is stopped and is not restarted')
            effects.append({'effect': 'stop', 'detail': service})
        if was[timer] == 'active': say(f'  {timer}    stopped, then started'); effects.append({'effect': 'stop', 'detail': timer})
        for file in idmap.of(agent): say(f'  {file}    removed' + (', and written again' if mounts else ''))
        effects.append({'effect': 'replace_mounts', 'detail': f'{len(now)} mount units removed, {len(mounts)} written'})
        if mounts:
            say(f'These stay where they are, with their owner, and are mounted for the agent with that owner mapped to {user}:')
            for path, o, g in mounts:
                say(f'  {path}    owned by {user_set._name(o)}, group {user_set._group(g)}' + ('' if path in now else '    a new mount'))
                entry = {'path': path, 'owner': user_set._name(o), 'group': user_set._group(g), 'new': path not in now, 'foreign_count': None, 'foreign_first': None}
                described.append(entry)
                if path in now: continue
                if not os.access(path, os.R_OK | os.X_OK): continue             # not readable by whoever runs the preview: the entries there are not counted
                count, first = idmap.foreign(path, o, g)
                entry.update(foreign_count=count, foreign_first=first)
                if count:
                    say(f'    {count} entr{"y" if count == 1 else "ies"} there {"has" if count == 1 else "have"} another owner or group. The agent cannot change {"it" if count == 1 else "them"}, and it reads one that another user owns only where every user can:')
                    for p in first: say(f'      {p}')
    elif was[service] in ('active', 'activating', 'reloading'):
        say(f'{service} is running and keeps the paths it started with. To apply the change: sudo systemctl restart {service}')
    if copy_of: effects.append({'effect': 'copy_unit', 'detail': f'{copy_of} to {unit}'})
    effects += [{'effect': 'write_unit', 'detail': unit}, {'effect': 'daemon_reload', 'detail': None}]
    if remount and restart: effects.append({'effect': 'start', 'detail': service})
    if remount and was[timer] == 'active': effects.append({'effect': 'start', 'detail': timer})
    # The hash of the whole plan, compared before anything is changed: the unit's text, the mounts and each effect. An agent
    # that became active since the preview has a stop and a start among its effects, and then another hash.
    sha = change.plan(todo.command, files=[(unit, texts[1])], mounts=[{k: m[k] for k in ('path', 'owner', 'group', 'new')} for m in described],
                      effects=effects, replaces_mounts=bool(remount), changed=True)
    todo.check(sha)
    for note in notes: say(note)
    if todo.preview:
        tested = jd.ok(paths=access) if not any(a['reach'] is None for a in access) else jd.unavailable('permission_denied', 'paths')
        return todo.document({'changes': jd.ok(changes=changes), 'unit': jd.ok(path=unit, text=texts[1], timer_path=None, timer_text=None, sha256=sha, changed=True, copy_of=copy_of),
                              'mounts': jd.ok(replaced=bool(remount), mounts=described), 'access': tested, 'effects': jd.ok(effects=effects),
                              'service': jd.ok(unit=service, active_state=was[service], restarted=bool(remount and restart))})
    if not sure:
        out.write('Change it? [y/N]: '); out.flush()
        if not stdin.readline().strip().lower().startswith('y'):
            say(); say('Nothing was changed.')
            return 1

    # The unit that is written is texts[1], the text whose hash was compared and that the preview shows. It is not
    # computed again from the file: a unit that changed since texts[0] was read is refused and stays as it is.
    moved = (f'{read} changed after this change was computed from it, so the change is not the one that was previewed or printed above. '
             'The unit was not written. Preview it again.')
    copied = f'{unit} is a copy of {copy_of} with the change, and systemd uses it now (nobby show {agent}).'
    if not remount:
        if not unit_file.replace(agent, texts[0], texts[1], UNITS): raise change.Changed(moved + ' Nothing was changed.')
        before = texts[0]
        todo.step('write_unit')
        if not user_set._systemctl('daemon-reload', wait=60):
            unit_file.put_back(agent, before, UNITS, copy_of=copy_of); user_set._systemctl('daemon-reload', wait=60)
            as_was = f'The copy was deleted, and the unit is {copy_of} as before.' if copy_of else 'The unit is as it was.'
            say(); say(f'It was not changed: systemctl daemon-reload failed. {as_was}')
            todo.step('daemon_reload', 'failed', f'systemctl daemon-reload failed. {as_was}')
            return todo.result(1, changed=False)
        todo.step('daemon_reload')
        say(); say(f'The paths of the agent "{agent}" are changed.')
        if copy_of: say(copied)
        if was[service] in ('active', 'activating', 'reloading'): say(f'{service} was not restarted: sudo systemctl restart {service}')
        return todo.result(0, changed=True)

    # The set of mounts changes. The agent is stopped, and nothing is changed until systemd reports
    # that neither it nor its timer is running: stopping a mount stops a unit that requires it.
    def start():
        ok = True
        if restart: ok = user_set._systemctl('start', service)
        if was[timer] == 'active': ok = user_set._systemctl('start', timer) and ok
        return ok
    if was[timer] == 'active': user_set._systemctl('stop', timer)
    if was[service] not in ('inactive', 'failed'): user_set._systemctl('stop', service)
    for what in (service, timer):
        runs = user_set._state(what)
        if runs not in ('inactive', 'failed'):
            start()
            said = f'{what} could not be stopped: systemd ' + (f'reports it as {runs}' if runs else 'did not report whether it is running') + '. Nothing was changed.'
            say(); say(said)
            todo.step('stop', 'failed', said)
            return todo.result(1, changed=False)
    todo.step('stop')
    earlier = {file: _text(file) for file in idmap.of(agent)}
    before = None
    def undo(said, step):
        """Put back the unit and the earlier mount units, and say what was restored and what was not
        (idmap.restore()). The agent is restarted only over mounts that are as they were."""
        missing = []
        if before is not None:
            try: unit_file.put_back(agent, before, UNITS, copy_of=copy_of)
            except OSError as e: missing.append(f'{unit} could not be ' + ('deleted' if copy_of else 'written back') + f': {e.strerror or type(e).__name__}')
        missing += idmap.restore(agent, earlier)
        say(); say(said)
        if not missing:
            again = start()
            say(f'The unit and its mount units are as they were. {"What was running was restarted." if again else f"It could not be restarted: systemctl status {service}"}')
        else:
            say('Not restored:')
            for m in missing: say(f'  {m}')
            say(f'The agent is left stopped, and its timer with it: it is not started over mounts that are not as they were.')
            say(f'What systemd has: systemctl status {service} {" ".join(os.path.basename(f) for f in sorted(set(earlier) | set(idmap.of(agent))))}'.rstrip())
            say(f'The command can be run again once that is fixed.')
        todo.step(step, 'failed', said + (' Not restored: ' + '; '.join(missing) + '. The agent is left stopped.' if missing else ' The unit and its mount units are as they were.'))
        return todo.result(1, changed=bool(missing), not_restored=missing)
    idmap.remove(agent)
    left = [file for file in idmap.of(agent)]
    if left:
        # A mount that is still there keeps its mount point: a new mount started at it would be reported
        # as started while the earlier one is what the agent gets.
        return undo(f'It was not changed: {idmap.said_left(left)}', 'replace_mounts')
    failed, step = None, 'replace_mounts'
    try:
        if mounts:
            failed = idmap.start(idmap.write(agent, mounts, uid, gid), [idmap.where(agent, n) for n in range(1, len(mounts) + 1)], mounts, uid, gid)
        if not failed:
            todo.step('replace_mounts'); step = 'write_unit'
            if not unit_file.replace(agent, texts[0], texts[1], UNITS): failed = (read, 'it changed after this change was computed from it, and was not written')
            else:
                before = texts[0]
                if not user_set._systemctl('daemon-reload', wait=60): failed = ('systemctl daemon-reload', 'it failed')
    except idmap.Refused as e: failed = ('the mount units', str(e))
    except Exception as e:                                  # whatever stopped it, the agent is not left between two sets of mounts
        failed = ('the mount units' if step == 'replace_mounts' else unit, getattr(e, 'strerror', None) or f'{type(e).__name__}: {e}')
    if failed:
        why = failed[1] or 'systemd gave no reason'
        return undo(f'It was not changed: {failed[0]}: {why}.' + (' The filesystem of the path may not support an ID-mapped mount.' if failed[0].endswith('.mount') and 'does not support' not in why else ''), step)
    todo.step('write_unit'); todo.step('daemon_reload')
    started = start()
    say(); say(f'The paths of the agent "{agent}" are changed.')
    if copy_of: say(copied)
    if mounts: say(f'{len(mounts)} mount unit{"" if len(mounts) == 1 else "s"} under {idmap.UNITS} map{"s" if len(mounts) == 1 else ""} {", ".join(path for path, _, _ in mounts)} to {user}. On disk no owner changed.')
    else: say('It has no mount unit now: its user can use each path the unit grants.')
    if not started:
        said = f'It could not be started. See: systemctl status {service}    journalctl -u {service} -n 50'
        say(said); todo.step('start', 'failed', said)
        return todo.result(1, changed=True)
    if restart or was[timer] == 'active': todo.step('start')
    if restart: say(f'{service} was restarted.')
    return todo.result(0, changed=True)


def main(argv, out=None, err=None, stdin=None):
    from . import agent_cli, change
    out, err = out or sys.stdout, err or sys.stderr
    if not argv or argv[0] not in ('add', 'remove'): print(USAGE, file=err); return 2
    words, flags = change.options(argv[1:])
    verb, agent, sure, add, remove = argv[0], None, False, [], []
    while words:
        word = words.pop(0)
        if word == '--yes': sure = True
        elif verb == 'add' and word in ('--ro', '--rw') and words: add.append((word, words.pop(0)))
        elif verb == 'add' and word.startswith(('--ro=', '--rw=')) and len(word) > 5: add.append((word[:4], word[5:]))
        elif not word.startswith('-') and agent is None: agent = word
        elif verb == 'remove' and word.startswith('/'): remove.append(word)
        else: agent = None; break
    if not agent or not agent_cli.NAME.match(agent) or not (add or remove) or not change.valid(flags, sure): print(USAGE, file=err); return 2
    return run(agent, add, remove, sure, out, stdin or sys.stdin, err, flags)
