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
"""
import os, time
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

def restarts(agent, names, state):
    """Of those services, the units stop_serving() restarts: the unit is active and has the agent's directory."""
    return [service_cli.unit(n) for n in names if os.path.lexists(paths.service('run', n, agent)) and state(service_cli.unit(n)) == 'active']

def stop_serving(agent, names, state, systemctl, wait=None, sleep=time.sleep, clock=time.monotonic):
    """End the agent's socket at each of the shared services `names`
    -> (the units restarted, the units not active after their restart, the paths that still exist).
    state(unit) is the unit's ActiveState and systemctl(*argv) asks systemd; both are the caller's.
    A service with no directory for the agent serves it nowhere: nothing is done. An active unit is restarted
    with try-restart: at its start service.serve() unlinks the socket and removes the directory of every agent
    its section no longer names, so the name is taken out of services.conf before this is called. The path is
    then awaited for `wait` seconds, WAIT when not given. For a unit that is not active, before or after the restart, no process
    listens there, and the socket and the directory are removed here. What decides is whether the path
    exists, never the exit status of systemctl."""
    restarted, inactive, left = [], [], []
    for name in names:
        path, unit = paths.service('run', name, agent), service_cli.unit(name)
        if not os.path.lexists(path): continue
        if state(unit) == 'active':
            systemctl('try-restart', unit)
            restarted.append(unit)
            end = clock() + (WAIT if wait is None else wait)
            while os.path.lexists(path) and clock() < end: sleep(0.2)
            if state(unit) == 'active':
                if os.path.lexists(path): left.append(path)
                continue
            inactive.append(unit)
        for remove, what in ((os.unlink, os.path.join(path, service.SOCKET)), (os.rmdir, path)):
            try: remove(what)
            except OSError: pass
        if os.path.lexists(path): left.append(path)
    return restarted, inactive, left
