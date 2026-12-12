# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The sandbox grants in an agent's unit, read and changed by the harness's own commands
(docs/design/commands.md).

An agent's policy is in one place, its unit, on the lines of ExecStart that nobby new and
nobby adopt write:

    ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\
        --ro /etc/nobby-agents/mail \\
        --rw /var/lib/nobby-agents/mail \\
        -- /usr/bin/python3 agent.py

A command that turns a feature on for an agent (nobby approvals on, nobby telemetry on) adds a
grant to those lines, and off removes it. The grant goes last, before the command: the
sandbox applies its options in order, so one that narrows a directory comes after the one that
opens it.

A unit is changed only when it has the form the harness writes: one ExecStart that starts the
sandbox, then lines that are each one option, then the line of the command. Anything else is
left alone, and the caller gets None: it then prints the line for the owner to add.
Nothing here calls systemd; the caller runs daemon-reload.
"""
import os

UNITS = '/etc/systemd/system'      # where an agent's unit is


def path(agent, units=None): return os.path.join(units or UNITS, f'agent-{agent}.service')


def _read(agent, units):
    """The unit's lines, and where its grants are: (lines, first grant, the command's line).
    None when there is no such unit or it cannot be parsed as one the harness wrote."""
    try:
        with open(path(agent, units)) as f: lines = f.read().split('\n')
    except OSError: return None
    starts = [i for i, l in enumerate(lines) if l.startswith('ExecStart=')]
    if len(starts) != 1 or not lines[starts[0]].rstrip().endswith('/sandbox \\'): return None
    at = starts[0] + 1
    while at < len(lines) and lines[at].startswith('    --') and not lines[at].startswith('    -- '):
        words = lines[at].split()
        if words[-1] != '\\' or len(words) not in (2, 3): return None
        at += 1
    if at >= len(lines) or not lines[at].startswith('    -- '): return None
    return lines, starts[0] + 1, at


def grants(agent, units=None):
    """The grants of an agent's unit, in order: (option, path), or (option, None) for one that
    takes no path. None when the unit does not have the form the harness writes."""
    got = _read(agent, units)
    if got is None: return None
    lines, first, command = got
    return [(w[0], w[1] if len(w) == 3 else None) for w in (l.split() for l in lines[first:command])]


def _write(agent, units, lines):
    file = path(agent, units)
    tmp = file + '.new'
    with open(tmp, 'w') as f: f.write('\n'.join(lines))
    os.chmod(tmp, os.stat(file).st_mode & 0o777); os.replace(tmp, file)


def add(agent, option, value, units=None):
    """Add one grant, last. -> 'added', 'there' when the unit already has it, None when the unit
    is not one to change (see above); then nothing is written."""
    got = _read(agent, units)
    if got is None or not value or any(c.isspace() or c == '\\' for c in value): return None
    lines, first, command = got
    if (option, value) in grants(agent, units): return 'there'
    lines.insert(command, f'    {option} {value} \\')
    _write(agent, units, lines)
    return 'added'


def state_directory(agent, units=None):
    """Whether the unit has a StateDirectory= line: nobby new and nobby adopt --copy write one,
    and an agent adopted in place has none."""
    try:
        with open(path(agent, units)) as f: return any(l.startswith('StateDirectory=') for l in f)
    except OSError: return False


def set_user(agent, user, group, units=None):
    """Set User= and Group= of the unit -> the text it had before, for put_back(); '' when it has
    both values already; None when the unit is not one to change: it does not have the form
    the harness writes, or it has no User= line or more than one. Then nothing is written.
    A Group= line is added after User= when the unit has none."""
    got = _read(agent, units)
    if got is None: return None
    lines = got[0]
    before = '\n'.join(lines)
    at = [i for i, l in enumerate(lines) if l.startswith('User=')]
    groups = [i for i, l in enumerate(lines) if l.startswith('Group=')]
    if len(at) != 1 or len(groups) > 1: return None
    lines[at[0]] = f'User={user}'
    if groups: lines[groups[0]] = f'Group={group}'
    else: lines.insert(at[0] + 1, f'Group={group}')
    if '\n'.join(lines) == before: return ''
    _write(agent, units, lines)
    return before


def put_back(agent, text, units=None):
    """Write the unit's earlier text again, as set_user() returned it."""
    _write(agent, units, text.split('\n'))


def remove(agent, option, value, units=None):
    """Remove one grant. -> 'removed', 'absent' when the unit has none such, None when the
    unit is not one to change; then nothing is written."""
    got = _read(agent, units)
    if got is None: return None
    lines, first, command = got
    found = [i for i in range(first, command) if lines[i].split()[:2] == [option, value]]
    if not found: return 'absent'
    for i in reversed(found): del lines[i]
    _write(agent, units, lines)
    return 'removed'
