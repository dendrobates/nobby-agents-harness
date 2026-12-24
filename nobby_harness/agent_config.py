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


ENDS = ('scheduled', 'triggered', 'manual')      # a run of the unit ends, so the run has a run span that a span of that run has as its parent


def how(shown, found):
    """How a unit runs and the options it gives the sandbox -> (mode, options), for the spans, which read a unit
    that may be the transient unit of `nobby run`. shown: properties of the unit, with TriggeredBy and Restart.
    found: the commands of its ExecStart=, as commands() returns them. mode is None when either was not read;
    options is None when no command runs the sandbox or the commands were not read."""
    if found is None: return None, None
    options, _ = sandbox_of(found)
    if 'TriggeredBy' not in shown or not shown.get('Restart'): return None, options
    return mode_of(options, shown['TriggeredBy'].split(), shown['Restart']), options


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


def asks_systemd(units=None):
    """Whether read() asks systemd: on an installed machine. With the directories of a test it does not, and
    every fact from systemd is not known, unless the test replaces show and commands of this module."""
    return unit_file.dirs(units) == unit_file.UNIT_DIRS


def read(agent, units=None, show=None, commands=None):
    """The configuration of an agent -> Config. show: (unit, properties) -> {property: value} or None.
    commands: (unit) -> [[argument, ...], ...] or None. Neither raises for a unit systemd does not have.
    Without them: show() and commands() of this module, as they are when read() is called."""
    c = Config(agent)
    show, commands = show or globals()['show'], commands or globals()['commands']
    if (show is _SHOW or commands is _COMMANDS) and not asks_systemd(units): show = lambda unit, properties: None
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
        c.mode = how(shown, c.commands)[0]
        if c.mode is not None: c.stays = c.mode == 'daemon'
    reload = shown.get('NeedDaemonReload')
    if reload in ('yes', 'no'):
        c.differences = []
        if reload == 'yes': c.differences.append(NOT_LOADED)
        elif c.active:
            started = _seconds(shown.get('ExecMainStartTimestamp'))
            if started is not None and _changed_since(agent, units, started): c.differences.append(STARTED_BEFORE_CHANGE)
    return c


def read_all(names, units=None):
    """{agent: Config} for agents."""
    return {n: read(n, units) for n in names}


_SHOW, _COMMANDS = show, commands


NOTES = {NOT_LOADED: 'the files of its unit changed and systemd has not loaded them, so what is reported here is the unit as it was. To load them:  sudo systemctl daemon-reload',
         STARTED_BEFORE_CHANGE: 'it was started before a file of its unit was last changed, so it may run with earlier settings. A changed limit is applied without a restart; a changed '
                                'command, user or path is not. To restart it:  sudo systemctl restart {unit}'}


def notes(c):
    """What nobby show, nobby list and nobby check state of one agent beyond its values -> [(key, sentence)].
    Each sentence is what was tested and the command that resolves it. None is a refusal."""
    found = [(d, NOTES[d].format(unit=c.unit)) for d in c.differences or ()]
    if c.timer_not_started:
        timer = os.path.basename(c.timer_not_started)
        found.append(('timer_not_started', f'{c.timer_not_started} exists and is not started, so no timer starts this agent. To start it:  sudo systemctl enable --now {timer}'))
    if c.sandboxed is False:
        found.append(('no_sandbox', 'its unit runs no libexec/sandbox, so its access to files is what its unit and its user allow'))
    return found


def check(out, names, units=None):
    """nobby check: what notes() states of each agent, and an agent of which systemd gave no answer -> 0.
    Every line is a note or ok; none counts in the exit status (decision 3)."""
    def say(kind, text): print(f'{kind:<6} {text}', file=out)
    noted = False
    for n in names:
        c = read(n, units)
        if c.loaded is None: say('note', f'{n}: systemd gave no answer about {c.unit}, so how the agent runs is not known'); noted = True; continue
        if c.loaded is False: say('note', f'{n}: systemd has not loaded {c.unit} ({c.state}), so how the agent runs is not known'); noted = True; continue
        if c.mode is None: say('note', f'{n}: systemd did not give the commands of {c.unit}, so how the agent runs is not known'); noted = True
        for _, text in notes(c): say('note', f'{n}: {text}'); noted = True
    if not noted: say('ok', 'every agent\'s unit is loaded as its files are, and each runs the sandbox')
    return 0
