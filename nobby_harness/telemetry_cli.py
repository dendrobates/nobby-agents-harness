# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby telemetry: telemetry from inside an adopted agent of a kind the
harness has a plugin for (docs/design/commands.md, docs/design/hermes-plugin.md), what is stored
in the journal (list and show: telemetry_read.py), and where telemetry is exported (export:
telemetry_export.py). The last two are docs/design/telemetry-delivery.md.

    nobby telemetry list [--since WHEN]                      each agent: its traces, how many failed, tokens, the last one
    nobby telemetry show AGENT [--since WHEN] [--json]       one agent's runs, and the spans of each
    nobby telemetry on AGENT [--kind KIND] [--yes]           turn on telemetry from inside the agent (root)
    nobby telemetry off AGENT [--yes]                        turn it off, and remove what on installed (root)
    nobby telemetry export                                   where telemetry is exported, and the available backends
    nobby telemetry export BACKEND [--address URL [--header HEADER]]
                                                             export it to a backend, or to one you define (root)
    nobby telemetry export off                               stop the export (root)

An adopted agent records nothing of its own turns, model calls and tool calls: it does not call
the harness's library. For a kind of agent that takes plugins, the harness ships one, and on
installs it:

  1. the plugin's files are copied into the agent's own plugins directory;
  2. the agent's unit is given that directory read-only, after the grant that makes the agent's
     own directory writable, so the agent cannot change what the plugin does;
  3. the plugin is enabled with the agent's own command, and the agent is
     restarted: it then loads the plugin and sees the directory read-only.

off reverses all three, with the agent's own command for removing a plugin.
Neither changes anything for an agent whose unit a package installed (docs/design/unit-location.md).
When the unit is not one the harness changes, on prints the line to add, off the line to take
out, and neither restarts the agent.
The agent's own command is run in a transient unit with the agent's sandbox, whether the agent
is running or not (nobby_harness/own_command.py). For an agent that is stopped, on and off do
the same except for starting it: the agent loads the plugin when it is next started.
What a kind needs is in its file in nobby_harness/agents (PLUGIN and the plugin_ functions):
this file names no agent. The kind is read from the agent's unit; --kind sets it once for an
agent adopted before the kind was stored there.

The plugin runs inside the agent, so what it records is unverified telemetry that the agent supplies, and the agent can
turn it off in its own settings. nobby list shows whether it is on.

The agent's plugins directory is owned by the agent. The files are written there, and removed,
through directories opened one at a time with O_NOFOLLOW, so that a symbolic link the agent
created cannot redirect a write made by root.

Exit status: 0 done, 1 not done, 2 the command line is wrong.
"""
import os, pwd, shutil, subprocess, sys
from . import agents, keys_cli, systemd_reload, unit_file

USAGE = __doc__.split('\n\n')[1]
SOURCE = os.environ.get('NOBBY_HARNESS_PLUGINS') or '/usr/share/nobby-agents-harness/plugins'


class Refused(Exception):
    """It cannot be done, and the message says why. Nothing was changed unless it says what."""


def _systemctl(*argv):
    try: return subprocess.run(['systemctl', *argv], capture_output=True, text=True, timeout=150).returncode
    except (OSError, subprocess.SubprocessError): return None

def _own_command(agent, argv):
    """Run one command of the agent's own program -> (exit status, its output): in a transient unit with the agent's
    sandbox, whether the agent is running or not (nobby_harness/own_command.py)."""
    return keys_cli._own_command(agent, argv, None)

def _owner(agent, home=None):
    """Who the plugin's files are given to -> (uid, gid). With the agent's own directory given:
    its owner on disk. An agent adopted in place runs as a user of its own, and its directory
    stays its first owner's, mapped to the agent's user by a mount (nobby_harness/idmap.py): a
    file there that belongs to the agent's user on disk is nobody's inside the mount. For an
    agent whose directory is its own, the two are the same user. Without the directory: the
    user and group of the agent's unit."""
    if home is not None:
        try: st = os.stat(home)
        except OSError as e: raise Refused(f'{home}: {e.strerror}') from None
        return st.st_uid, st.st_gid
    user = 'nobby-agents'
    try:
        with open(unit_file.source(agent)) as f:
            for line in f:
                if line.startswith('User='): user = line.split('=', 1)[1].strip()
    except OSError: pass
    try: entry = pwd.getpwnam(user)
    except KeyError: raise Refused(f'this machine has no user "{user}", which the unit of "{agent}" names') from None
    return entry.pw_uid, entry.pw_gid


def _recipe(agent, kind):
    kind = kind or agents.kind_of(agent, unit_file.UNITS)
    if not kind:
        raise Refused(f'the harness does not know what kind of agent "{agent}" is. For a kind it supports ({", ".join(agents.names())}):  sudo nobby telemetry on {agent} --kind KIND')
    if kind not in agents.names(): raise Refused(f'the harness does not support the agent kind "{kind}". It supports: {", ".join(agents.names())}')
    recipe = agents.recipe(kind)
    if not getattr(recipe, 'PLUGIN', None): raise Refused(f'the harness has no telemetry plugin for {recipe.SUMMARY}')
    return kind, recipe


def _where(agent, recipe):
    """The agent's own directory and the plugin's path components under it -> (home, parts, the plugin's full path)."""
    grants = unit_file.grants(agent)
    if grants is None:
        raise Refused(f'the unit of "{agent}" is not one this command changes: there is none, or it does not have the form nobby adopt writes')
    home = recipe.plugin_home(grants)
    if not home: raise Refused(f'{recipe.SUMMARY}\'s own directory is not among the grants of the unit of "{agent}", so its plugins directory cannot be found')
    parts = recipe.plugin_parts()
    return home, parts, os.path.join(home, *parts)


def _down(home, parts, make=None):
    """Open the directory home/parts[0]/.../parts[-1], one directory at a time and never through a
    symbolic link -> its file descriptor. make: (uid, gid) to create a missing directory for;
    without it a missing directory is FileNotFoundError."""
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
    """Copy the plugin's files into the agent's plugins directory, owned by the agent's user."""
    folder, names = _files(kind)
    try: fd = _down(home, parts, make=owner)
    except OSError as e: raise Refused(f'the plugin\'s directory could not be created under {home} ({e.strerror}); a symbolic link in the path is not followed') from None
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
    """Remove the plugin's directory, if it exists -> whether it existed."""
    try: fd = _down(home, parts[:-1])
    except OSError: return False
    try:
        try: os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError: return False
        shutil.rmtree(parts[-1], dir_fd=fd)
        return True
    except OSError as e: raise Refused(f'the plugin\'s directory could not be removed ({e.strerror})') from None
    finally: os.close(fd)


def _same(kind, folder):
    """Whether the files in the agent's plugin directory are identical to the package's."""
    source, names = _files(kind)
    try:
        for name in names:
            with open(os.path.join(source, name), 'rb') as a, open(os.path.join(folder, name), 'rb') as b:
                if a.read() != b.read(): return False
    except OSError: return False
    return True


def status(agent, units=None):
    """The state of telemetry for one agent -> 'on', 'off', 'partly' (some of the three is missing)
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


def directory(agent, units=None):
    """The plugin's directory in an agent's own directory, when any part of the plugin is installed
    or enabled (status 'on' or 'partly') -> its path, else None. Never raises."""
    if status(agent, units) not in ('on', 'partly'): return None
    try:
        recipe = agents.recipe(agents.kind_of(agent, units or unit_file.UNITS))
        return os.path.join(recipe.plugin_home(unit_file.grants(agent, units)), *recipe.plugin_parts())
    except Exception: return None


def _own(agent, recipe, steps):
    """Run the agent's own commands, each in a transient unit -> None when all were done, else the output of the
    one that failed. Through step 9 of release 0.8.7 a command for a running agent was run inside it, and was retried
    after a restart until the agent was up; a transient unit does not depend on the agent's process."""
    try: cli = recipe.cli(keys_cli._unit_command(agent))
    except keys_cli.Refused as e: return str(e)
    if not cli: return f'{recipe.SUMMARY}\'s own program cannot be determined from the command that starts it'
    for words, may_fail in steps:
        code, said = _own_command(agent, cli + words)
        if code != 0 and not may_fail: return (said or '').strip().splitlines()[-1] if (said or '').strip() else f'it exited with status {code}'
    return None


def _copies(agent, folder, has, sure, out, stdin):
    """For a packaged unit that on or off is about to write (docs/design/unit-location.md, decisions 1 and 3): both
    files are named and a yes is asked for, before the plugin is copied, enabled or removed -> (the packaged file or
    None, whether to go on). has: whether the change is written when the unit has the grant (off) or lacks it (on).
    Nothing is asked for a unit the command does not write: one in the directory nobby writes in, one that does not
    have the form the harness writes, and one that has the grant already (on) or lacks it (off)."""
    copy_of, grants = unit_file.packaged(agent), unit_file.grants(agent)
    if not copy_of or grants is None or (('--ro', folder) in grants) != has: return None, True
    return copy_of, unit_file.copy_agreed(agent, sure, out, stdin)


def on(agent, kind, out, sure=False, stdin=None):
    def say(text=''): print(text, file=out, flush=True)
    if os.geteuid() != 0: raise Refused('on changes the agent\'s unit, which root owns: run it with sudo')
    kind, recipe = _recipe(agent, kind)
    home, parts, folder = _where(agent, recipe)
    if unit_file.refuses(folder): raise Refused(f'{unit_file.refuses(folder)}: it is the directory of the plugin. Nothing was changed')
    copy_of, go = _copies(agent, folder, False, sure, out, stdin)
    if not go: return 1
    owner = _owner(agent, home)
    agents.remember(agent, kind, unit_file.UNITS)
    names = _place(kind, home, parts, owner)
    service = f'agent-{agent}.service'
    running = _systemctl('is-active', '--quiet', service) == 0
    # Enabled first, before the read-only grant is added: enabling writes the agent's settings, not the plugin's directory.
    enabled = bool(recipe.plugin_enabled(home))
    failed = _own(agent, recipe, recipe.plugin_on()) if not enabled else None
    granted = unit_file.add(agent, '--ro', folder)
    # The kind is stored in the unit nobby writes. For a packaged unit that is the copy, which exists from here on.
    if copy_of and granted == 'added': agents.remember(agent, kind, unit_file.UNITS)
    loaded = systemd_reload.reload()
    say(f'Telemetry from inside the agent "{agent}" ({recipe.SUMMARY}):')
    say(f'  plugin    {folder}/    {", ".join(names)}')
    if granted is None:
        # unit_file.add() wrote nothing: the unit is not one this command changes. The grant is not reported as present,
        # and the agent is not restarted: it would load the plugin from a directory it can write.
        say(f'  unit      {unit_file.source(agent)}    not changed: it is not one this command changes')
        say('The agent was not restarted. Until its unit has this line last among its sandbox grants, the agent can write the plugin\'s files:')
        say(f'    --ro {folder} \\')
        say(f'then: sudo systemctl daemon-reload, and sudo nobby telemetry on {agent}')
        return 1
    say(f'  unit      {unit_file.source(agent)}    --ro {folder}' + ('' if granted == 'added' else '    already present'))
    if copy_of and granted == 'added': say(unit_file.copy_made(agent, copy_of, loaded=loaded))
    if not loaded:
        # systemd still has the unit without the read-only grant: an agent restarted now would load the plugin from a directory it can write.
        for line in systemd_reload.failed(agent): say(line)
        say(f'Then: sudo nobby telemetry on {agent}')
        return 1
    if failed:
        say(f'{recipe.SUMMARY} did not enable the plugin: {failed}')
        say(f'To try again:  sudo nobby telemetry on {agent}')
        return 1
    if granted != 'added' and enabled:
        say('It was on already: nothing was changed, and the agent was not restarted.')
        return 0
    if not running:
        say(f'The plugin was enabled with {recipe.SUMMARY}\'s own command. The agent is not running, and was not started:')
        say('when it is next started it loads the plugin, and sees its directory read-only.')
        say('It then sends a span for each turn, model call and tool call to the OTLP endpoint on this machine, and no content.')
        say(f'Turn it off:  sudo nobby telemetry off {agent}')
        return 0
    # Restarted once: it then sees the directory read-only, and loads the plugin that was enabled.
    if _systemctl('restart', service) != 0:
        say(f'It could not be restarted, so the plugin is not loaded. See: systemctl status {service}')
        say(f'Once that is fixed:  sudo systemctl restart {service}')
        return 1
    say(f'The plugin was enabled with {recipe.SUMMARY}\'s own command, and the agent was restarted: it loads the plugin, and sees its directory read-only.')
    say('It sends a span for each turn, model call and tool call to the OTLP endpoint on this machine, and no content.')
    say('The agent cannot change the plugin\'s files. It can turn the plugin off in its own settings: nobby list shows whether it is on.')
    say(f'Turn it off:  sudo nobby telemetry off {agent}')
    return 0


def off(agent, out, sure=False, stdin=None):
    def say(text=''): print(text, file=out, flush=True)
    if os.geteuid() != 0: raise Refused('off changes the agent\'s unit, which root owns: run it with sudo')
    kind, recipe = _recipe(agent, None)
    home, parts, folder = _where(agent, recipe)
    service = f'agent-{agent}.service'
    copy_of, go = _copies(agent, folder, True, sure, out, stdin)
    if not go: return 1
    taken = unit_file.remove(agent, '--ro', folder)
    if taken is None:
        say(f'The unit of the agent "{agent}" is not one this command changes. Nothing was changed. Remove this line from its sandbox grants:')
        say(f'    --ro {folder} \\')
        say(f'then: sudo systemctl daemon-reload, and sudo nobby telemetry off {agent}')
        return 1
    loaded = systemd_reload.reload()
    if not loaded:
        # The agent still sees the plugin's directory read-only, so its own command could not remove the plugin: nothing more is done.
        say(f'  unit      {unit_file.source(agent)}    ' + (f'--ro {folder} is removed' if taken == 'removed' else 'it had no grant for the plugin'))
        if copy_of and taken == 'removed': say(unit_file.copy_made(agent, copy_of, loaded=False))
        for line in systemd_reload.failed(agent): say(line)
        say(f'The plugin was not removed. Then: sudo nobby telemetry off {agent}')
        return 1
    running = _systemctl('is-active', '--quiet', service) == 0
    say(f'Telemetry from inside the agent "{agent}" ({recipe.SUMMARY}) is turned off:')
    say(f'  unit      {unit_file.source(agent)}    ' + (f'--ro {folder} is removed' if taken == 'removed' else 'it had no grant for the plugin'))
    if copy_of and taken == 'removed': say(unit_file.copy_made(agent, copy_of))
    told, named, there = None, bool(recipe.plugin_enabled(home)), os.path.isdir(folder) and not os.path.islink(folder)
    # The agent's own command removes a plugin only when its directory exists. When the settings name
    # a plugin whose directory is missing, the files are copied back first, so that the command can
    # remove the entry.
    if named and not there: _place(kind, home, parts, _owner(agent, home))
    if running:
        # Restarted first: its own command removes the plugin's directory, which was read-only to it.
        if taken == 'removed' and _systemctl('restart', service) != 0:
            say(f'It could not be restarted. See: systemctl status {service}')
        told = _own(agent, recipe, recipe.plugin_off()) is None
    elif named or there:
        # It is stopped: nothing is restarted.
        told = _own(agent, recipe, recipe.plugin_off()) is None
    was = _take(home, parts)
    say(f'  plugin    {folder}/    ' + ('removed' if was or told else 'not present'))
    if told: say(f'  settings  {recipe.SUMMARY} removed the plugin from its own settings, with its own command')
    elif told is not None: say(f'{recipe.SUMMARY}\'s own command did not remove the plugin from its settings. It may still name a plugin that no longer exists.')
    return 0


def main(argv, out=None, err=None, stdin=None):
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
    sure = cmd in ('on', 'off') and '--yes' in rest               # --yes: the question on and off ask for a packaged unit is not asked
    if sure: rest = [w for w in rest if w != '--yes']
    if '--kind' in rest:
        i = rest.index('--kind')
        if i + 1 >= len(rest) or cmd != 'on': return usage()
        kind = rest[i + 1]; del rest[i:i + 2]
    if cmd not in ('on', 'off') or len(rest) != 1 or rest[0].startswith('-'): return usage()
    try: return on(rest[0], kind, out, sure, stdin) if cmd == 'on' else off(rest[0], out, sure, stdin)
    except Refused as e:
        print(f'nobby telemetry: {e}', file=err); return 1
