# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby approvals: it lists the requests agents have filed and records answers.
The rules for what counts are in approval.py; this file reads arguments and prints.

    nobby approvals list [--all]                             requests waiting for an answer (--all: every request)
    nobby approvals show ID                                  one request in full, and its state
    nobby approvals approve ID                               approve it
    nobby approvals deny ID [REASON...]                      deny it
    nobby approvals on AGENT [--yes]                         enable approvals for the agent: its directories, and two grants in its unit (root)
    nobby approvals off AGENT [--yes]                        remove the two grants from its unit (root)

ID is the id from list, or the start of it. Answering needs root or membership of the group
nobby-approvers. Exit status: 0 done, 1 not done, 2 the command line is wrong.
"""
import grp, json, os, pwd, subprocess, sys, time, unicodedata
from . import approval, config, paths, systemd_reload, unit_file, users

USAGE = __doc__.split('\n\n')[1]
GROUP, SERVICE_USER = 'nobby-approvers', 'nobby-agents'
RULES = 'approvals.conf'
SERVICE_CONF = 'approval-service.conf'
STALE = 150        # seconds without a heartbeat before the approval service is reported as not running
HEADER = """# The owner's rules for what agents may do without asking. Not a secret: no values belong here
# that should be hidden. Agents read it; only root writes it.
# An effect or an action with no line is "ask". Words: ask, approve, deny.
#
# [effects]
# spends = deny
#
# [standing]
# scheduler.send-reply = approve
#
# [limits]
# longest = 2d
"""

def _service_uid():
    """The uid of the user of an agent of release 0.8.3 or earlier, or None when this machine has no such user."""
    try: return pwd.getpwnam(SERVICE_USER).pw_uid
    except KeyError: return None

def _user_of(agent):
    """The Unix user an agent files its requests as -> (name, uid or None when there is no such
    user). It is the User= of the agent's unit; an agent with no unit yet, or whose unit names
    no user, is taken to run as the user of release 0.8.3."""
    name = users.of(agent) or SERVICE_USER
    try: return name, pwd.getpwnam(name).pw_uid
    except KeyError: return name, None

def _group():
    """(gid, members) of the approvers group, or None when this machine has no such group."""
    try: g = grp.getgrnam(GROUP); return g.gr_gid, list(g.gr_mem)
    except KeyError: return None

def _approver(name, group):
    """Whether the Unix user `name` is a member of the approvers group, `group` being what
    _group() returned: named in the group's member list, or the group is the user's primary
    group. systemd gives a unit both for its User=."""
    if group is None: return False
    if name in group[1]: return True
    try: return pwd.getpwnam(name).pw_gid == group[0]
    except KeyError: return False

def _owner(path): return os.stat(path).st_uid

def who():
    """The login of the invoking user, also under sudo."""
    return (os.environ.get('SUDO_USER') if os.geteuid() == 0 else None) or pwd.getpwuid(os.getuid()).pw_name

def _span(seconds):
    seconds = int(abs(seconds)); d, h, m = seconds // 86400, seconds % 86400 // 3600, seconds % 3600 // 60
    return f'{d}d {h}h' if d else f'{h}h {m}m' if h else f'{m}m'

def _when(t): return time.strftime('%Y-%m-%d %H:%M', time.localtime(t))

# Bidirectional control characters, which reorder displayed text so that it reads as other text.
_TURNS = '\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c\u2028\u2029'
def _plain(text, lines=False):
    """An agent's text as it can be printed for a person to decide from. The hash covers the
    text; what the person reads has to be that text too. A terminal control character
    (one that moves the cursor, clears a line or hides what follows) or a bidirectional control character
    is printed escaped, as \\x1b or \\u202e, and has no effect. Every other character is left as it
    is. lines: a newline is kept, for the detail."""
    return ''.join(c if (c == '\n' and lines) or c == '\t' or not (unicodedata.category(c) in ('Cc', 'Cs') or c in _TURNS)
                   else c.encode('unicode_escape').decode() for c in str(text))

def _find(id):
    found = [r for r in approval.all_requests() if str(r['id']).startswith(id)]
    if len(id) < 4 or not found: raise approval.Refused(f'no request has an id starting "{id}" (give at least 4 characters)')
    if len(found) > 1: raise approval.Refused(f'"{id}" is the start of {len(found)} ids; give more of it')
    return found[0]

def list_(everything, out):
    now, rows = approval._now(), []
    for r in approval.all_requests():
        s = approval.stands(r)
        if everything or s.pending:
            closes = f'closes in {_span(r["expires_at"] - now)}' if s.pending else s.state + (f' by {s.by}' if s.by else '')
            rows.append((str(r['id'])[:8], r['agent'], r['action'], closes, _plain(r.get('summary', ''))[:70]))
    if not rows: print('nothing is waiting for an answer' if not everything else 'no requests', file=out); return
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    for row in rows: print('  '.join(row[i].ljust(widths[i]) for i in range(4)) + '  ' + row[4], file=out)

def show(req, out):
    s = approval.stands(req)
    word, rule = approval.settle(approval.policy(), req['agent'], req['action'], req['effects'])
    print(f'id       {req["id"]}', file=out)
    print(f'agent    {req["agent"]}', file=out)
    print(f'action   {req["action"]}', file=out)
    print(f'effects  {", ".join(req["effects"])}', file=out)
    print(f'asked    {_when(req.get("asked_at", 0))}', file=out)
    print(f'closes   {_when(req["expires_at"])}', file=out)
    print(f'rules    {word} ({rule})', file=out)
    print(f'stands   {s.state}' + (f' by {s.by}' if s.by else '') + (f' at {_when(s.at)}' if s.at and s.state != 'pending' else '')
          + (f': {s.reason}' if s.reason else ''), file=out)
    print(f'summary  {_plain(req.get("summary", ""))}', file=out)
    if str(req.get('detail') or '').strip():
        print('detail', file=out)
        for line in _plain(req['detail'], lines=True).split('\n'): print('  | ' + line, file=out)

def answer(req, decision, reason, out):
    before = approval.stands(req)
    after = approval.decide(req, decision, who(), reason)
    earlier = f' (replaces the earlier answer: {before.state})' if before.by not in (None, 'policy') and before.state != after.state else ''
    print(f'{req["agent"]} {req["action"]} {str(req["id"])[:8]}: {after.state} by {after.by}{earlier}', file=out)
    if after.state != decision: print(f'note: its state is {after.state}, not {decision}', file=out)
    return after.state == decision

def on(agent, out, sure=False, stdin=None):
    """Create <root>/<agent>/requests (the agent writes, approvers read) and decisions (approvers
    write, everyone reads). The directories above them stay owned by root, so neither can be replaced.
    Create the rules file too when there is none.
    For a packaged unit that lacks a grant, the unit with the grants is written as a copy in the directory nobby
    writes in (docs/design/unit-location.md, decisions 1 and 3): both files are named and a yes is asked for before
    anything is made -> False for an answer that is not yes. sure: --yes."""
    approval._names(agent, 'x', 'x')
    if os.geteuid() != 0: raise approval.NotAllowed('on creates directories owned by root: run it with sudo')
    copy_of = unit_file.packaged(agent)
    if copy_of and status(agent) in ('off', 'partly') and not unit_file.copy_agreed(agent, sure, out, stdin): return False
    # The requests directory is given to the user the agent runs as, and the reload below makes systemd read
    # the unit's files: with a reload pending, systemd is reloaded first, so that the user is the one it reports then.
    try: users.current(agent, reload=True)           # _user_of() below then reads what systemd reports after that reload
    except users.Refused as e: raise approval.Refused(str(e)) from None
    (user, uid), group = _user_of(agent), _group()
    if uid is None: raise approval.Refused(f'this machine has no user {user}, which the unit of {agent} names')
    if group is None: raise approval.Refused(f'this machine has no group {GROUP}; is nobby-agents-harness installed?')
    gid = group[0]
    for path, owner, group, mode in ((paths.approvals(), 0, 0, 0o755), (paths.approvals(agent), 0, 0, 0o755),
                                     (approval.directory(agent, 'requests'), uid, gid, 0o2750),
                                     (approval.directory(agent, 'decisions'), 0, gid, 0o2775)):
        os.makedirs(path, exist_ok=True); os.chown(path, owner, group); os.chmod(path, mode)
    print(f'made {paths.approvals(agent)}', file=out)
    rules = paths.etc(RULES)
    if not os.path.exists(rules):       # the unit's grant names this file, so it has to exist; it is never overwritten
        try:
            with open(rules, 'x') as f: f.write(HEADER)
            os.chmod(rules, 0o644); print(f'created {rules}, with no rules in it: every request is asked', file=out)
        except OSError as e: raise approval.Refused(f'{rules} could not be created ({e.strerror}); is nobby-agents-harness installed?') from None
    wanted = [('--rw', approval.directory(agent, 'requests')), ('--ro', paths.etc(RULES))]
    did = [unit_file.add(agent, option, path) for option, path in wanted]
    if None in did:
        # No unit of that name, or one the harness did not write: it is left alone.
        print('The agent\'s unit needs these two lines among its sandbox grants:', file=out)
        for option, path in wanted: print(f'    {option} {path} \\', file=out)
        return
    if 'added' in did:
        print(f'added to its unit, {unit_file.source(agent)}:', file=out)
        for (option, path), how in zip(wanted, did):
            if how == 'added': print(f'    {option} {path}', file=out)
        loaded = systemd_reload.reload()
        if copy_of: print(unit_file.copy_made(agent, copy_of, loaded=loaded), file=out)
        if not loaded:
            for line in systemd_reload.failed(agent): print(line, file=out)
            return False
        _reread(agent, out)
    else: print(f'its unit, {unit_file.source(agent)}, has the two grants already', file=out)

def _reread(agent, out):
    """After a systemctl daemon-reload that succeeded: restart the agent when it is running, so that
    the change applies to it. For an agent that is not running it applies from its next start."""
    service = f'agent-{agent}.service'
    try:
        running = subprocess.run(['systemctl', 'is-active', '--quiet', service], capture_output=True, timeout=60).returncode == 0
        if running:
            again = subprocess.run(['systemctl', 'restart', service], capture_output=True, timeout=120).returncode == 0
            print('It was restarted.' if again else f'It could not be restarted. See: systemctl status {service}', file=out)
        else: print('It is not running: that applies from its next start.', file=out)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'systemctl could not be run ({type(e).__name__}), so the agent was not restarted: sudo systemctl restart {service}', file=out)

def status(agent, units=None):
    """Whether an agent's unit has the two grants approvals need -> 'on', 'off', 'partly', or
    'not known' for a unit the harness did not write. Never raises."""
    try:
        grants = unit_file.grants(agent, units)
        if grants is None: return 'not known'
        have = [g in grants for g in (('--rw', approval.directory(agent, 'requests')), ('--ro', paths.etc(RULES)))]
    except Exception: return 'not known'
    return 'on' if all(have) else 'off' if not any(have) else 'partly'

def off(agent, out, sure=False, stdin=None):
    """Remove the two grants from the agent's unit. Its directories and what is in them stay: they are
    the record of what it asked and what was answered.
    For a packaged unit that has a grant, as on(): the copy is stated and a yes asked for first -> False for an
    answer that is not yes."""
    approval._names(agent, 'x', 'x')
    if os.geteuid() != 0: raise approval.NotAllowed('off changes the agent\'s unit, which root owns: run it with sudo')
    copy_of = unit_file.packaged(agent)
    if copy_of and status(agent) in ('on', 'partly') and not unit_file.copy_agreed(agent, sure, out, stdin): return False
    wanted = [('--rw', approval.directory(agent, 'requests')), ('--ro', paths.etc(RULES))]
    did = [unit_file.remove(agent, option, path) for option, path in wanted]
    if None in did:
        print('The agent\'s unit is not one this command changes. Remove these two lines from its sandbox grants:', file=out)
        for option, path in wanted: print(f'    {option} {path} \\', file=out)
        return
    if 'removed' in did:
        print(f'removed from its unit, {unit_file.source(agent)}:', file=out)
        for (option, path), how in zip(wanted, did):
            if how == 'removed': print(f'    {option} {path}', file=out)
        loaded = systemd_reload.reload()
        if copy_of: print(unit_file.copy_made(agent, copy_of, loaded=loaded), file=out)
        if not loaded:
            for line in systemd_reload.failed(agent): print(line, file=out)
            return False
        _reread(agent, out)
    else: print(f'its unit, {unit_file.source(agent)}, has neither grant', file=out)
    print(f'Its requests and their answers are retained: {paths.approvals(agent)}', file=out)

def _unit(agent):
    """The text of the agent's unit file, or None when there is none to read."""
    try:
        path = subprocess.run(['systemctl', 'show', '-p', 'FragmentPath', '--value', f'agent-{agent}.service'], capture_output=True, text=True, timeout=10).stdout.strip()
        with open(path) as f: return f.read()
    except (OSError, subprocess.SubprocessError): return None

def check(out):
    wrong = []
    def ok(text): print(f'ok     {text}', file=out)
    def bad(text): wrong.append(text); print(f'WRONG  {text}', file=out)
    root = paths.approvals()
    service, group = _service_uid(), _group()
    if service is None: bad(f'there is no user {SERVICE_USER}')
    if group is None: bad(f'there is no group {GROUP}')
    else: ok(f'group {GROUP}: ' + (', '.join(group[1]) or 'no members; only root can answer'))
    try: approval.policy(); ok(f'the rules in {paths.etc(RULES)} are valid' if os.path.exists(paths.etc(RULES)) else f'no {paths.etc(RULES)}: every request is asked')
    except config.ConfigError as e: bad(str(e))
    if not os.path.isdir(root): bad(f'{root} does not exist'); agents = []
    else: agents = sorted(a for a in os.listdir(root) if os.path.isdir(paths.approvals(a)))
    if os.path.isdir(root) and not agents: ok('no agent is set up to ask yet (nobby approvals on AGENT)')
    try: not_requests, shut = approval.unread(), approval.closed()
    except approval.NotAllowed: not_requests, shut = {}, []
    # Every uid an agent runs as: the user of release 0.8.3, and the User= of every agent unit.
    agent_uids = {service} if service is not None else set()
    for user in users.every():
        try: agent_uids.add(pwd.getpwnam(user).pw_uid if user else None)
        except KeyError: pass
    agent_uids.discard(None)
    for agent in agents:
        before = len(wrong)
        for path in ((root,) if agent == agents[0] else ()) + (paths.approvals(agent), approval.directory(agent, 'decisions')):
            if not os.path.isdir(path): bad(f'{path} does not exist'); continue
            if _owner(path) in agent_uids or os.stat(path).st_mode & 0o002: bad(f'{path} can be written by an agent: it must not be owned by an agent\'s user or be world-writable')
        req, unit = approval.directory(agent, 'requests'), _unit(agent)
        # An agent that was removed has no unit and files no request. Its requests and their answers
        # are retained with the owner they had, so the owner is compared only for an agent that has
        # a unit.
        if not os.path.isdir(req): bad(f'{req} does not exist')
        elif unit is not None and _user_of(agent)[1] is not None and _owner(req) != _user_of(agent)[1]:
            bad(f'{req} is not owned by {_user_of(agent)[0]}, the user of the agent, so the agent cannot ask (sudo nobby approvals on {agent})')
        if unit is not None:
            # The decisions directory is writable by the approvers group. A unit whose User= is a member
            # runs the agent with that group, and then the kernel's file permissions allow the write.
            name = _user_of(agent)[0]
            if _approver(name, group):
                bad(f'{agent}: its unit runs as {name}, a member of the group {GROUP}. File permissions allow that user to write {approval.directory(agent, "decisions")}, '
                    f'and only the read-only mount of the sandbox keeps the agent from answering its own requests (sudo nobby user set {agent}, or sudo gpasswd -d {name} {GROUP})')
            if f'--rw {req}' not in unit: bad(f'{agent}: its unit does not grant --rw {req}, so it cannot ask')
            if os.path.exists(paths.etc(RULES)) and paths.etc(RULES) not in unit:
                bad(f'{agent}: its unit does not grant it {paths.etc(RULES)}, so it sees no rules and a deny meant for it becomes ask')
        if agent in shut: bad(f'{agent}: {req} cannot be listed. Its agent owns it and has made it unreadable, so none of its requests is shown or can be answered')
        if not_requests.get(agent): bad(f'{agent}: {not_requests[agent]} file(s) in {req} are not requests as an agent files them. They are shown to nobody and cannot be answered')
        if len(wrong) == before: ok(f'{agent}: directories in order' + (' and its unit grants them' if unit is not None else f'; there is no unit agent-{agent}.service to check'))
    there = [approval.directory(a, 'decisions') for a in agents if os.path.isdir(approval.directory(a, 'decisions'))]
    if there:
        if all(os.access(p, os.W_OK) for p in there): ok(f'{who()} can answer')
        else: bad(f'{who()} cannot answer: not root and not in {GROUP} (sudo adduser {who()} {GROUP}, then log in again)')
    # The approval service, when the owner has set one up. Without it answers come from here.
    if not os.path.exists(paths.etc(SERVICE_CONF)): ok('the approval service is not set up; answers come from this command')
    else:
        try:
            with open(paths.approval_service('status.json')) as f: status = json.load(f)
        except PermissionError: status = 'hidden'
        except (OSError, ValueError): status = None
        if status == 'hidden': ok(f'the approval service is set up; {who()} may not read its status')
        elif not isinstance(status, dict) or approval._now() - status.get('at', 0) > STALE:
            bad('the approval service is set up but not running (systemctl status nobby-approval-service)')
        elif not status.get('connected'): bad(f'the approval service is running but not connected to {status.get("frontend", "its frontend")}')
        else:
            waiting = sum(1 for r in approval.all_requests() if approval.stands(r).pending)
            if waiting > status.get('shown', 0): bad(f'{waiting - status.get("shown", 0)} waiting request(s) not shown on {status.get("frontend")} yet')
            else: ok(f'the approval service is running and connected to {status.get("frontend")}; {status.get("shown", 0)} request(s) shown')
    print('nothing wrong found' if not wrong else f'{len(wrong)} thing(s) wrong', file=out)
    return not wrong

def main(argv, out=None, err=None, stdin=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv or argv[0] in ('-h', '--help'): return usage()
    cmd, rest = argv[0], argv[1:]
    sure = cmd in ('on', 'off') and '--yes' in rest               # --yes: the question on and off ask for a packaged unit is not asked
    if sure: rest = [w for w in rest if w != '--yes']
    try:
        if cmd == 'list' and rest in ([], ['--all']): list_(bool(rest), out); return 0
        if cmd == 'show' and len(rest) == 1: show(_find(rest[0]), out); return 0
        if cmd == 'approve' and len(rest) == 1: return 0 if answer(_find(rest[0]), 'approved', None, out) else 1
        if cmd == 'deny' and rest: return 0 if answer(_find(rest[0]), 'denied', ' '.join(rest[1:]), out) else 1
        if cmd == 'on' and len(rest) == 1: return 1 if on(rest[0], out, sure, stdin) is False else 0
        if cmd == 'off' and len(rest) == 1: return 1 if off(rest[0], out, sure, stdin) is False else 0
        if cmd == 'check' and not rest: return 0 if check(out) else 1
    except (approval.Refused, approval.NotAllowed, approval.NotSetUp, config.ConfigError) as e:
        print(f'nobby approvals: {e}', file=err); return 1
    return usage()
