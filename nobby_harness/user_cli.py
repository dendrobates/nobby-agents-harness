# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby user: the Unix user each agent runs as
(docs/design/agent-identity.md, "The Unix user of an agent").

    nobby user list                                          every agent's Unix user, and the agents that share one

list prints one line for each user that an agent's unit names, and for each user the harness
created whose agent was removed: the user, its UID, who created it, and its agents. The harness created a user when /etc/sysusers.d has its file; the package
created nobby-agents, the user of every agent of release 0.8.3 or earlier; any other user is
the owner's, and the harness never alters or removes it. The kernel does not separate agents
of one user from each other, so a user with more than one agent is named again below the
table. It changes nothing and needs no root.

Exit status: 0 listed, 2 a wrong command line.
"""
import sys

from . import users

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
    return 0


def main(argv, out=None, err=None, stdin=None):
    out, err = out or sys.stdout, err or sys.stderr
    if argv == ['list']: return listing(out)
    print(USAGE, file=err)
    return 2
