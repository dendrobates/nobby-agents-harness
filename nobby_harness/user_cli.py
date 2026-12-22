# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby user: the Unix user each agent runs as
(docs/design/agent-identity.md, "The Unix user of an agent").

    nobby user list                                          every agent's Unix user, and the agents that share one
    nobby user set AGENT [--user USER] [--yes]               change the user of one agent, after a yes (root)

list prints one line for each user that an agent's unit names, and for each user the harness
created whose agent was removed: the user, its UID, who created it, and its agents. The harness created a user when /etc/sysusers.d has its file; the package
created nobby-agents, the user of every agent of release 0.8.3 or earlier; any other user is
the owner's, and the harness never alters or removes it. The kernel does not separate agents
of one user from each other, so a user with more than one agent is named again below the
table. It changes nothing and needs no root.

set gives an installed agent the user nobby new gives a new one, _nobby-agent-AGENT, or with
--user USER a user that exists. An agent of release 0.8.3 or earlier runs as nobby-agents with
every other such agent; set separates one of them from the rest. It lists what it will change
and asks. It stops the agent and its timer, sets User= and Group= in the unit, gives the
settings directory, a copy made by nobby adopt --copy and the approval requests directory to
the new user or its group, and starts what it stopped. systemd gives the state directory to
the new user when the unit next starts. A path the unit grants with --rw outside the state
directory is listed with its owner and not changed. A shared service the unit grants that
still has the tmpfiles.d line of release 0.8.3 gets the current line, which opens its socket
directory to every user; the service admits a caller by its systemd unit. When a step fails
before the unit is started, everything is put back and what was running is restarted.
--user nobby-agents sets the user of release 0.8.3 again.
For an agent adopted in place, whose code and directories are another user's, set also writes
the mount units that map that user to the agent's and the unit's lines for them, as nobby adopt
does, and --user OWNER, with the owner of the directories, removes them again. It does not
change a unit the harness did not write.

Exit status: 0 done, 1 not done, 2 a wrong command line.
"""
import os, stat, sys

from . import paths, users

USAGE = __doc__.split('\n\n')[1]


def origin(user):
    """Who created a user, for the table."""
    if user is None: return '-'
    if users.created(user): return 'the harness'
    if user == users.SHARED: return 'the package'
    return 'the owner'


def listing(out):
    found, unused = users.every(), users.unused()
    if not found and not unused:
        print('no agent is installed', file=out); return 0
    rows = []
    for user in sorted(found, key=lambda u: (u is None, u or '')):
        if user is None: uid = '0'
        else:
            try: uid = str(users.resolve(user)[0])
            except users.Refused: uid = 'no such user'
        rows.append((user or 'root (the unit names no user)', uid, origin(user), ' '.join(found[user])))
    for user in unused:
        try: uid = str(users.resolve(user)[0])
        except users.Refused: uid = 'no such user'
        rows.append((user, uid, 'the harness', '-'))
    head = ('USER', 'UID', 'CREATED BY', 'AGENTS')
    wide = [max(len(r[i]) for r in rows + [head]) for i in range(3)]
    for r in [head] + rows:
        print('  '.join(c.ljust(w) for c, w in zip(r, wide)) + '  ' + r[3], file=out)
    shared = [(u, a) for u, a in sorted((u or 'root', a) for u, a in found.items()) if len(a) > 1]
    if shared:
        print(file=out)
        for user, agents in shared:
            print(f'{user} runs {len(agents)} agents. The kernel does not separate them from each other: '
                  f'each can read the others\' files and signal their processes.', file=out)
    if unused:
        print(file=out)
        print(f'{", ".join(unused)}: no agent runs as {"it" if len(unused) == 1 else "them"}. The harness never deletes a user, so that its UID is not given to', file=out)
        print('another user. A new agent of the same name gets the user again.', file=out)
    missing = [u for u in found if u is not None and not users.exists(u)]
    for user in sorted(missing):
        print(f'There is no user {user}: the unit{"s" if len(found[user]) > 1 else ""} of {", ".join(found[user])} cannot start.', file=out)
    every = sorted(a for agents in found.values() for a in agents)
    who = users.identities(every)
    other = [users.differs(a, who[a]) for a in every if users.differs(a, who[a])]
    if other:
        print(file=out)
        for line in other: print(line[0].upper() + line[1:] + '.', file=out)
    if every and users._asks_systemd(None) and all(w.source == 'unit_files' for w in who.values()):
        print(file=out)
        print('systemd gave no answer, so each user is the one the unit files name. A drop-in outside agent-NAME.service.d is not read then.', file=out)
    return 0


def agent_cli_name(agent):
    from . import agent_cli
    return agent_cli.NAME.match(agent)


def check(out):
    """What nobby check reports of the agents' users -> whether nothing is wrong. Several agents
    in one user is a valid setup and is printed as a note: it is what release 0.8.3 installed,
    and the owner may choose it with --user."""
    wrong = []
    def ok(text): print(f'ok     {text}', file=out)
    def note(text): print(f'note   {text}', file=out)
    def bad(text): wrong.append(text); print(f'WRONG  {text}', file=out)
    found = users.every()
    if not found: ok('no agent is installed')
    every = sorted(a for agents in found.values() for a in agents)
    for a, who in users.identities(every).items():
        if users.differs(a, who): note(users.differs(a, who) + ('. nobby user set refuses this agent while a drop-in sets its user' if who.set_in else ''))
    for user, agents in sorted(found.items(), key=lambda item: (item[0] is None, item[0] or '')):
        if user is None: bad(f'the unit of {", ".join(agents)} names no user, so systemd runs it as root'); continue
        if not users.exists(user): bad(f'there is no user {user}: the unit{"s" if len(agents) > 1 else ""} of {", ".join(agents)} cannot start'); continue
        if len(agents) > 1:
            note(f'{user} runs {len(agents)} agents ({", ".join(agents)}). The kernel does not separate them from each other. '
                 f'To give one a user of its own: sudo nobby user set AGENT')
    # A state directory other users can enter, under a state root other users can pass.
    try: passable = stat.S_IMODE(os.stat(paths.STATE).st_mode) & 0o001
    except OSError: passable = 0
    for agents in found.values():
        for agent in agents:
            try: mode = stat.S_IMODE(os.stat(paths.state(agent)).st_mode)
            except OSError: continue
            if passable and mode & 0o007: bad(f'{paths.state(agent)} is mode {mode:04o}: every user of this machine can enter it. It is set to 0750 when its unit next starts')
    if found and not wrong: ok(f'{sum(len(a) for a in found.values())} agent(s), {len(found)} user(s); each unit names a user this machine has')
    print('nothing wrong found' if not wrong else f'{len(wrong)} thing(s) wrong', file=out)
    return not wrong


def main(argv, out=None, err=None, stdin=None):
    out, err = out or sys.stdout, err or sys.stderr
    if argv == ['list']: return listing(out)
    if argv == ['check']: return 0 if check(out) else 1
    if argv and argv[0] == 'set':
        from . import user_set
        words, agent, user, sure = list(argv[1:]), None, None, False
        while words:
            word = words.pop(0)
            if word == '--yes': sure = True
            elif word == '--user' and words and user is None: user = words.pop(0)
            elif word.startswith('--user=') and user is None: user = word[len('--user='):]
            elif not word.startswith('-') and agent is None: agent = word
            else: agent = None; break
        if not agent or user == '' or not agent_cli_name(agent): print(USAGE, file=err); return 2
        try: return user_set.run(agent, user, sure, out, stdin or sys.stdin)
        except user_set.Refused as e: print(f'nobby: {e}', file=err); return 1
    print(USAGE, file=err)
    return 2
