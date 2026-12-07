# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby telemetry: telemetry from inside an adopted agent of a kind the
harness has a plugin for (docs/design/commands.md, docs/design/hermes-plugin.md), what was kept
on this machine (list and show: telemetry_read.py), and where telemetry is sent on to (export:
telemetry_export.py). The last two are docs/design/telemetry-delivery.md.

    nobby telemetry list [--since WHEN]                      each agent: its runs, how many failed, tokens, the last run
    nobby telemetry show AGENT [--since WHEN]                one agent's runs, and the spans of each
    nobby telemetry on AGENT [--kind KIND]                   turn on telemetry from inside the agent (root)
    nobby telemetry off AGENT                                turn it off, and remove what on put in (root)
    nobby telemetry export                                   where telemetry is sent on to, and the backends there are
    nobby telemetry export BACKEND [--address URL [--header HEADER]]
                                                             send it on to a backend, or to one you define (root)
    nobby telemetry export off                               stop sending it on (root)

An adopted agent records nothing of its own turns, model calls and tool calls: it does not call
the harness's library. For a kind of agent that takes plugins, the harness ships one, and on
puts it in:

  1. the plugin's files are copied into the agent's own plugins folder;
  2. the agent's unit is given that folder read-only, after the grant that makes the agent's
     own folder writable, so the agent cannot change what the plugin does;
  3. the plugin is enabled with the agent's own command, run inside it, and the agent is
     started again: it then loads the plugin and sees the folder read-only.

off takes all three back, with the agent's own command for removing a plugin.
For an agent that is stopped, on and off do the same but for starting it: the agent's own
command is run in a unit of its own with the agent's sandbox, as nobby run AGENT -- COMMAND
does, and the agent loads the plugin when it is next started.
What a kind needs is in its file in nobby_harness/agents (PLUGIN and the plugin_ functions):
this file knows no agent. The kind is read from the agent's unit; --kind says it once for an
agent adopted before the kind was kept there.

The plugin runs inside the agent, so what it records is the agent's word, and the agent can
turn it off in its own settings. nobby list says whether it is on.

The agent's plugins folder belongs to the agent. The files are put there, and taken away, by
way of folders opened one at a time without following a link, so that a link the agent made
cannot send a write of root's anywhere else.

Exit status: 0 done, 1 not done, 2 the command line is wrong.
"""
import os, pwd, shutil, subprocess, sys, time
from . import agents, keys_cli, unit_file

USAGE = __doc__.split('\n\n')[1]
SOURCE = os.environ.get('NOBBY_HARNESS_PLUGINS') or '/usr/share/nobby-agents-harness/plugins'
TRIES = (12, 5)                    # how often the agent's own command is tried once it was started again, and the seconds between
_sleep = time.sleep


class Refused(Exception):
    """It cannot be done, and the message says why. Nothing was changed unless it says what."""


def _systemctl(*argv):
    try: return subprocess.run(['systemctl', *argv], capture_output=True, text=True, timeout=150).returncode
    except (OSError, subprocess.SubprocessError): return None

def _inside(agent, argv): return keys_cli._inside(agent, argv, None)

def _apart(agent, argv):
    """Run a command for an agent that is not running, in a unit of its own with the agent's
    sandbox, as nobby run AGENT -- COMMAND does -> (exit status, what it said)."""
    from . import agent_cli
    try: r = subprocess.run([agent_cli.RUN_AGENT, agent, '--', *argv], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError) as e: return 1, f'{agent_cli.RUN_AGENT} could not be run ({getattr(e, "strerror", None) or "it did not end"})'
    return r.returncode, (r.stdout or '') + (r.stderr or '')

def _owner(agent):
    """The user and group an agent's unit runs it as -> (uid, gid)."""
    user = 'nobby-agents'
    try:
        with open(unit_file.path(agent)) as f:
            for line in f:
                if line.startswith('User='): user = line.split('=', 1)[1].strip()
    except OSError: pass
    try: entry = pwd.getpwnam(user)
    except KeyError: raise Refused(f'this machine has no user "{user}", which the unit of "{agent}" names') from None
    return entry.pw_uid, entry.pw_gid


def _recipe(agent, kind):
    kind = kind or agents.kind_of(agent, unit_file.UNITS)
    if not kind:
        raise Refused(f'the harness does not know what kind of agent "{agent}" is. For a kind it knows ({", ".join(agents.names())}):  sudo nobby telemetry on {agent} --kind KIND')
    if kind not in agents.names(): raise Refused(f'the harness knows no agent "{kind}". It knows: {", ".join(agents.names())}')
    recipe = agents.recipe(kind)
    if not getattr(recipe, 'PLUGIN', None): raise Refused(f'the harness has no telemetry plugin for {recipe.SUMMARY}')
    return kind, recipe


def _where(agent, recipe):
    """The agent's own folder and the plugin's place under it -> (home, parts, the plugin's full path)."""
    grants = unit_file.grants(agent)
    if grants is None:
        raise Refused(f'the unit of "{agent}" is not one this command changes: there is none, or it is not as nobby adopt wrote it')
    home = recipe.plugin_home(grants)
    if not home: raise Refused(f'{recipe.SUMMARY}\'s own folder is not among the grants of the unit of "{agent}", so its plugins folder cannot be found')
    parts = recipe.plugin_parts()
    return home, parts, os.path.join(home, *parts)


def _down(home, parts, make=None):
    """Open the folder home/parts[0]/.../parts[-1], one folder at a time and never through a
    link -> its file descriptor. make: (uid, gid) to make a missing folder for; without it a
    missing folder is FileNotFoundError."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(home, flags)
    try:
        for part in parts:
            try: below = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if make is None: raise
                os.mkdir(part, 0o755, dir_fd=fd)
                below = os.open(part, flags, dir_fd=fd)
                os.fchown(below, *make)
            os.close(fd); fd = below
        return fd
    except BaseException:
        os.close(fd); raise


def _files(kind):
    folder = os.path.join(SOURCE, kind)
    try: names = sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)))
    except OSError: names = []
    if not names: raise Refused(f'the plugin\'s files are not in {folder}; is nobby-agents-harness installed?')
    return folder, names


def _place(kind, home, parts, owner):
    """Copy the plugin's files into the agent's plugins folder, as the agent's user's."""
    folder, names = _files(kind)
    try: fd = _down(home, parts, make=owner)
    except OSError as e: raise Refused(f'the plugin\'s folder could not be made under {home} ({e.strerror}); a link in the way is not followed') from None
    try:
        for name in names:
            with open(os.path.join(folder, name), 'rb') as f: data = f.read()
            try: os.unlink(name, dir_fd=fd)
            except FileNotFoundError: pass
            out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd)
            with os.fdopen(out, 'wb') as f:
                f.write(data); os.fchown(f.fileno(), *owner); os.fchmod(f.fileno(), 0o644)
    except OSError as e: raise Refused(f'the plugin\'s files could not be written ({e.strerror})') from None
    finally: os.close(fd)
    return names


def _take(home, parts):
    """Remove the plugin's folder, if it is there -> whether it was."""
    try: fd = _down(home, parts[:-1])
    except OSError: return False
    try:
        try: os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return False
        shutil.rmtree(parts[-1], dir_fd=fd)
        return True
    except OSError as e: raise Refused(f'the plugin\'s folder could not be removed ({e.strerror})') from None
    finally: os.close(fd)


def _same(kind, folder):
    """Whether the files in the agent's plugin folder are the package's."""
    source, names = _files(kind)
    try:
        for name in names:
            with open(os.path.join(source, name), 'rb') as a, open(os.path.join(folder, name), 'rb') as b:
                if a.read() != b.read(): return False
    except OSError: return False
    return True


def status(agent, units=None):
    """How telemetry stands for one agent -> 'on', 'off', 'partly' (some of the three is missing)
    or '-' (the harness has no plugin for it, or knows no kind for it). Never raises."""
    try:
        kind = agents.kind_of(agent, units or unit_file.UNITS)
        recipe = agents.recipe(kind) if kind else None
        grants = unit_file.grants(agent, units)
        home = recipe.plugin_home(grants) if recipe and getattr(recipe, 'PLUGIN', None) and grants else None
        if not home: return '-'
        folder = os.path.join(home, *recipe.plugin_parts())
        have = [os.path.isdir(folder) and not os.path.islink(folder), ('--ro', folder) in grants, bool(recipe.plugin_enabled(home))]
    except Exception: return 'not known'
    return 'on' if all(have) else 'off' if not any(have) else 'partly'


def folder(agent, units=None):
    """The plugin's folder in an agent's own folder, when something of the plugin is there or
    on (status 'on' or 'partly') -> its path, else None. Never raises."""
    if status(agent, units) not in ('on', 'partly'): return None
    try:
        recipe = agents.recipe(agents.kind_of(agent, units or unit_file.UNITS))
        return os.path.join(recipe.plugin_home(unit_file.grants(agent, units)), *recipe.plugin_parts())
    except Exception: return None


def _own(agent, recipe, steps, wait, running=True):
    """Run the agent's own commands inside it -> None when all were done, else what the one that
    failed said. wait: the agent was just started again, so a command is tried until it is up.
    running: False for an agent that is stopped; the command is then run in a unit of its own."""
    try: cli = recipe.cli(keys_cli._unit_command(agent))
    except keys_cli.Refused as e: return str(e)
    if not cli: return f'{recipe.SUMMARY}\'s own program cannot be worked out from the command that starts it'
    for words, may_fail in steps:
        said = ''
        for attempt in range(TRIES[0] if wait else 1):
            try: code, said = (_inside if running else _apart)(agent, cli + words)
            except keys_cli.Refused as e: code, said = 1, str(e)
            if code == 0: break
            if attempt + 1 < (TRIES[0] if wait else 1): _sleep(TRIES[1])
        if code != 0 and not may_fail: return (said or '').strip().splitlines()[-1] if (said or '').strip() else f'it ended with status {code}'
    return None


def on(agent, kind, out):
    def say(text=''): print(text, file=out, flush=True)
    if os.geteuid() != 0: raise Refused('on changes the agent\'s unit, which belongs to root: run it with sudo')
    kind, recipe = _recipe(agent, kind)
    home, parts, folder = _where(agent, recipe)
    owner = _owner(agent)
    agents.remember(agent, kind, unit_file.UNITS)
    names = _place(kind, home, parts, owner)
    service = f'agent-{agent}.service'
    running = _systemctl('is-active', '--quiet', service) == 0
    # Enabled first, while its own folder is as it was: enabling writes its settings, not the plugin's folder.
    enabled = bool(recipe.plugin_enabled(home))
    failed = _own(agent, recipe, recipe.plugin_on(), wait=False, running=running) if not enabled else None
    granted = unit_file.add(agent, '--ro', folder)
    _systemctl('daemon-reload')
    say(f'Telemetry from inside the agent "{agent}" ({recipe.SUMMARY}):')
    say(f'  plugin    {folder}/    {", ".join(names)}')
    say(f'  unit      {unit_file.path(agent)}    --ro {folder}' + ('' if granted == 'added' else '    it was there already'))
    if failed:
        say(f'{recipe.SUMMARY} did not enable the plugin: {failed}')
        say(f'To try again:  sudo nobby telemetry on {agent}')
        return 1
    if granted != 'added' and enabled:
        say('It was on already: nothing was changed, and the agent was not started again.')
        return 0
    if not running:
        say(f'The plugin was enabled with {recipe.SUMMARY}\'s own command. The agent is not running, and was not started:')
        say('when it is next started it loads the plugin, and sees its folder read-only.')
        say('It then sends a span for each turn, model call and tool call to the collector on this machine, and no content.')
        say(f'Turn it off:  sudo nobby telemetry off {agent}')
        return 0
    # Started again once: it then sees the folder read-only, and loads the plugin it was told to enable.
    if _systemctl('restart', service) != 0:
        say(f'It could not be started again, so the plugin is not loaded. See: systemctl status {service}')
        say(f'Once that is put right:  sudo systemctl restart {service}')
        return 1
    say(f'The plugin was enabled with {recipe.SUMMARY}\'s own command, and the agent was started again: it loads the plugin, and sees its folder read-only.')
    say('It sends a span for each turn, model call and tool call to the collector on this machine, and no content.')
    say('The agent cannot change the plugin\'s files. It can turn the plugin off in its own settings: nobby list says whether it is on.')
    say(f'Turn it off:  sudo nobby telemetry off {agent}')
    return 0


def off(agent, out):
    def say(text=''): print(text, file=out, flush=True)
    if os.geteuid() != 0: raise Refused('off changes the agent\'s unit, which belongs to root: run it with sudo')
    kind, recipe = _recipe(agent, None)
    home, parts, folder = _where(agent, recipe)
    service = f'agent-{agent}.service'
    taken = unit_file.remove(agent, '--ro', folder)
    _systemctl('daemon-reload')
    running = _systemctl('is-active', '--quiet', service) == 0
    say(f'Telemetry from inside the agent "{agent}" ({recipe.SUMMARY}) is turned off:')
    say(f'  unit      {unit_file.path(agent)}    ' + (f'--ro {folder} is removed' if taken == 'removed' else 'it had no grant for the plugin'))
    told, named, there = None, bool(recipe.plugin_enabled(home)), os.path.isdir(folder) and not os.path.islink(folder)
    # The agent's own command removes a plugin only when its folder is there. Settings that name
    # a plugin whose folder is gone get the files back first, so that the command can clear them.
    if named and not there: _place(kind, home, parts, _owner(agent))
    if running:
        # Started again first: its own command removes the plugin's folder, which it could not write.
        if taken == 'removed' and _systemctl('restart', service) != 0:
            say(f'It could not be started again. See: systemctl status {service}')
        told = _own(agent, recipe, recipe.plugin_off(), wait=taken == 'removed') is None
    elif named or there:
        # It is stopped: its own command is run in a unit of its own, with the agent's sandbox.
        told = _own(agent, recipe, recipe.plugin_off(), wait=False, running=False) is None
    was = _take(home, parts)
    say(f'  plugin    {folder}/    ' + ('removed' if was or told else 'it was not there'))
    if told: say(f'  settings  {recipe.SUMMARY} removed the plugin from its own settings, with its own command')
    elif told is not None: say(f'{recipe.SUMMARY}\'s own command did not remove the plugin from its settings. It may still name a plugin that is gone.')
    return 0


def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    if argv[0] == 'export':
        from . import telemetry_export
        return telemetry_export.main(argv[1:], out, err)
    if argv[0] in ('list', 'show'):
        from . import telemetry_read
        return telemetry_read.main(argv, out, err)
    cmd, rest, kind = argv[0], list(argv[1:]), None
    if '--kind' in rest:
        i = rest.index('--kind')
        if i + 1 >= len(rest) or cmd != 'on': return usage()
        kind = rest[i + 1]; del rest[i:i + 2]
    if cmd not in ('on', 'off') or len(rest) != 1 or rest[0].startswith('-'): return usage()
    try: return on(rest[0], kind, out) if cmd == 'on' else off(rest[0], out)
    except Refused as e:
        print(f'nobby telemetry: {e}', file=err); return 1
