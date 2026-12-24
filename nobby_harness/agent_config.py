# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One reader of an agent's configuration (docs/design/agent-configuration.md).

    agent_config.read(agent) -> Config

What a command reads of an agent is what systemd has loaded for agent-NAME.service, after it
read the unit file and its drop-ins (decision 1). The unit file's text is read by the commands
that write it, and by none through this module.

Sources:
    busctl get-property ... ExecStart     the commands of ExecStart=, each a list of arguments.
                                          `systemctl show` prints an argument that holds a space
                                          as two words; this property keeps it one.
    systemctl show                        what starts the unit, Restart=, the user, the limits,
                                          the NOBBY_ settings of Environment=, IPAddressDeny=,
                                          and whether the unit's files changed since it was loaded
    unit_file.find(), dropins()           the unit file, whether a package installed it, and the
                                          modification time of the file and of each drop-in

When systemd does not answer, each fact from it is None: not known. No fact is guessed. A user
who is not root reads all of it.

Python standard library only.
"""
import json, os, shlex, subprocess
from . import unit_file

SYSTEMCTL, BUSCTL = '/usr/bin/systemctl', '/usr/bin/busctl'
TIMEOUT = 10                       # seconds, for each of the two programs
DAEMON = ('--daemon', '--long-running', '--stays-up')      # the names in units an earlier release wrote: --long-running in 0.8.3 to 0.8.4.1, --stays-up before 0.8.3
MODES = ('daemon', 'scheduled', 'triggered', 'manual')
NOT_LOADED, STARTED_BEFORE_CHANGE = 'not_loaded', 'started_before_change'
DIFFERENCES = (NOT_LOADED, STARTED_BEFORE_CHANGE)
SHOWN = ('LoadState', 'ActiveState', 'TriggeredBy', 'Restart', 'NeedDaemonReload', 'ExecMainStartTimestamp', 'User', 'Group',
         'MemoryMax', 'IPAddressDeny', 'Environment')
SETTINGS = ('NOBBY_AGENT', 'NOBBY_OTEL', 'NOBBY_OTEL_SERVICE', 'NOBBY_AGENT_KIND')    # the names returned of Environment=; no other name and no other value is
RUNNING = ('active', 'reloading')


def unit_of(agent): return f'agent-{agent}.service'


def object_path(unit):
    """The D-Bus object path of a unit: every byte that is not an ASCII letter or digit as _ and two hexadecimal digits."""
    return '/org/freedesktop/systemd1/unit/' + ''.join(chr(b) if chr(b).isascii() and chr(b).isalnum() else f'_{b:02x}' for b in unit.encode())


def _run(argv, timeout):
    """The standard output of a program given by absolute path, with an empty environment. None when it fails."""
    try: r = subprocess.run(argv, capture_output=True, text=True, errors='replace', timeout=timeout, env={})
    except (OSError, subprocess.SubprocessError): return None
    return r.stdout if r.returncode == 0 else None


def show(unit, properties=SHOWN, timeout=TIMEOUT):
    """Properties of a unit from `systemctl show` -> {name: value}, a time as "@N", seconds since the epoch.
    None when systemd did not answer."""
    out = _run([SYSTEMCTL, 'show', unit, '--timestamp=unix', *[f'--property={p}' for p in properties]], timeout)
    if out is None: return None
    got = {}
    for line in out.splitlines():
        key, eq, value = line.partition('=')
        if eq and key in properties: got[key] = value.strip()
    return got


def parse_commands(text):
    """The answer of `busctl --json=short get-property` for ExecStart -> [[argument, ...], ...], one list for
    each command, in order. None when it is not that answer."""
    try: data = json.loads(text)['data']
    except (ValueError, KeyError, TypeError): return None
    if not isinstance(data, list): return None
    found = []
    for entry in data:
        if not isinstance(entry, list) or len(entry) < 2 or not isinstance(entry[1], list): return None
        if not all(isinstance(word, str) for word in entry[1]): return None
        found.append(list(entry[1]))
    return found


def commands(unit, timeout=TIMEOUT):
    """The commands of the unit's ExecStart=, as systemd holds them: specifiers expanded, quoting resolved,
    variables not expanded. None when systemd did not answer."""
    out = _run([BUSCTL, '--system', '--json=short', 'get-property', 'org.freedesktop.systemd1', object_path(unit),
                'org.freedesktop.systemd1.Service', 'ExecStart'], timeout)
    return None if out is None else parse_commands(out)


def sandbox_of(found):
    """-> (options, command) of the first command whose program is named sandbox: the arguments before `--`
    and after it. (None, None) when no command runs it."""
    for argv in found or ():
        if argv and os.path.basename(argv[0]) == 'sandbox':
            words = argv[1:]
            return (words[:words.index('--')], words[words.index('--') + 1:]) if '--' in words else (words, [])
    return None, None


def mode_of(options, triggers, restart):
    """How an agent runs, the first rule that holds (decision 2). options: the sandbox options, None when the
    unit runs no sandbox. triggers: the units of TriggeredBy=. restart: the value of Restart=."""
    if options is not None and any(o in DAEMON for o in options): return 'daemon'
    if not triggers and restart != 'no': return 'daemon'
    if any(t.endswith('.timer') for t in triggers): return 'scheduled'
    return 'triggered' if triggers else 'manual'


def _seconds(value):
    value = (value or '').strip()
    if not value.startswith('@'): return None
    try: n = int(value[1:])
    except ValueError: return None
    return n if n > 0 else None


def _settings(environment):
    """The NOBBY_ settings of the Environment= property -> {name: value}, for the names of SETTINGS only."""
    try: words = shlex.split(environment or '')
    except ValueError: words = (environment or '').split()
    got = {}
    for word in words:
        name, eq, value = word.partition('=')
        if eq and name in SETTINGS: got[name] = value
    return got


class Config:
    """What read() found. A fact that is not known is None.

    agent, unit       the name, and agent-NAME.service
    file              the unit file systemd uses, None when no directory has one
    packaged          that file when a package installed it (unit_file.packaged()), else None
    loaded            True when systemd answered and has the unit loaded. False when it answered and has not:
                      state is then LoadState (not-found, masked, error, bad-setting). None: it did not answer.
    commands          the commands of ExecStart=, each a list of arguments
    sandboxed         whether a command runs libexec/sandbox
    options           the options that command gives the sandbox; None when no command runs it
    command           the agent's own command: what follows `--` when the sandbox runs it, else the last
                      command of ExecStart=, which is the one `nobby run` runs
    mode              one of MODES
    stays             True for a daemon: a run of it does not end. False for the other three.
    triggers          the units that start it (TriggeredBy=), a list
    timer_not_started the path of agent-NAME.timer when that file exists and no timer starts the unit
    user, group, memory_max, ip_address_deny    as `systemctl show` prints them; '' when not set
    settings          {name: value} of the names of SETTINGS in Environment=
    active            whether the unit is running (ActiveState active or reloading)
    differences       a list of DIFFERENCES that hold
    """
    __slots__ = ('agent', 'unit', 'file', 'packaged', 'loaded', 'state', 'commands', 'sandboxed', 'options', 'command', 'mode',
                 'stays', 'triggers', 'timer_not_started', 'user', 'group', 'memory_max', 'ip_address_deny', 'settings', 'active',
                 'differences')

    def __init__(self, agent):
        for name in self.__slots__: setattr(self, name, None)
        self.agent, self.unit = agent, unit_of(agent)

    def as_dict(self): return {name: getattr(self, name) for name in self.__slots__}


def _changed_since(agent, units, started):
    """Whether the unit file or a drop-in was modified in a later second than `started`. A change in the same
    second as the start is not reported. Read: the directories of unit_file.dirs(), and no other."""
    for file in [unit_file.find(agent, units), *unit_file.dropins(agent, units)]:
        try:
            if file and int(os.stat(file).st_mtime) > started: return True
        except OSError: continue
    return False


def read(agent, units=None, show=show, commands=commands):
    """The configuration of an agent -> Config. show: (unit, properties) -> {property: value} or None.
    commands: (unit) -> [[argument, ...], ...] or None. Neither raises for a unit systemd does not have."""
    c = Config(agent)
    c.file, c.packaged = unit_file.find(agent, units), unit_file.packaged(agent, units)
    try: shown = show(c.unit, SHOWN)
    except Exception: shown = None
    if shown is None or 'LoadState' not in shown: return c
    c.state = shown['LoadState']
    c.loaded = c.state == 'loaded'
    if not c.loaded: return c
    c.triggers = (shown['TriggeredBy'].split() if 'TriggeredBy' in shown else None)
    c.user, c.group = shown.get('User'), shown.get('Group')
    c.memory_max, c.ip_address_deny = shown.get('MemoryMax'), shown.get('IPAddressDeny')
    c.settings = _settings(shown['Environment']) if 'Environment' in shown else None
    c.active = shown['ActiveState'] in RUNNING if 'ActiveState' in shown else None
    if c.triggers is not None and not any(t.endswith('.timer') for t in c.triggers):
        timer = next((os.path.join(d, f'agent-{agent}.timer') for d in unit_file.dirs(units)
                      if os.path.lexists(os.path.join(d, f'agent-{agent}.timer'))), None)
        c.timer_not_started = timer
    try: c.commands = commands(c.unit)
    except Exception: c.commands = None
    if c.commands is not None:
        c.options, own = sandbox_of(c.commands)
        c.sandboxed = c.options is not None
        c.command = own if c.sandboxed else (c.commands[-1] if c.commands else [])
        if c.triggers is not None and shown.get('Restart'):
            c.mode = mode_of(c.options, c.triggers, shown['Restart'])
            c.stays = c.mode == 'daemon'
    reload = shown.get('NeedDaemonReload')
    if reload in ('yes', 'no'):
        c.differences = []
        if reload == 'yes': c.differences.append(NOT_LOADED)
        elif c.active:
            started = _seconds(shown.get('ExecMainStartTimestamp'))
            if started is not None and _changed_since(agent, units, started): c.differences.append(STARTED_BEFORE_CHANGE)
    return c
