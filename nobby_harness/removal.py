# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What names an agent outside its own unit, and how that is ended (docs/design/agent-removal.md).

An agent's unit is not the only place that gives it something. The owner's files name it:

    /etc/nobby-agents/services.conf     [SERVICE] agents = ... AGENT ...     service.served()
    /etc/nobby-agents/approvals.conf    [standing] AGENT.ACTION = WORD       approval.settle()

and a shared service that served it has /run/nobby-agents-harness/services/SERVICE/AGENT/socket.
`nobby remove` takes the name out of both files and ends the socket, so that an agent created
later with the same name starts with none of it.

services() and standing() read a file and compute its new text; they write nothing, so a
preview can state the text and its hash. config.rewrite() puts the text in place.
stop_serving() ends the sockets.

The agent's approval requests and decisions, /var/lib/nobby-agents-harness/approvals/AGENT, are
read by approval.ask() to answer a request with the same action and key, so they are authority
too. retire() moves them to /var/lib/nobby-agents-harness/approvals-removed/AGENT.TIME, which no
command and no library function reads; `nobby remove --purge` deletes them instead.
"""
import os, stat, time
from . import approval, config, paths, service, service_cli

WAIT = 30                      # seconds a restarted shared service has to remove the agent's socket directory

def _text(path):
    """The file's text; None when there is no such file. PermissionError is the caller's to report."""
    try:
        with open(path) as f: return f.read()
    except FileNotFoundError: return None

def services(agent):
    """services.conf and the agent -> (path, the text, the text without the agent, the sections that name it).
    The two texts are None when there is no file. A section left with no agent has no heading in the new text.
    Raises config.ConfigError for a file that does not parse, PermissionError for one this user cannot read."""
    path = paths.etc(service.OWNERS + '.conf'); was = _text(path)
    if was is None: return path, None, None, []
    names = [s for s, keys in config.parse(was, path).items() if agent in keys.get('agents', '').split()]
    return path, was, config.without(was, path, words=[(s, 'agents', agent) for s in names], empty=True), names

def standing(agent):
    """approvals.conf and the agent -> (path, the text, the text without its lines of [standing], their keys).
    Every line AGENT.ACTION = WORD goes, whatever WORD is: a line that denies is a rule about this agent too.
    Raises as services() does."""
    path = paths.etc(approval.SETTINGS + '.conf'); was = _text(path)
    if was is None: return path, None, None, []
    keys = [k for k in config.parse(was, path).get('standing', {}) if k.startswith(agent + '.')]
    return path, was, config.without(was, path, lines=[('standing', k) for k in keys]), keys

def sockets(agent):
    """The shared services that have a socket directory for the agent, sorted: each has, or had when it last
    ran, a socket the agent connects to. It finds a service whose section an interrupted removal took the name
    from and did not restart."""
    root = paths.service('run')
    try: names = os.listdir(root)
    except OSError: return []
    return sorted(n for n in names if os.path.lexists(os.path.join(root, n, agent)))

def names(agent):
    """What names the agent outside its unit -> a phrase for each; [] when nothing does. `nobby new` and
    `nobby adopt` refuse a name that has any: an agent made with it would be served by the shared services,
    decided by the rules and answered from the decisions of another agent. Key proxy tokens are not here: the
    proxy identifies an agent by the token, which an agent made later does not hold. A file this user cannot
    read is passed over. Raises config.ConfigError for a file that does not parse."""
    found = []
    for read, phrase in ((services, lambda path, got: f'{", ".join(f"[{s}]" for s in got)} of {path}'),
                         (standing, lambda path, got: f'{", ".join(got)} in [standing] of {path}')):
        try: path, _, _, got = read(agent)
        except PermissionError: continue
        if got: found.append(phrase(path, got))
    if records(agent): found.append(f'the approval records in {records(agent)}')
    found += [f'the socket directory {paths.service("run", s, agent)}' for s in sockets(agent)]
    return found

def restarts(agent, names, state):
    """Of those services, the units stop_serving() restarts: the unit is active and has the agent's directory."""
    return [service_cli.unit(n) for n in names if os.path.lexists(paths.service('run', n, agent)) and state(service_cli.unit(n)) == 'active']

SETTLED = ('active', 'inactive', 'failed')      # the states in which it is known whether a process of the unit serves: one does, or none does


def settled(unit, state, end, sleep, clock):
    """The unit's ActiveState once it is one of SETTLED -> that state. When `end` passes first: the state it had
    last, such as activating, deactivating or reloading, or None when systemd gave no answer."""
    while True:
        now = state(unit)
        if now in SETTLED or clock() >= end: return now
        sleep(0.2)


def stop_serving(agent, names, state, systemctl, planned, wait=None, sleep=time.sleep, clock=time.monotonic):
    """End the agent's socket at each of the shared services `names`
    -> (the units restarted, the units not active after their restart, the paths that still exist,
        (unit, state, path) for each unit whose state did not settle,
        (unit, path) for each unit that is active and whose restart is not in `planned`).
    planned: the units restarts() gave when the removal was shown to the owner, or hashed for --expect. A restart
    ends a call of another agent that is in progress at that service, and the list shown says which services
    that is. A unit that is active now and is not in the list is not restarted: it was not active then. Its
    process may have started after services.conf was rewritten, and then it removes the agent's directory
    itself: the path is awaited. When the path is still there, nothing of it is removed, and the unit is returned
    in the fifth list. Through commit 959a5a2 it was restarted, and the
    result reported the list of the plan.
    state(unit) is the unit's ActiveState and systemctl(*argv) asks systemd; both are the caller's.
    A service with no directory for the agent serves it nowhere: nothing is done. Else, by the unit's state:

      active               restarted with try-restart: at its start service.serve() unlinks the socket and removes the
                           directory of every agent its section no longer names, so the name is taken out of
                           services.conf before this is called. The path is then awaited.
      inactive, failed     no process listens there: the socket and the directory are removed here.
      any other, or none   it is not known whether a process of the unit serves the agent: one that is starting,
                           stopping or reloading may. The state is awaited; when it does not become one of the
                           three, nothing is removed and the unit is returned in the fourth list.

    The same holds after the restart. Each wait is `wait` seconds, WAIT when not given. What decides that a socket
    is gone is whether the path exists, never the exit status of systemctl. Through commit 224d714 every state
    other than active was taken as "no process listens there"."""
    restarted, inactive, left, unknown, unplanned = [], [], [], [], []
    limit = WAIT if wait is None else wait
    for name in names:
        path, unit = paths.service('run', name, agent), service_cli.unit(name)
        if not os.path.lexists(path): continue
        now = settled(unit, state, clock() + limit, sleep, clock)
        if now == 'active' and unit not in planned:
            # It became active after the plan. A process that read services.conf after the name was taken out removes
            # the agent's directory itself as it starts, a moment after systemd reports the unit active (Type=simple).
            end = clock() + limit
            while os.path.lexists(path) and clock() < end: sleep(0.2)
            if os.path.lexists(path): unplanned.append((unit, path))
            continue
        if now == 'active':
            systemctl('try-restart', unit)
            restarted.append(unit)
            end = clock() + limit
            while os.path.lexists(path) and clock() < end: sleep(0.2)
            now = settled(unit, state, clock() + limit, sleep, clock)
            if now == 'active':
                if os.path.lexists(path): left.append(path)
                continue
            if now in SETTLED: inactive.append(unit)
        if now not in SETTLED:
            unknown.append((unit, now, path)); continue
        for remove, what in ((os.unlink, os.path.join(path, service.SOCKET)), (os.rmdir, path)):
            try: remove(what)
            except OSError: pass
        if os.path.lexists(path): left.append(path)
    return restarted, inactive, left, unknown, unplanned


def not_planned(unplanned):
    """The sentence for units that are active and whose restart was not in the plan (the fifth list of stop_serving())."""
    return ' '.join(f'{unit} is active now and was not when this removal was shown, so its restart, which ends a call of another agent in progress there, '
                    f'was not in what was confirmed. It was not restarted, and the socket there was not removed: {path}.' for unit, path in unplanned)


def not_settled(unknown):
    """The sentence for units whose state did not settle (the fourth list of stop_serving())."""
    return ' '.join(f'{unit} is {"in a state systemd did not report" if now is None else now}, so it is not known whether a process of it serves the agent. '
                    f'Its socket there was not removed: {path}.' for unit, now, path in unknown)


def records(agent):
    """The directory of the agent's approval requests and decisions; None when there is none."""
    path = paths.approvals(agent)
    return path if os.path.lexists(path) else None

def retired_root():
    """Where retired approval records are: approvals-removed beside the approvals directory, so that a move is a
    rename() on one filesystem. Root owns it, mode 0700."""
    return paths.approvals() + '-removed'

def retirable(agent):
    """Why the agent's approval records cannot be retired -> a sentence with no period; None when they can be, or
    there are none. Asked before the agent is stopped, so that nothing is changed when they cannot."""
    source, root = records(agent), retired_root()
    if source is None: return None
    try:
        here = os.lstat(source)
        if not stat.S_ISDIR(here.st_mode): return f'{source} is not a directory, so the approval records of the agent cannot be retired'
        if os.path.lexists(root):
            there = os.lstat(root)
            if not stat.S_ISDIR(there.st_mode): return f'{root} is not a directory, so the approval records of the agent cannot be retired there'
        else: there = os.stat(os.path.dirname(root))
        if there.st_dev != here.st_dev: return f'{root} is on another filesystem than {source}, so the approval records cannot be moved there with rename()'
        if not os.access(root if os.path.lexists(root) else os.path.dirname(root), os.W_OK) or not os.access(os.path.dirname(source), os.W_OK):
            return f'retiring the approval records writes in {os.path.dirname(root)}. Run it as root'
    except OSError as e: return f'{e.filename}: {e.strerror}, so the approval records of the agent cannot be retired'
    return None

def retire(agent, now=None):
    """Move the agent's approval records to the retired location -> its path. Raises OSError.
    The location is retired_root()/AGENT.YYYYMMDDTHHMMSSZ, the UTC time; it is created with mkdir, and when that name
    exists -2, -3 and so on are appended, so a directory that exists is never written into. Every entry of the
    agent's directory, `requests` and `decisions`, is moved with rename(): nothing is copied, no link is followed,
    and contents, owners and modes stay. The agent's directory, then empty, is removed. When a rename() fails, what
    was moved stays moved and what was not stays where it was."""
    source, root = paths.approvals(agent), retired_root()
    if os.path.islink(source): raise NotADirectoryError(20, 'Not a directory', source)
    try: os.mkdir(root, 0o700)
    except FileExistsError: pass
    base, n = os.path.join(root, f'{agent}.{time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))}'), 1
    while True:
        to = base if n == 1 else f'{base}-{n}'
        try: os.mkdir(to, 0o700); break
        except FileExistsError: n += 1
    for entry in sorted(os.listdir(source)): os.rename(os.path.join(source, entry), os.path.join(to, entry))
    os.rmdir(source)
    return to

def check(out, agents, code, group=None):
    """nobby check: what names no agent, and code that other users read -> 0. Every line is a note or ok; none
    counts in the exit status, and an upgrade changes none of what is noted (docs/design/agent-removal.md).
    agents: the names that have an agent unit. code: the directory of the code directories `nobby new` and
    `nobby adopt --copy` create. group(agent): the group of the agent's user, or None when it is not known."""
    def say(kind, text): print(f'{kind:<6} {text}', file=out)
    noted, agents = False, set(agents)
    def clears(name): return f'An agent made with that name would be given it. To remove it:  sudo nobby remove {name}'
    for read, what in ((lambda: {(s, a) for s, keys in config.parse(*_file(service.OWNERS)).items() for a in keys.get('agents', '').split()},
                        lambda found: f'[{found[0]}] of {paths.etc(service.OWNERS + ".conf")} names "{found[1]}", and there is no agent of that name. {clears(found[1])}'),
                       (lambda: {(k, k.split('.')[0]) for k in config.parse(*_file(approval.SETTINGS)).get('standing', {})},
                        lambda found: f'the line {found[0]} of [standing] in {paths.etc(approval.SETTINGS + ".conf")} is a rule for "{found[1]}", and there is no agent of that name. {clears(found[1])}')):
        try: found = sorted(f for f in read() if f[1] not in agents)
        except PermissionError as e: say('note', f'{e.filename} is not readable by this user, so whether it names an agent that is not there is not checked. sudo nobby check reads it'); noted = True; continue
        except config.ConfigError: continue                # a file that does not parse: the check of its own feature reports it
        for f in found: say('note', what(f)); noted = True
    try: kept = sorted(n for n in os.listdir(paths.approvals()) if n not in agents and os.path.isdir(paths.approvals(n)))
    except OSError: kept = []
    for n in kept: say('note', f'{paths.approvals(n)} has the approval requests and decisions of "{n}", and there is no agent of that name. {clears(n)}'); noted = True
    try: made = sorted(n for n in os.listdir(code) if n in agents)
    except OSError: made = []
    for n in made:
        path = os.path.join(code, n)
        try: mode = stat.S_IMODE(os.lstat(path).st_mode)
        except OSError: continue
        if not mode & 0o007: continue
        g = group(n) if group else None
        say('note', f'{path}, the code of the agent "{n}", has mode {mode:04o}: every user of this machine reads it, other agents among them. Since release 0.8.7 nobby new '
                    f'creates it with mode 0750 and the group of the agent\'s user.' + (f' To set that:  sudo chgrp -R {g} {path} && sudo chmod -R o= {path}' if g else ''))
        noted = True
    if not noted: say('ok', 'no shared service, rule of [standing] or approval record names an agent that is not there, and no agent\'s code is readable by other users')
    return 0

def _file(name):
    """(the text, the path) of one of the owner's settings files, for config.parse(); an empty text when there is none."""
    path = paths.etc(name + '.conf')
    return _text(path) or '', path
