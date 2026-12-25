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
import glob, os, subprocess, sys

UNITS = '/etc/systemd/system'      # where nobby writes an agent's unit, and the first directory systemd reads one from
# Where systemd reads a unit file, the first directory that has it deciding (systemd.unit(5)). nobby reads an
# agent's unit from these and writes in UNITS only: a file under /usr/lib/systemd/system is a package's
# (docs/design/unit-location.md).
UNIT_DIRS = (UNITS, '/run/systemd/system', '/usr/lib/systemd/system')

# The comments above the lines of an agent adopted in place whose directories are another user's
# (nobby_harness/idmap.py). nobby adopt writes them, and nobby user set finds its own lines by them.
MAPPED_UNIT = ['# Its directories are another user\'s. Each is mounted with that user mapped to the agent\'s',
               '# (nobby_harness/idmap.py); systemd starts those mounts before this unit.']
MAPPED_SERVICE = ['# Each mount is bound over the path it maps, so that the agent owns the path inside this unit',
                  '# and nothing changes owner on disk.']


def dirs(units=None):
    """The directories an agent's unit is read from, in systemd's order. units: None or UNITS, which is
    an installed machine: UNIT_DIRS. A tuple or a list: those. Any other directory: it alone."""
    if units is None: units = UNITS
    if isinstance(units, (tuple, list)): return tuple(units)
    return UNIT_DIRS if units == UNIT_DIRS[0] else (units,)


def path(agent, units=None):
    """Where nobby writes the unit of an agent: in the first directory. The file may not exist."""
    return os.path.join(dirs(units)[0], f'agent-{agent}.service')


def find(agent, units=None):
    """The unit file of an agent that systemd uses: the one in the first directory that has it. None when no
    directory has one. A masked unit, a symbolic link to /dev/null, is found as the link."""
    for d in dirs(units):
        file = os.path.join(d, f'agent-{agent}.service')
        if os.path.lexists(file): return file
    return None


def source(agent, units=None):
    """The file to read an agent's unit from: find(), or path() when there is none, so that opening it fails
    with the name of the file nobby would write."""
    return find(agent, units) or path(agent, units)


def packaged(agent, units=None):
    """The unit file of an agent when it is in no directory nobby writes in, else None. Such a file is a
    package's, or under /run a generator's: nobby changes and deletes none."""
    file = find(agent, units)
    return file if file is not None and os.path.dirname(file) != dirs(units)[0] else None


# systemd's search path for system units, in its order (systemd.unit(5), "System Unit Search Path"), for a machine
# where systemd-analyze does not give it. nobby reads an agent's unit from UNIT_DIRS only; this longer list is for
# the one question others() answers.
SEARCH = ('/etc/systemd/system.control', '/run/systemd/system.control', '/run/systemd/transient', '/run/systemd/generator.early',
          '/etc/systemd/system', '/etc/systemd/system.attached', '/run/systemd/system', '/run/systemd/system.attached',
          '/run/systemd/generator', '/usr/local/lib/systemd/system', '/usr/lib/systemd/system', '/run/systemd/generator.late')
_searched = None

def _unit_paths():
    """What systemd-analyze unit-paths prints -> the directories, or None when it cannot be run or prints none."""
    try: r = subprocess.run(['systemd-analyze', 'unit-paths'], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError): return None
    found = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith('/')]
    return found if r.returncode == 0 and found else None

def search_path():
    """Every directory systemd reads a system unit from on this machine: its own answer, else SEARCH. Read once."""
    global _searched
    if _searched is None: _searched = tuple(_unit_paths() or SEARCH)
    return _searched


def others(agent, units=None):
    """The unit files agent-AGENT.service and agent-AGENT.timer outside the directory nobby writes in, for an agent
    whose unit is in that directory; else []. Deleting the agent's unit would leave these for systemd to use
    (docs/design/unit-location.md, "A unit of the same name elsewhere"). Nothing is concluded about who wrote
    them. On an installed machine every directory of search_path() is read; in a test, the directories given."""
    where = dirs(units)
    own = find(agent, units)
    if own is None or os.path.dirname(own) != where[0]: return []
    if where == UNIT_DIRS: where = search_path()
    seen, found = {os.path.realpath(dirs(units)[0])}, []
    for d in where:
        real = os.path.realpath(d)
        if real in seen: continue                     # /lib/systemd/system is /usr/lib/systemd/system on Ubuntu: one directory
        seen.add(real)
        found += [f for f in (os.path.join(d, f'agent-{agent}.{kind}') for kind in ('service', 'timer')) if os.path.lexists(f)]
    return found


def absent(agent, units=None):
    """What an error says of an agent with no unit: the file, or the directories that were read."""
    where = dirs(units)
    if len(where) == 1: return f'no {path(agent, units)}'
    return f'no agent-{agent}.service in {", ".join(where[:-1])} or {where[-1]}'


def names(units=None):
    """The name of every agent that has a unit file in one of the directories, in order. OSError when the
    first directory cannot be listed, or another exists and cannot be listed."""
    found = set()
    for n, d in enumerate(dirs(units)):
        try: files = os.listdir(d)
        except FileNotFoundError:
            if n == 0: raise
            continue
        found |= {f[len('agent-'):-len('.service')] for f in files if f.startswith('agent-') and f.endswith('.service')}
    return sorted(found)


def dropins(agent, units=None):
    """The drop-in files of agent-AGENT.service.d in every directory, in the order systemd applies them: by file
    name, and of two with one name the file of the earlier directory."""
    by = {}
    for d in reversed(dirs(units)):
        for file in glob.glob(os.path.join(d, f'agent-{agent}.service.d', '*.conf')): by[os.path.basename(file)] = file
    return [by[n] for n in sorted(by)]


# The characters of a path that no command writes into a unit, each with the name a refusal gives it. In ExecStart=
# systemd expands % and $, ends an argument at whitespace, and reads a quotation mark and a backslash as quoting; a
# backslash at the end of a line continues the line (systemd.service(5), "Command lines"; systemd.unit(5), "Specifiers").
NOT_WRITTEN = {'%': 'a percent sign (%)', '$': 'a dollar sign ($)', '\\': 'a backslash (\\)', '"': 'a double quotation mark (")', "'": 'a single quotation mark (\')',
               ' ': 'a space', '\t': 'a tab', '\n': 'a line feed', '\r': 'a carriage return'}

def refuses(path, mapped=False):
    """Why a path is not written into a unit -> the reason, with no period, which names the first such character and
    the path; None for a path that is written. Refused: a character of NOT_WRITTEN, any other whitespace or control
    character, and a byte that is not UTF-8 (a surrogate in the string, which cannot be written to the file).
    mapped: the path gets an ID-mapped mount (nobby_harness/idmap.py), so it is written into BindPaths=, where a
    colon separates the source from the destination: a colon is refused too. In ExecStart= a colon is not interpreted.
    Every command that writes a path into an agent's unit or a mount unit asks this, the preview as the apply, so
    both give one reason. A path that a unit on disk has already is not examined."""
    for c in path:
        what = NOT_WRITTEN.get(c)
        if what is None and (c.isspace() or ord(c) < 32 or 127 <= ord(c) < 160): what = f'the {"whitespace" if c.isspace() else "control"} character U+{ord(c):04X}'
        if what is None and 0xD800 <= ord(c) <= 0xDFFF: what = 'a byte that is not UTF-8'
        if what is None and not (c == ':' and mapped): continue
        shown = ''.join(ch if ch.isprintable() else ch.encode('unicode_escape').decode('ascii') for ch in path)
        if what is None: return f'{shown} has a colon (:) in its name and needs an ID-mapped mount, and nobby does not write such a path into a mount unit'
        return f'{shown} has {what} in its name, which nobby does not write into a unit'
    return None


def _read(agent, units):
    """The unit's lines, and where its grants are: (lines, first grant, the command's line).
    None when there is no such unit or it cannot be parsed as one the harness wrote."""
    try:
        with open(source(agent, units)) as f: lines = f.read().split('\n')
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
    """Write the lines as the unit of an agent, in the directory nobby writes in, with the mode of the file systemd uses
    for it now. For a packaged unit that file is in another directory: the file written is then a copy of it with the
    change made, the first file of its name in the directory nobby writes in, and systemd uses it from its next reload
    (docs/design/unit-location.md, decision 1). The copy and the change are one file written under another name and
    renamed: there is no moment at which the directory has the copy without the change."""
    file = path(agent, units)
    tmp = file + '.new'
    mode = os.stat(source(agent, units)).st_mode & 0o777
    with open(tmp, 'w') as f: f.write('\n'.join(lines))
    os.chmod(tmp, mode); os.replace(tmp, file)


def add(agent, option, value, units=None):
    """Add one grant, last. -> 'added', 'there' when the unit already has it, None when the unit
    is not one to change (see above) or the value is one refuses() names; then nothing is written.
    For a packaged unit the unit with the grant is written in the directory nobby writes in (_write()): a caller
    states that and has a yes first (copy_agreed())."""
    got = _read(agent, units)
    if got is None or not value or refuses(value): return None
    lines, first, command = got
    if (option, value) in grants(agent, units): return 'there'
    lines.insert(command, f'    {option} {value} \\')
    _write(agent, units, lines)
    return 'added'


def state_directory(agent, units=None):
    """Whether the unit has a StateDirectory= line: nobby new and nobby adopt --copy write one,
    and an agent adopted in place has none."""
    try:
        with open(source(agent, units)) as f: return any(l.startswith('StateDirectory=') for l in f)
    except OSError: return False


def _without_mapped(lines, root):
    """The lines without those the harness wrote for ID-mapped mounts under `root`: the two
    comments, RequiresMountsFor= and BindPaths= that name a mount there, the TemporaryFileSystem=
    lines between the comment and that BindPaths=, and Environment=HOME= directly after it.
    A line of those kinds that the owner wrote elsewhere in the unit is kept."""
    out, i, mine = [], 0, root.rstrip('/') + '/'
    while i < len(lines):
        if lines[i:i + 2] == MAPPED_UNIT:
            i += 2
            if i < len(lines) and lines[i].startswith('RequiresMountsFor=') and mine in lines[i]: i += 1
            continue
        if lines[i:i + 2] == MAPPED_SERVICE:
            j = i + 2
            while j < len(lines) and lines[j].startswith('TemporaryFileSystem='): j += 1
            if j < len(lines) and lines[j].startswith('BindPaths=') and mine in lines[j]:
                j += 1
                if j < len(lines) and lines[j].startswith('Environment=HOME='): j += 1
                i = j; continue
        if (lines[i].startswith('RequiresMountsFor=') or lines[i].startswith('BindPaths=')) and mine in lines[i]:
            i += 1; continue
        out.append(lines[i]); i += 1
    return out


def set_user(agent, user, group, units=None, mapped=None, root=None):
    """Set User= and Group= of the unit -> the text it had before, for put_back(); '' when it has
    both values already; None when the unit is not one to change: it does not have the form
    the harness writes, or it has no User= line or more than one. Then nothing is written.
    A Group= line is added after User= when the unit has none.
    mapped: ([Unit] lines, [Service] lines, home or None) for the ID-mapped mounts under `root`
    of an agent adopted in place, as idmap.lines() gives them. The lines the harness wrote for
    earlier mounts are taken out and these are written; ([], [], None) takes them out and
    writes none. None leaves the unit's lines for mounts as they are.
    For a packaged unit the text is written in the directory nobby writes in (_write()), and what is
    returned is the text of the package's file: put_back() is then given copy_of."""
    got = user_text(agent, user, group, units, mapped, root)
    if got is None: return None
    if got[0] == got[1]: return ''
    _write(agent, units, got[1].split('\n'))
    return got[0]


def user_text(agent, user, group, units=None, mapped=None, root=None):
    """The text of the unit with User= and Group= set -> (the text it has, the text it would have); None
    when the unit is not one to change. Nothing is written. The arguments are set_user()'s."""
    got = _read(agent, units)
    if got is None: return None
    lines = got[0]
    before = '\n'.join(lines)
    if mapped is not None: lines[:] = _without_mapped(lines, root)
    at = [i for i, l in enumerate(lines) if l.startswith('User=')]
    groups = [i for i, l in enumerate(lines) if l.startswith('Group=')]
    if len(at) != 1 or len(groups) > 1: return None
    lines[at[0]] = f'User={user}'
    if groups: lines[groups[0]] = f'Group={group}'
    else: lines.insert(at[0] + 1, f'Group={group}')
    if mapped is not None and (mapped[0] or mapped[1]):
        at = [i for i, l in enumerate(lines) if l.startswith('Group=')][0] + 1
        lines[at:at] = MAPPED_SERVICE + list(mapped[1]) + ([f'Environment=HOME={mapped[2]}'] if mapped[2] else [])
        # In [Unit], which every unit the harness writes begins with: after its Description=.
        if '[Unit]' not in lines: return None
        top = [i for i, l in enumerate(lines) if l.startswith('Description=')]
        at = (top[0] if top else lines.index('[Unit]')) + 1
        lines[at:at] = MAPPED_UNIT + list(mapped[0])
    return before, '\n'.join(lines)


def paths_text(agent, entries, units=None, mapped=None, root=None):
    """The text of the unit with the grants that name a path set -> (the text it has, the text it
    would have); None when the unit is not one to change, or an entry that the unit does not have yet
    names a path refuses() names. Nothing is written.
    entries: (option, path) for every grant whose value is a path (--ro, --rw, --tmp), in the order
    the sandbox is to apply them. They take the place of the lines of that kind, where the first of
    those is; a line of another kind (--daemon, --model NAME) stays where it is. With no line of
    that kind yet, they go after the options that take no value.
    mapped: as for set_user(): the lines for the ID-mapped mounts under `root` are taken out and
    these are written. Its third value, the HOME of an agent adopted in place, is written as
    Environment=HOME= when the unit then has no such line. None leaves the lines for mounts as
    they are."""
    got = _read(agent, units)
    if got is None: return None
    lines, first, command = got
    has = {l.split()[1] for l in lines[first:command] if len(l.split()) == 3}         # a path the unit has is written again as it is
    if any(not path or (path not in has and refuses(path)) for _, path in entries): return None
    before = '\n'.join(lines)
    old = lines[first:command]
    def names_path(line): return len(line.split()) == 3 and line.split()[1].startswith('/')
    at = [i for i, l in enumerate(old) if names_path(l)]
    wanted = [f'    {option} {path} \\' for option, path in entries]
    if at: block = old[:at[0]] + wanted + [l for l in old[at[0]:] if not names_path(l)]
    else:
        lead = 0
        while lead < len(old) and len(old[lead].split()) == 2: lead += 1
        block = old[:lead] + wanted + old[lead:]
    lines[first:command] = block
    if mapped is not None:
        lines[:] = _without_mapped(lines, root)
        groups = [i for i, l in enumerate(lines) if l.startswith('Group=')]
        if len(groups) != 1 or '[Unit]' not in lines: return None
        at = groups[0] + 1
        if mapped[0] or mapped[1]:
            lines[at:at] = MAPPED_SERVICE + list(mapped[1]); at += len(MAPPED_SERVICE) + len(mapped[1])
        if mapped[2] and not any(l.startswith('Environment=HOME=') for l in lines): lines.insert(at, f'Environment=HOME={mapped[2]}')
        if mapped[0] or mapped[1]:
            top = [i for i, l in enumerate(lines) if l.startswith('Description=')]
            at = (top[0] if top else lines.index('[Unit]')) + 1
            lines[at:at] = MAPPED_UNIT + list(mapped[0])
    return before, '\n'.join(lines)


def set_paths(agent, entries, units=None, mapped=None, root=None):
    """Write what paths_text() gives -> the text the unit had before, for put_back(); '' when it
    has that text already; None when the unit is not one to change. Then nothing is written."""
    got = paths_text(agent, entries, units, mapped, root)
    if got is None: return None
    if got[0] == got[1]: return ''
    _write(agent, units, got[1].split('\n'))
    return got[0]


def replace(agent, was, text, units=None):
    """Write `text` as the unit of an agent, when the unit has the text `was` at this moment -> True.
    False, and nothing is written, when it has another text or cannot be read: `text` was computed from
    `was`, and written over another text it would discard whatever changed. A command that compared a
    hash of `text` writes it with this, so that the unit written is the one compared, and not one
    computed again from the file (nobby_harness/change.py). Nothing holds the file between the
    comparison here and the replacement. The text compared is that of the file systemd uses (source()):
    for a packaged unit the package's file, and a unit written in the meantime in the directory nobby
    writes in is then the one compared."""
    try:
        with open(source(agent, units)) as f: now = f.read()
    except OSError: return False
    if now != was: return False
    _write(agent, units, text.split('\n'))
    return True


def put_back(agent, text, units=None, copy_of=None):
    """Write the unit's earlier text again, as set_user() returned it.
    copy_of: what packaged() returned before the write that is undone, when it returned a file. That write
    made the unit in the directory nobby writes in, where there was none: the file is deleted, and systemd
    uses the packaged file again from its next reload. Nothing is written."""
    if copy_of:
        try: os.unlink(path(agent, units))
        except FileNotFoundError: pass
        return
    _write(agent, units, text.split('\n'))


def copy_said(agent, units=None):
    """What a command prints, before it asks, when its change makes a copy of a packaged unit -> the lines; [] for a
    unit in the directory nobby writes in (docs/design/unit-location.md, decision 1). "which a package installed" is
    said of a file under /usr/lib only: of another directory nothing is concluded about who wrote the file."""
    file = packaged(agent, units)
    if not file: return []
    whose = ', which a package installed' if file.startswith('/usr/lib/') else ''
    then = 'an upgrade of the package no longer changes' if whose else 'a change to that file no longer changes'
    return [f'This agent\'s unit is {file}{whose}. nobby changes no file there.',
            f'It copies the unit to {path(agent, units)} and changes the copy. systemd then uses the copy,',
            f'and {then} this agent\'s unit.']


def copy_agreed(agent, sure, out, stdin=None, units=None):
    """For a command that asks no other question (nobby approvals on and off, nobby telemetry on and off), before it
    changes a packaged unit: print copy_said() and ask -> True to go on, False for an answer that is not yes, after
    "Nothing was changed." is printed. sure: --yes was given, and nothing is asked. For a unit in the directory nobby
    writes in nothing is printed or asked -> True. The caller asks only when its change writes the unit."""
    said = copy_said(agent, units)
    if not said: return True
    for line in said: print(line, file=out)
    if sure: return True
    out.write('Change it? [y/N]: '); out.flush()
    if (stdin or sys.stdin).readline().strip().lower().startswith('y'): return True
    print(file=out); print('Nothing was changed.', file=out)
    return False


def copy_made(agent, copy_of, units=None, loaded=True):
    """The line a command prints once it has written the copy of the packaged unit copy_of. `loaded`: whether
    systemctl daemon-reload succeeded after it. Only then is it stated that systemd uses the copy."""
    if not loaded: return f'{path(agent, units)} is a copy of {copy_of} with the change. systemd has not loaded it.'
    return f'{path(agent, units)} is a copy of {copy_of} with the change, and systemd uses it now (nobby show {agent}).'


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
