# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What the harness knows about agents other people make: for each, how its own client is given
the key proxy's address and a token in place of the key (nobby keys grant, nobby adopt
--keys). One file each, named for the agent. An agent that is not here is given its address and
token by hand (nobby keys grant).

A file has:
    SUMMARY                      the agent's name, as its makers write it
    cli(command) -> [words]      the agent's own command line program, worked out from the command
                                 that starts the agent; None when it cannot be
    steps(address, provider)     what to run with that program, in order: (words, input, may fail).
                                 "{token}" in a word or in the input stands for the token.
    wrong(address, provider)     a sentence when this agent cannot use that address; '' otherwise

And, for an agent whose network is limited (nobby network limit, nobby adopt), when it
needs them:
    network(way) -> steps        what to run, as above, so that a part of the agent that does not go by
                                 the proxy variables goes through the egress proxy; way None: what takes that back
    RESOLVER = True              it looks names up itself, so its unit lets it reach the name service
"""
import importlib, os, pkgutil

def names():
    return sorted(m.name.replace('_', '-') for m in pkgutil.iter_modules(__path__))

def recipe(kind):
    """The file of one agent, by its name. KeyError when there is none."""
    if kind not in names(): raise KeyError(kind)
    return importlib.import_module(f'{__name__}.{kind.replace("-", "_")}')


UNITS = '/etc/systemd/system'      # where an agent's unit is
KIND = 'Environment=NOBBY_AGENT_KIND='

def kind_of(agent, units=None):
    """The kind of an agent, as its unit says it (docs/design/commands.md): the line
    Environment=NOBBY_AGENT_KIND=KIND, which nobby adopt --kind writes. '' when the unit has no
    such line, when there is no such unit, and when the kind is one the harness does not know."""
    try:
        with open(os.path.join(units or UNITS, f'agent-{agent}.service')) as f:
            found = [line.strip()[len(KIND):] for line in f if line.strip().startswith(KIND)]
    except OSError: return ''
    return found[-1] if found and found[-1] in names() else ''

def remember(agent, kind, units=None, reload=None):
    """Write the kind into the unit of an agent that was adopted before the kind was kept there,
    under the line that names the agent. True when the unit now says it; False when there is no
    unit, or none with that line, and then nothing is changed. reload: called once the line is
    written, to have systemd read the unit again; a caller that does that itself gives none.
    The agent sees the variable from its next start."""
    path = os.path.join(units or UNITS, f'agent-{agent}.service')
    try:
        with open(path) as f: lines = f.read().split('\n')
    except OSError: return False
    if any(l.strip() == KIND + kind for l in lines): return True
    lines = [l for l in lines if not l.strip().startswith(KIND)]
    at = [i for i, l in enumerate(lines) if l.strip() == f'Environment=NOBBY_AGENT={agent}']
    if not at: return False
    lines.insert(at[0] + 1, KIND + kind)
    tmp = path + '.new'
    with open(tmp, 'w') as f: f.write('\n'.join(lines))
    os.chmod(tmp, os.stat(path).st_mode & 0o777); os.replace(tmp, path)
    if reload: reload()
    return True
