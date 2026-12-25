# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The agent commands of nobby: create a new agent that already runs, adopt an existing one,
run it, show what it can reach, and remove it (docs/new-agent.md, docs/existing-agent.md).

    nobby new AGENT [--shell] [--model SERVICE] [--user USER] [--no-run]
                                                             make an agent, and run it once
    nobby adopt AGENT [OPTIONS] -- COMMAND [ARGS...]         put the harness on an agent that exists
    nobby run AGENT [-- COMMAND [ARGS...]]                   run it now, the way its unit does, or another command the same way
                                                             (a daemon agent: restart it)
    nobby list [--json]                                      every agent: its kind, whether it runs, its network, its telemetry
    nobby show AGENT [--all | --json]                        its state, what is on for it, and what its sandbox lets it see and reach
    nobby exec AGENT -- COMMAND [ARGS...]                    run a command inside a running agent's sandbox
    nobby remove AGENT [--purge] [--yes] [--preview] [--expect SHA256] [--json]
                                                             remove the agent, after a yes

new creates an agent's code, its unit, a timer that is not enabled, and its settings directory,
and runs it once. The agent it creates works as it is: confined by the sandbox, recording
telemetry, and calling a model when a model service is set up. The code is owned by the person
who ran the command, so editing it needs no root; the agent sees it read-only. Nothing that
exists is replaced: a name that is in use is refused.

The agent runs as a Unix user of its own, _nobby-agent-AGENT, which new creates (users.py), so
the kernel keeps its files and processes from every other agent. --user USER runs it as a
user that exists, which new never alters; other agents of that user are named first, because
the kernel does not separate agents of one user from each other.

run and show start the agent in a transient unit with the settings of its own unit, through
libexec/run-agent: run starts its own command and shows its output, show starts the probe. A
daemon agent is not run a second time beside itself: run restarts it in its own unit and
follows its journal until Ctrl-C, and it keeps running.

show prints the probe's lines unchanged, except for two kinds a machine can have a hundred of:
the local listeners and the abstract sockets are counted, one line each. An agent can reach
them all until its network is restricted, so the list says little about one agent's grants.
--all prints every line. Before the probe's lines, show says what is on for the agent: its kind,
its state in systemd, its network, telemetry and approvals, and the commands for its log.
--all prints the probe's lines and nothing else.

adopt takes an existing agent, by the command that starts it, and gives it a unit: the
sandbox, a timer that is not enabled, and a first run. It inspects nothing; it asks for facts,
and each can be given as an option in place of the question:
    --code DIR      the directory its code is in
    --copy          copy its code under /usr/local and run it from the copy, in place of
                    leaving the code where it is
    --in-place      leave its code where it is: what adopt does without --copy
    --user USER     run it as a user that exists, which adopt never alters, in place of the
                    user adopt creates for it, _nobby-agent-AGENT
    --ro PATH       a directory or file it reads, beside its code; may be given more than once
    --rw PATH       one it writes; may be given more than once
    --model SERVICE the model service it asks; --no-model for none
    --every WHEN    how often its timer runs it, as systemd writes it: hourly, daily, Mon..Fri 08:00
    --daemon        it is a daemon: it does not run and exit, as a gateway that listens
    --memory SIZE   the most memory a daemon agent may use, as systemd writes it: 2G
    --cgroup NAME   a daemon agent keeps the processes it starts in cgroups of its
                    own, and itself starts in the cgroup NAME
    --kind KIND     the kind of agent it is, for one the harness knows (hermes, openclaw). It is
                    stored in the unit, and no later command asks for it
    --keys SERVICE  once it runs, give it a key proxy token in place of its key for that
                    model service (nobby keys grant). It needs --kind;
                    --provider NAME when the agent calls the service by another name
    --network limited   its network is limited: it reaches this machine and the hosts on a list
                    of its own, which starts empty (nobby network). This is what Enter and --yes take
    --network open  its network is left as it is: it reaches any host
    --no-telemetry  for a daemon agent of a kind the harness has a plugin for (hermes): do
                    not install the plugin. Without it adopt asks, and Enter and --yes take yes
                    (nobby telemetry)
    --yes           write the unit without asking; --no-run starts nothing
    --preview       work out the unit and print it; write nothing, ask nothing, start nothing.
                    It requires no root. An option not given takes the value Enter takes
    --expect SHA256 write the unit only when the unit and the timer adopt would write have
                    this SHA-256, which --preview --json prints; otherwise write nothing
    --json          print one JSON document: with --preview the unit, its SHA-256 and the value
                    of every option; with --yes what was done (nobby_harness/change.py)
adopt and remove take --preview, --expect and --json (docs/design/desktop-operations.md).
A daemon agent gets a unit that keeps it running and no timer, and is started in place
of a first run (docs/daemon-agents.md). systemd restarts it whenever it exits, also
when it exits in order to be restarted; only a stop keeps it down.
The agent runs as a Unix user of its own. Its code and the directories it is granted stay
where they are, with their owner: for each one the agent's user cannot use, adopt writes a
systemd mount unit that maps the path's owner and group to the agent's, and the agent's unit
binds that mount over the path. On disk no owner, group or ACL changes. The agent cannot
change an entry there whose owner or group is another one; adopt counts those and prints them
first. The group root is not mapped: the owner's primary group is. A path that root owns is not mapped, and --rw for one is refused. When the filesystem
does not support such a mount, adopt removes what it wrote and names --copy and --user.
An agent whose code stays where it is gets an empty home directory it may write, in memory
and discarded when it stops, with only what the unit adds back inside it.
A path for --code, --ro or --rw with %, $, a backslash, a quotation mark, whitespace or a control
character in its name is refused, and so is one with a colon that needs such a mount: systemd
interprets these in a unit (unit_file.refuses).
A limited agent whose model service is on another machine has that service's host on its list
from the start. When that host is a name that resolves to a private address, which the egress
proxy refuses, adopt says so and says what to change. adopt says what the limit means for the
agent before it asks to write anything. When the limit cannot be applied, the agent is not
started.
It shows the unit it would write and asks before writing it. It moves no secret of the agent's;
its own client finds a model service through the unit. It changes nothing in the agent but what
it lists before it asks: a key proxy token (--keys), the egress proxy for a component
that has settings of its own, and the telemetry plugin. Each is done with the agent's own
command.

exec runs a command inside the sandbox of a running agent, as the agent's user, with the
agent's environment and in its working directory: the agent's own commands then see the agent
they manage. Root may run it, and so may the user the agent runs as. The command is not subject
to the unit's limits. The process entered is checked to belong to the agent's unit, and is held
by a pidfd while it is inspected; root enters the namespaces that were inspected, by open file
descriptors of them.

remove lists what it will delete and asks for a yes. It stops and disables the agent's
timer, stops the agent (and disables it, when it is a daemon), and removes its unit,
its timer, any drop-ins of the unit and its code. Nothing is deleted until systemd reports that
neither the agent nor its timer is running: when one could not be stopped, remove says so,
removes nothing, and exits with status 1.
Its Unix user is left, with or without --purge: the harness never deletes a user. A new agent
of the same name gets that user again.
Its settings and its state are left unless --purge is given. A model service and a secret
are never touched: it names the secrets the unit was granted, so that the owner can deal with
them.
The tokens of the key proxy that the agent was given (nobby keys) are revoked, with or
without --purge: a token authorizes requests to a model service with a key the proxy holds, and
it does not outlast the agent. They are revoked once the agent is stopped and before anything
is removed. When they cannot be revoked, remove says so, removes nothing, and exits with
status 1.
The harness's telemetry plugin, when the agent has it, is removed from the agent's own
directory first, as nobby telemetry off does. The rest of the agent's own directory is not
touched.
--yes asks nothing, for a script.

Run them as root. Exit status: for new with a run, and for run and show, the agent's own; 1 when
something could not be created, there is no such agent, or the answer was not yes; 2 when the
command line is wrong.
"""
import grp, ipaddress, os, pwd, re, shutil, signal, socket, stat, subprocess, sys, time, urllib.parse
from . import journal, model, paths, systemd_reload, unit_file, users

USAGE = __doc__.split('\n\n')[1]
NAME = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
# Names the harness uses itself for directories under the configuration and state roots. An agent
# with one of them would have the secrets, the model services, every agent's list of hosts or the
# usage logs as its own settings or state, and removing it with --purge would delete them.
# A directory the harness starts to use there is added here: a test reads the code for them.
RESERVED = {'private', 'models', 'hosts', 'harness', 'telemetry-backends', 'nobby-telemetry'}
UNITS = '/etc/systemd/system'                   # where an owner's own units go
UNIT_DIRS = None                                # for a test: the directories units are read from, the first being UNITS
def _dirs():
    """Where an agent's unit is read from: unit_file.UNIT_DIRS on an installed machine."""
    return UNIT_DIRS or UNITS
def packaged_said(name, unit):
    """What nobby remove says of an agent whose unit file is in no directory nobby writes in (docs/design/unit-location.md).
    "which a package installed" and the package query are said of a file under /usr/lib only."""
    lib = unit.startswith('/usr/lib/')
    return (f'the unit of the agent "{name}" is {unit}' + (', which a package installed' if lib else '') + f'. nobby deletes a unit in {UNITS} only. '
            'Nothing was removed. Remove that unit with what installed it.' + (f' To find the package that owns it: dpkg-query -S {unit}' if lib else ''))
def elsewhere(name, found, did='changed'):
    """What nobby remove says of an agent that has units of its name outside the directory nobby writes in
    (unit_file.others()). The paths are stated, and nothing about who wrote them."""
    one = len(found) == 1
    owned = [f for f in found if f.startswith('/usr/lib/')]
    return (f'the agent "{name}" has its unit in {UNITS}, and {"a unit" if one else "units"} of the same name {"is" if one else "are"} at {", ".join(found)}. '
            f'Removing the agent would leave {"that unit" if one else "those units"} in effect, without the limits its own unit and drop-ins set. '
            f'Nothing was {did}. Remove {"that unit" if one else "those units"} with what installed {"it" if one else "them"}, then run this command again.'
            + (f' To find the package that owns {"it" if one else "one"}: dpkg-query -S {owned[0]}' if owned else ''))

def check_units(out):
    """What nobby check reports of where the agents' units are -> 0. A unit of the same name elsewhere is a note."""
    noted = False
    try: names = unit_file.names(_dirs())
    except OSError: names = []
    for name in names:
        found = unit_file.others(name, _dirs())
        if found:
            noted = True
            print(f'note   the agent "{name}" has its unit in {UNITS}, which is the one in effect, and {", ".join(found)} {"has" if len(found) == 1 else "have"} '
                  f'the same name. A change to {"that file" if len(found) == 1 else "those files"}, as an upgrade of a package makes, does not change this agent, and '
                  f'nobby remove {name} is refused while {"it is" if len(found) == 1 else "they are"} there (nobby show {name})', file=out)
    if not noted: print('ok     no agent has a unit of its name in another directory', file=out)
    return 0

CODE = '/usr/local/share/nobby-agents'          # where an owner's own agents go
STARTERS = os.environ.get('NOBBY_HARNESS_STARTERS') or '/usr/share/nobby-agents-harness/starters'
LIBEXEC = '/usr/libexec/nobby-agents-harness'
RUN_AGENT = os.path.join(LIBEXEC, 'run-agent')    # starts a command the way the agent's unit does
USER = 'nobby-agents'
WAIT = 3                                        # seconds between starting a daemon agent and checking that it is active
NSENTER = '/usr/bin/nsenter'                    # by absolute path: it is never resolved through PATH
CGROUP = '/sys/fs/cgroup'                       # the cgroup v2 hierarchy
# exec: what runs first inside the sandbox, as the agent's user. It reads the agent's environment
# from the file descriptor whose number it is given, and executes the command with it.
# The program nobby exec starts inside the agent's namespaces, as the agent's user: it reads the environment of
# the agent's process from the file descriptor in argv[1], closes every other descriptor it was given (those of
# the namespaces), sets no_new_privs as the agent's unit has it (NoNewPrivileges=yes), and becomes the command.
# Without no_new_privs a set-user-ID program the agent can reach would run with its owner's privileges here,
# which it cannot in the agent's unit.
START = ('import ctypes, os, sys\n'
         'with os.fdopen(int(sys.argv[1]), "rb") as f: items = f.read().split(b"\\0")\n'
         'os.closerange(3, 4096)\n'
         'if ctypes.CDLL(None, use_errno=True).prctl(38, 1, 0, 0, 0) != 0: sys.exit("nobby exec: no_new_privs could not be set, so the command was not run")\n'
         'try: os.execvpe(sys.argv[2], sys.argv[2:], dict(i.split(b"=", 1) for i in items if b"=" in i))\n'
         'except OSError as e: sys.exit(f"nobby exec: {sys.argv[2]}: {e.strerror}")\n')

class Refused(Exception):
    """A precondition failed: something required is missing, or a path already exists. Nothing more is created."""

def starter(kind):
    """The one file of a starter -> (its path, its name). A starter is a directory in STARTERS that
    holds one file, the agent's initial code; @NAME@ in it becomes the agent's name."""
    d = os.path.join(STARTERS, kind)
    try: files = sorted(f for f in os.listdir(d) if not f.startswith('.') and os.path.isfile(os.path.join(d, f)))
    except OSError: files = []
    if len(files) != 1: raise Refused(f'there is no starter "{kind}" in {STARTERS}')
    return os.path.join(d, files[0]), files[0]

def unit_text(name, command, service, grants=None, user=USER, group=USER, state=True, code_note=None, workdir=None, stays=False, memory=None, groups=None, kind=None, mapped=None, home=None):
    """The unit of an agent. service: the model service it asks, as model.service() gives it, or
    None. grants: (option, path) pairs for the sandbox, in order; by default the agent's settings
    read-only and its state writable. state: whether systemd creates a state directory for it under the
    harness's state root, which only the service user can reach. code_note: one line saying where
    its code is and who can read it. stays: the agent is a daemon (docs/daemon-agents.md), so
    its unit keeps it running and lets it shut down on a stop; memory is then its memory limit.
    groups: the cgroup such an agent starts in when it manages cgroups of its own, or None.
    kind: the kind of agent it is, for one the harness knows, or None (agents.kind_of reads it).
    mapped: the lines idmap.lines() gives for an agent adopted in place whose directories are
    another user's, ([Unit] lines, [Service] lines), or None. home: the home directory such an
    agent is given in HOME, that of the owner of its directories, or None for the one of its user.
    The mode of the state directory is not set here: the package's drop-in for every agent unit
    sets it (units/agent-.service.d/20-nobby-state-directory.conf)."""
    state_folder, etc = paths.state(name), paths.etc(name)
    if grants is None: grants = [('--ro', etc), ('--rw', state_folder)]
    lines = ['[Unit]', f'Description=Agent: {name}']
    if mapped and mapped[0]:
        lines += [*unit_file.MAPPED_UNIT, *mapped[0]]
    lines += ['', '[Service]', 'Type=exec' if stays else 'Type=oneshot', f'User={user}', f'Group={group}']
    if mapped and mapped[1]:
        lines += [*unit_file.MAPPED_SERVICE, *mapped[1]]
    if home: lines.append(f'Environment=HOME={home}')
    if workdir: lines.append(f'WorkingDirectory={workdir}')
    lines += ['# The name its telemetry records carry.',
              f'Environment=NOBBY_AGENT={name}',
              *([f'Environment=NOBBY_AGENT_KIND={kind}'] if kind else []),
              f'Environment=NOBBY_AGENTS_CODE={CODE}', f'Environment=NOBBY_AGENTS_STATE={paths.STATE}', f'Environment=NOBBY_AGENTS_ETC={paths.ETC}']
    if state:
        lines += ['# The unit gets its own runtime directory, which the sandbox hides from the agent, and the one',
                  '# directory the agent may write. systemd creates both.',
                  f'RuntimeDirectory=nobby-agents/{name}', f'Environment=XDG_RUNTIME_DIR=/run/nobby-agents/{name}',
                  f'StateDirectory=nobby-agents/{name}']
    else:
        lines += ['# The unit gets its own runtime directory, which the sandbox hides from the agent. systemd creates it.',
                  f'RuntimeDirectory=nobby-agents/{name}', f'Environment=XDG_RUNTIME_DIR=/run/nobby-agents/{name}']
    lines += ['# What this agent may see beyond the read-only system, one line each. Add what it needs:',
              '#   --ro PATH      a directory or a file it may read',
              '#   --rw PATH      one it may write',
              '#   --tmp PATH     an empty directory it may write, discarded when it stops',
              '#   --model NAME   a model service it may call (nobby model list)',
              code_note or '# Its code is under /usr/local: its owner writes it, and of the agents only this one reads it.',
              f'ExecStart={LIBEXEC}/sandbox \\']
    if stays: lines.append('    --daemon \\')
    if groups: lines.append('    --cgroup \\')
    lines += [f'    {option} {path} \\' for option, path in grants]
    if service: lines.append(f'    --model {service["name"]} \\')
    lines.append(f'    -- {command}')
    lines.append('# The secrets this agent is granted, one LoadCredential= line each. A secret is a file in')
    lines.append(f'# {paths.etc("private")}, mode 600, that only root reads.')
    if service and service['key']:
        lines.append(f'LoadCredential={service["key"]}:{paths.etc("private", service["key"])}')
    lines.append(f'#LoadCredential=NAME:{paths.etc("private", "NAME")}')
    if stays:
        lines += ['# What it may use.', f'MemoryMax={memory}', 'NoNewPrivileges=yes',
                  '# It is a daemon. systemd restarts it whenever it exits, also when it exits in order to be',
                  '# restarted; a stop leaves it stopped, and gives it this long to shut down before killing',
                  '# the processes that remain.',
                  'Restart=always', 'RestartSec=5', 'TimeoutStopSec=90',
                  '# It may keep the processes it starts in its own cgroups (Delegate=). An agent that does not ignores this.',
                  'Delegate=yes']
        if groups: lines += ['# It starts in this cgroup, and the sandbox allows it to write the unit\'s own cgroup directory (--cgroup).',
                             f'DelegateSubgroup={groups}']
        lines += ['', '[Install]', 'WantedBy=multi-user.target', '']
    else:
        lines += ['# What it may use.', 'MemoryMax=512M', 'TimeoutStartSec=600', 'NoNewPrivileges=yes', '']
    return '\n'.join(lines)

def timer_text(name, every='hourly'):
    return '\n'.join(['[Unit]', f'Description=When the agent {name} runs', '', '[Timer]',
                      '# Other forms: OnCalendar=hourly, OnCalendar=daily, OnCalendar=Mon..Fri 08:00, or',
                      '# OnBootSec=2min with OnUnitActiveSec=15min for every 15 minutes. systemd.time(7).',
                      f'OnCalendar={every}', '# A run missed while the machine was off runs at the next boot (Persistent=).',
                      'Persistent=true', '', '[Install]', 'WantedBy=timers.target', ''])

_chown = os.chown        # tests replace it: they are not run as root

def _write(path, text, mode, owner=None):
    """A new file, never replacing an existing one (O_EXCL)."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), 'w') as f: f.write(text)
    os.chmod(path, mode)
    if owner: os.chown(path, *owner)

def _author():
    """The person who ran this through sudo, as (uid, gid), or None: the code is theirs to edit."""
    try: uid, gid = int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID'])
    except (KeyError, ValueError): return None
    return (uid, gid) if uid and os.geteuid() == 0 else None

def _run_agent(name, *command, capture=False):
    """Run the agent once, or a command as the agent -> (exit status, seconds), with its output here; or, with
    capture, (exit status, what it printed). With no command, as root: systemd starts the agent's own unit
    (run_unit.py). With a command, and as a user who is not root: the helper run-agent, in a transient unit."""
    tool = RUN_AGENT
    start = time.time()
    from . import agent_config, run_unit
    if not command and not capture and _root() and agent_config.asks_systemd(_dirs()):
        # The agent's own unit, started by systemd (docs/design/agent-configuration.md, decision 9). Not with the
        # directories of a test, which are not systemd's; and not for a user's own unit (run_unit.py).
        return run_unit.run(name), time.time() - start
    try: r = subprocess.run([tool, name] + (['--', *command] if command else []), stdout=subprocess.PIPE if capture else None, text=True)
    except OSError as e: raise Refused(f'{RUN_AGENT} could not be run ({e.strerror})') from None
    return (r.returncode, r.stdout) if capture else (r.returncode, time.time() - start)

def summary(text, name):
    """The probe's output for a person: every line as it is, but the local listeners and the
    abstract sockets counted, each kind on one line where its first line was. A line that says
    there are none, or that a table was not measured, is kept."""
    listeners, ports, sockets, out = {}, set(), 0, []
    for line in text.splitlines():
        w = line.split()
        if len(w) >= 4 and w[0] == 'listen':            # listen ADDRESS PORT reachable|refused|no-answer [ERROR]
            if not listeners: out.append(None)
            listeners[w[3]] = listeners.get(w[3], 0) + 1; ports.add(w[2])
        elif len(w) == 2 and w[0] == 'abstract' and w[1] not in ('none', 'not-measured'):
            if not sockets: out.append(False)
            sockets += 1
        else: out.append(line)
    counts = ', '.join(f'{n} {state}' for state, n in sorted(listeners.items(), key=lambda kv: (kv[0] != 'reachable', kv[0])))
    more = f'nobby show {name} --all lists them'
    return '\n'.join(f'listen {counts}, on {len(ports)} ports of this machine; {more}' if line is None
                     else f'abstract {sockets} sockets visible; {more}' if line is False else line for line in out) + ('\n' if out else '')

def new(name, kind, asked, run, out, user=None):
    def say(text=''): print(text, file=out, flush=True)
    unit, timer = os.path.join(UNITS, f'agent-{name}.service'), os.path.join(UNITS, f'agent-{name}.timer')
    code, etc = os.path.join(CODE, name), paths.etc(name)
    if unit_file.packaged(name, _dirs()): raise Refused(f'there is an agent "{name}" already: {unit_file.packaged(name, _dirs())}. Nothing was changed.')
    for path in (unit, timer, code):
        if os.path.lexists(path): raise Refused(f'there is an agent "{name}" already: {path}. Nothing was changed.')
    _unnamed(name)
    source, file = starter(kind)
    service = None
    if asked: service = model.service(asked)
    elif model.names(): service = model.service(model.names()[0])
    try:
        for d in (UNITS, CODE, paths.ETC): os.makedirs(d, 0o755, exist_ok=True)
        if not all(os.access(d, os.W_OK) for d in (UNITS, CODE, paths.ETC)): raise PermissionError
    except OSError: raise Refused(f'new writes in {UNITS}, {CODE} and {paths.ETC}. Run it as root.') from None

    # Its Unix user, before anything is written. One the owner names is only looked up.
    try:
        made = user is None
        if made: user = users.create(name, paths.state(name))
        uid, gid, group = users.resolve(user)
    except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was changed.') from None
    beside = users.agents_of(user, _dirs(), but=name)
    if beside:
        say(f'The user {user} also runs: {", ".join(beside)}. The kernel does not separate agents of one user')
        say('from each other: each can read the other\'s files and signal its processes.')
        say()
    opened = users.open_state_root() if user != users.SHARED else []

    # Its code: the person who ran sudo writes it, else root; the group of the agent's user reads and runs it; no other
    # user does, so an agent does not read the code of another (docs/design/agent-removal.md, decision 8). Through
    # release 0.8.6.1 both had mode 0755. A directory an earlier release made is not changed; nobby check notes it.
    author = _author()
    owner = author[0] if author else -1
    os.mkdir(code, 0o750); os.chmod(code, 0o750); _chown(code, owner, gid)
    with open(source) as f: text = f.read().replace('@NAME@', name)
    program = os.path.join(code, file)
    _write(program, text, 0o750); _chown(program, owner, gid)
    # Its settings: root writes them, and of the agents only this one's group reads them.
    os.makedirs(etc, 0o750, exist_ok=True); _chown(etc, 0, gid); os.chmod(etc, 0o750)
    _write(unit, unit_text(name, program, service, user=user, group=group), 0o644)
    _write(timer, timer_text(name), 0o644)
    try: reloaded = subprocess.run(['systemctl', 'daemon-reload'], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError): reloaded = False

    say(f'Created the agent "{name}":')
    say(f'  code      {program}' + ('    yours to edit, no sudo' if author else ''))
    say(f'  unit      {unit}')
    say(f'  timer     {timer}    not enabled')
    say(f'  user      {user}    ' + ('created for it; no other agent runs as it' if made and not beside else
                                       'the harness created it' if made else 'yours; the harness does not alter it'))
    say(f'  settings  {etc}/')
    say(f'  state     {paths.state(name)}/    created when it first runs')
    say(f'  model     {service["name"]}    the service it calls' if service
        else '  model     none: sudo nobby model add, then add --model NAME to its unit')
    if opened:
        say(); say(f'{opened[-1]} is now mode 0751, so that a user other than {users.SHARED} reaches its own state directory.')
        if len(opened) > 1: say(f'Before that, {len(opened) - 1} entr{"y" if len(opened) == 2 else "ies"} in it lost all access for other users.')
    if not reloaded:
        say(); say('systemctl daemon-reload failed, so systemd has not loaded the new unit. Run it, then: '
                   f'sudo nobby run {name}')
        return 1
    status = 0
    if run:
        say(); say('Ran it once, in its sandbox:')
        status, seconds = _run_agent(name)
        say(f'status {status}, {seconds:.1f} seconds')
    say()
    say(f'Edit the code, then:    sudo nobby run {name}')
    say(f'See what it can reach:  sudo nobby show {name}')
    say(f'Schedule it:            sudo systemctl enable --now agent-{name}.timer')
    return status

def _person():
    """The person who ran this through sudo -> (login, group, (uid, gid)), or None."""
    author = _author()
    if not author: return None
    try: return pwd.getpwuid(author[0]).pw_name, grp.getgrgid(author[1]).gr_name, author
    except KeyError: return None

def _home_of(uid):
    """The home directory of a UID, or None."""
    try: return pwd.getpwuid(uid).pw_dir.rstrip('/') or None
    except KeyError: return None

def _user_name(uid):
    try: return pwd.getpwuid(uid).pw_name
    except KeyError: return str(uid)

def _group_name(gid):
    try: return grp.getgrgid(gid).gr_name
    except KeyError: return str(gid)

def _home(login):
    """The home directory of a login, or None."""
    try: return pwd.getpwnam(login).pw_dir.rstrip('/') or None
    except KeyError: return None

def _share(folder, owner, group):
    """Make a copied code directory its owner's to edit and its group's to read, and no one else's:
    the group is the service user's, so the agent can read its code and other users of the
    machine cannot. A directory in someone's home often grants other users nothing, and a copy
    keeps the modes of what it was copied from. owner: (uid, gid) or None to leave it."""
    for root, dirs, names in os.walk(folder):
        for path in [root] + [os.path.join(root, n) for n in names]:
            if os.path.islink(path): continue
            # Without the set-user-ID, set-group-ID and sticky bits: chown() clears the first two, and the chmod()
            # below set them again from the mode read here, so a set-user-ID file of the directory that was
            # copied became one of the copy's new owner, which is root for a command run in root's own shell.
            mode = os.stat(path).st_mode & 0o777
            os.chown(path, owner[0] if owner else -1, group)
            os.chmod(path, (mode | (0o050 if os.path.isdir(path) else 0o040 | (0o010 if mode & 0o100 else 0))) & ~0o007)

def _hidden(path):
    """Whether the sandbox hides this path unless a unit adds it back."""
    roots = ['/home', '/srv', '/run', '/var/lib/nobby-agents', '/etc/nobby-agents', paths.STATE, paths.ETC]
    return any(path == r or path.startswith(r.rstrip('/') + '/') for r in roots)

def _ordered(grants):
    """The grants with every path after the paths it is inside. The sandbox applies them in
    order, and a directory listed after a path inside it would be mounted over that path: code left
    read-only inside a directory the agent may write would become writable. Nothing else is moved."""
    out = list(grants)
    for _ in range(len(out) ** 2 + 1):
        for i, (_, path) in enumerate(out):
            later = [j for j in range(i + 1, len(out)) if path != out[j][1] and path.startswith(out[j][1].rstrip('/') + '/')]
            if later:
                out.insert(later[-1], out.pop(i))
                break
        else: return out
    return out

def _paths(text, what):
    """'/a /b' -> ['/a', '/b'], each absolute, existing and without a character that is not written into a unit
    (unit_file.refuses). Raises ValueError saying which is not."""
    found = []
    for p in text.split():
        p = p.rstrip('/') or '/'
        if not os.path.isabs(p): raise ValueError(f'"{p}" does not begin with /')
        if unit_file.refuses(p): raise ValueError(unit_file.refuses(p))
        try: os.lstat(p)
        except PermissionError: raise ValueError(f'{p} cannot be examined by this user: a directory above it is closed to it. Run the command as root') from None
        except OSError: raise ValueError(f'there is no {p}') from None
        if p not in found: found.append(p)
    return found

def _leads_inside(host):
    """An address this host name resolves to that is a loopback or private address, which the
    egress proxy refuses (host_proxy); None when it resolves to none, or the name cannot be resolved."""
    from . import host_proxy
    try: found = [i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)]
    except OSError: return None
    return next((a for a in found if not host_proxy._outside(a)), None)

def adopt(name, command, given, out, stdin, err=None, flags=None):
    """nobby adopt AGENT. flags: the options of nobby_harness/change.py, --preview, --expect and --json."""
    from . import change
    todo = change.Run('adopt', out, err or sys.stderr, flags)
    try: status = _adopt(name, command, given, todo, stdin)
    except (Refused, model.Error) as e:
        if not todo.json: raise             # text mode: the caller prints it, as before these options existed
        return todo.refused(str(e))
    except change.Changed as e: return todo.refused(str(e), 'preview_changed')
    return status if todo.preview else todo.result(status)


def _adopt(name, command, given, todo, stdin):
    from . import change, json_document as jd
    out = todo.out
    if todo.preview: given = {**given, 'yes': True}          # a preview asks nothing: an option not given takes its default
    def say(text=''): print(text, file=out, flush=True)
    def ask(prompt, default=None):
        out.write(f'{prompt} [{default}]: ' if default else f'{prompt}: '); out.flush()
        line = stdin.readline()
        if not line: raise Refused('there was no answer. Nothing was written.')
        return line.strip() or default or ''
    def asked(key, prompt, default, check):
        """An option when it was given, else the answer to a question, repeated when the answer is invalid."""
        if given.get(key) is not None or given.get('yes'):
            # --yes with a fact not given: what pressing Enter at its question would have given.
            try: return check(given[key] if given.get(key) is not None else default or '')
            except ValueError as e: raise Refused(f'{e}. Nothing was written.') from None
        for _ in range(3):
            try: return check(ask(prompt, default))
            except ValueError as e: say(f'  {e}')
        raise Refused('there was no usable answer. Nothing was written.')

    unit, timer, dest = os.path.join(UNITS, f'agent-{name}.service'), os.path.join(UNITS, f'agent-{name}.timer'), os.path.join(CODE, name)
    if unit_file.packaged(name, _dirs()): raise Refused(f'there is an agent "{name}" already: {unit_file.packaged(name, _dirs())}. Nothing was changed.')
    for path in (unit, timer, dest):
        if os.path.lexists(path): raise Refused(f'there is an agent "{name}" already: {path}. Nothing was changed.')
    _unnamed(name)
    if not os.path.isabs(command[0]): raise Refused(f'the command begins with a full path, such as /usr/bin/python3: "{command[0]}" does not.')
    try: os.stat(command[0])
    except PermissionError: raise Refused(f'{command[0]} cannot be examined by this user: a directory above it is closed to it. Run the command as root.') from None
    except OSError: raise Refused(f'there is no {command[0]}.') from None
    for word in command:
        if not word or any(ch.isspace() for ch in word) or any(c in word for c in '"\'\\%$'):
            raise Refused('an argument of the command contains a space, a quote, a backslash, a percent sign or a dollar sign, which adopt does not write into a unit: systemd interprets % and $ in ExecStart=. Put the command in a small script and give that.')
    if not todo.preview:                                     # a preview writes nothing and requires no root
        try:
            for d in (UNITS, CODE, paths.ETC): os.makedirs(d, 0o755, exist_ok=True)
            if not all(os.access(d, os.W_OK) for d in (UNITS, CODE, paths.ETC)): raise PermissionError
        except OSError: raise Refused(f'adopt writes in {UNITS}, {CODE} and {paths.ETC}. Run it as root.') from None

    # 1. Where its code is: by default the directory of the last argument of the command that is a file.
    # An argument in a directory closed to this user (a preview without root) cannot be told from
    # an argument that is no file: the default would differ from the one root computes, so it is refused.
    files = []
    for w in command:
        if not os.path.isabs(w): continue
        try:
            if stat.S_ISREG(os.stat(w).st_mode): files.append(w)
        except PermissionError: raise Refused(f'{w} cannot be examined by this user: a directory above it is closed to it. Run the command as root.') from None
        except OSError: pass
    def directory(text):
        found = _paths(text, 'code')
        if len(found) != 1 or not os.path.isdir(found[0]): raise ValueError('that is not one directory')
        return found[0]
    code = asked('code', 'The directory its code is in', os.path.dirname(files[-1]) if files else None, directory)

    # 2. Its code stays where it is unless --copy is given: no question is asked (docs/design/agent-identity.md, decision 15).
    copy = bool(given.get('copy'))
    # Its user: one of its own, which is created when the unit is written, or one the owner
    # names. What would make that fail is found now, before the other questions.
    own, group, gid, uid = given.get('user'), None, None, None
    try:
        if own is None: users.check(name)
        else: uid, gid, group = users.resolve(own)
    except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was written.') from None
    user = own or users.default(name)
    fresh = own is None and not users.exists(user)         # whether the apply creates the user: the step create_user
    if own is None and users.exists(user): uid, gid, group = users.resolve(user)      # the harness created it for an agent of this name, removed since

    # 3. What else it reads and what it writes.
    ro = asked('ro', 'Other directories or files it reads, with spaces between (empty for none)', None, lambda t: _paths(t, 'reads'))
    rw = asked('rw', 'Directories or files it writes, with spaces between (empty for none)', None, lambda t: _paths(t, 'writes'))

    # 4. The model service it asks.
    there = model.names()
    def which(text):
        text = text.strip()
        if text in ('', 'none'): return None
        try: return model.service(text)
        except model.Error as e: raise ValueError(str(e)) from None
    if given.get('model') is not None: service = asked('model', '', None, which)
    elif there: service = asked('model', f'The model service it calls: {", ".join(there)}, or none', there[0], which)
    else: service = None

    # 5. Whether it is scheduled or a daemon, and for a daemon, its memory limit.
    def kind(text):
        text = text.strip().lower()
        if text in ('scheduled', 'sched'): return False
        if text == 'daemon': return True
        raise ValueError('answer "scheduled" or "daemon"')
    def size(text):
        text = text.strip()
        if not re.fullmatch(r'[1-9][0-9]*[KMGT]|infinity', text): raise ValueError('give a size in systemd syntax, such as 512M or 2G')
        return text
    stays = asked('stays', 'Is it scheduled, to run and exit, or a daemon, which keeps running? "scheduled" or "daemon"', 'scheduled', kind)
    if stays and given.get('every') is not None: raise Refused('a daemon agent has no timer: --every does not go with --daemon. Nothing was written.')
    if not stays and given.get('memory') is not None: raise Refused('--memory is for a daemon agent. Nothing was written.')
    memory = asked('memory', 'The most memory it may use', '2G', size) if stays else None
    groups = given.get('groups')
    if groups is not None and not stays: raise Refused('--cgroup is for a daemon agent. Nothing was written.')
    if groups is not None and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', groups): raise Refused('a cgroup name is letters, digits, "_", "-" and ".". Nothing was written.')
    # Its network: limited to this machine and a list of its own, unless the person says open.
    def net(text):
        text = text.strip().lower()
        if text in ('limited', 'l'): return True
        if text in ('open', 'o'): return False
        raise ValueError('answer "limited" or "open"')
    if given.get('net') is None and not given.get('yes'):
        say('Its network can be limited: it then reaches this machine and the hosts on its own list,')
        say('which starts empty (nobby network). Open, it reaches any host.')
    limited = asked('net', 'Its network, "limited" or "open"', 'limited', net)
    # A token of the key proxy in place of its key (nobby keys grant). What can be known to be wrong is found now, before anything is written.
    keys, kind = given.get('keys'), given.get('as')
    if keys is not None and kind is None:
        raise Refused('--keys SERVICE needs --kind KIND, the kind of agent it is. Nothing was written.')
    recipe = None
    if kind is not None:
        from . import agents
        if kind not in agents.names(): raise Refused(f'the harness does not support the agent kind "{kind}". It supports: {", ".join(agents.names())}. Nothing was written.')
        recipe = agents.recipe(kind)
    # A model service on another machine is a host the limited agent has to reach: it starts on the list.
    listed, private = [], None
    if limited and service:
        url = urllib.parse.urlsplit(service['url']); host = (url.hostname or '').lower()
        try: here, named = ipaddress.ip_address(host).is_loopback, False
        except ValueError: here, named = host == 'localhost', True
        if not here: listed = [host if url.port in (None, 443, 80) else f'{host}:{url.port}']
        if not here and named: private = _leads_inside(host)      # the one DNS lookup adopt makes
    if keys is not None:
        if not stays: raise Refused('--keys is for a daemon agent: its own commands are run inside it while it runs. Nothing was written.')
        from . import keys_cli
        try: keys_cli.ready(keys, kind, command, given.get('provider'))
        except keys_cli.Refused as e: raise Refused(f'{e}. Nothing was written.') from None

    # Telemetry from inside it, for a kind the harness has a plugin for. Asked now, turned on once it runs.
    telemetry, plugin = False, None
    offered = recipe is not None and bool(getattr(recipe, 'PLUGIN', None)) and stays
    if offered:
        home = recipe.plugin_home([('--rw', p) for p in rw])
        plugin = os.path.join(home, *recipe.plugin_parts()) if home else None
    if plugin:
        def yes(text):
            text = text.strip().lower()
            if text in ('yes', 'y'): return True
            if text in ('no', 'n'): return False
            raise ValueError('answer "yes" or "no"')
        if given.get('telemetry') is None and not given.get('yes'):
            say(f'The harness has a plugin for {recipe.SUMMARY}. It sends a span for each turn, model call and tool call to')
            say(f'the OTLP endpoint on this machine, and no content. It is copied into {plugin},')
            say('which the agent then sees read-only (nobby telemetry).')
        telemetry = asked('telemetry', 'Telemetry from inside it, "yes" or "no"', 'yes', yes)
    not_yet = lambda: say(f'Telemetry from inside it is not on yet:  sudo nobby telemetry on {name}') if telemetry else None

    # 6. Its schedule, for a scheduled one.
    def when(text):
        text = ' '.join(text.split())
        if not text or '\n' in text: raise ValueError('give a schedule in systemd calendar syntax: hourly, daily, Mon..Fri 08:00')
        return text
    every = None if stays else asked('every', 'How often its timer runs it, as systemd writes it', 'hourly', when)

    # What each option resolved to, for a preview: the value, and whether the owner gave it.
    def value(key, got): return {'value': got, 'source': 'given' if given.get(key) is not None else 'default'}
    values = {'code': value('code', code), 'copy': value('copy', copy), 'user': value('user', user), 'ro': value('ro', list(ro)), 'rw': value('rw', list(rw)),
              'model': value('model', service['name'] if service else None), 'mode': value('stays', 'daemon' if stays else 'scheduled'), 'memory': value('memory', memory),
              'cgroup': value('groups', groups), 'network': value('net', 'limited' if limited else 'open'), 'every': value('every', every), 'kind': value('as', kind),
              'keys': value('keys', keys), 'telemetry': value('telemetry', bool(telemetry)), 'run': value('run', given.get('run', True))}

    etc = paths.etc(name)
    if copy:
        inside = lambda p: dest + p[len(code):] if p == code or p.startswith(code + '/') else p
        command, ro, rw = [inside(w) for w in command], [inside(p) for p in ro], [inside(p) for p in rw]
        grants = [('--ro', etc), ('--rw', paths.state(name))]
        text = unit_text(name, ' '.join(command), service, _ordered(grants + [('--ro', p) for p in ro if p != dest] + [('--rw', p) for p in rw]),
                         user=user, group=group or user, stays=stays, memory=memory, groups=groups, kind=kind, workdir=dest,
                         code_note=f'# Its code was copied from {code}.\n# The copy is under /usr/local: its owner writes it, and of the agents only this one reads it.')
    else:
        # In place. What its user cannot use of what it is granted gets an ID-mapped mount each
        # (idmap.plan). The user may not exist yet: then no path is its own, and its UID and GID
        # are in no line of the agent's unit.
        from . import idmap
        used = [('--ro', code)] + [('--ro', p) for p in ro if p != code] + [('--rw', p) for p in rw]
        try: mounts, closed = idmap.plan(used, uid if uid is not None else -1, gid if gid is not None else -1)
        except idmap.Refused as e: raise Refused(f'{e}. Nothing was written.') from None
        # Its home: that of the owner of its code, so that its tools find their files where they
        # were. Empty and writable, in memory, with only what the unit adds back inside it.
        owner = idmap.owner(code)
        home = _home_of(owner[0]) if owner and owner[0] else None
        if home and unit_file.refuses(home): raise Refused(f'{unit_file.refuses(home)}: it is the home directory of the owner of {code}. Nothing was written.')
        grants = [('--ro', etc)] + ([('--tmp', home)] if home and _hidden(home) and os.path.isdir(home) else []) + ([('--ro', code)] if _hidden(code) else [])
        text = unit_text(name, ' '.join(command), service, _ordered(grants + [('--ro', p) for p in ro if p != code] + [('--rw', p) for p in rw]),
                         user=user, group=group or user, state=False, workdir=code, stays=stays, memory=memory, groups=groups, kind=kind,
                         mapped=idmap.lines(name, mounts, closed), home=home if home and (own is None or home != _home(own)) else None,
                         code_note=f'# Its code is where it was, {code}.\n'
                                   '# /home, /srv and /run are empty for it but for what is added back here. Its own home is\n'
                                   '# an empty directory it may write, in memory.')

    say(); say(f'The unit it would have, {unit}:'); say()
    for line in text.splitlines(): say(f'    {line}')
    say()
    if not copy and mounts:
        say(f'It runs as {user}. These stay where they are, with their owner, and are mounted for it with that owner mapped to {user}:')
        for path, o, g in mounts:
            say(f'  {path}    owned by {_user_name(o)}, group {_group_name(g)}')
            count, first = idmap.foreign(path, o, g)
            if count:
                say(f'    {count} entr{"y" if count == 1 else "ies"} there {"has" if count == 1 else "have"} another owner or group. The agent cannot change {"it" if count == 1 else "them"}, and it reads one that another user owns only where every user can:')
                for p in first: say(f'      {p}')
        say()
    if limited:
        say('Its network will be limited: it reaches this machine, and no other machine but the hosts on its list.')
        if listed: say(f'  Its list starts with the host of the model service {service["name"]}: {listed[0]}')
        if private:
            say(f'  That name resolves to a private address, {private}. The egress proxy refuses such a name, so the')
            say(f'  agent gets no response from {service["name"]}. Name the service by its numeric address in')
            say(f'  {service["source"]}, then add that address to the list:  sudo nobby network allow {name} ADDRESS')
        elif service: say(f'  The model service {service["name"]} is on this machine, so it is reachable.')
        if keys is not None: say(f'  It calls {keys} through the key proxy, which is on this machine, so that model is reachable.')
        if not service and keys is None:
            say('  It is given no model service here. If it calls one on another machine with its own key, it gets no')
            say('  response until that host is on its list, or until it is given a key proxy token (--keys SERVICE, with --kind KIND).')
        if recipe is not None and hasattr(recipe, 'network'): say(f'  {recipe.SUMMARY} has a component that reads the egress proxy from its own settings: they are set once it runs.')
        if recipe is not None and getattr(recipe, 'RESOLVER', False): say(f'  DNS is allowed for it, as {recipe.SUMMARY} needs.')
        say('  To find the hosts it needs, allow every host for a day, then see which it requested:')
        say(f'      sudo nobby network watch {name}        nobby network show {name}')
    else:
        say(f'Its network will be open: it reaches any host. To limit it later:  sudo nobby network limit {name}')
    if telemetry: say(f'Telemetry from inside it will be turned on once it runs: the plugin is copied into {plugin}, which it then sees read-only.')
    elif offered and not plugin: say(f'Telemetry from inside it is not offered: {recipe.SUMMARY}\'s own directory is not among the directories it writes (--rw).')
    # What adopt does, in order, and the hash of the whole plan: the unit and timer text, the mounts, the network policy
    # with its hosts, and each effect. With --expect, a plan that is not the one previewed is refused here, before
    # anything is printed or written (nobby_harness/change.py).
    planned = [{'path': path, 'owner': _user_name(o), 'group': _group_name(g)} for path, o, g in (mounts if not copy else [])]
    effects = ([{'effect': 'create_user', 'detail': user}] if fresh else []) + ([{'effect': 'copy_code', 'detail': dest}] if copy else [])
    if planned: effects.append({'effect': 'start_mounts', 'detail': '1 mount unit' if len(planned) == 1 else f'{len(planned)} mount units'})
    effects.append({'effect': 'write_unit', 'detail': unit})
    if limited: effects.append({'effect': 'limit_network', 'detail': ', '.join(listed) or None})
    if given.get('run', True): effects.append({'effect': 'start' if stays else 'run_once', 'detail': f'agent-{name}.service'})
    if keys is not None: effects.append({'effect': 'grant_key', 'detail': keys})
    if telemetry: effects.append({'effect': 'telemetry_on', 'detail': plugin})
    network = {'policy': 'limited' if limited else 'open', 'hosts': list(listed), 'private_address': private}
    def hashed(text, planned):
        return change.plan('adopt', files=[(unit, text)] + ([] if stays else [(timer, timer_text(name, every))]), mounts=planned, network=network, effects=effects)
    sha = hashed(text, planned)
    todo.check(sha)
    if todo.preview:
        from . import agents as kinds
        described = []
        for entry, (path, o, g) in zip(planned, mounts if not copy else []):
            entry = dict(entry, foreign_count=None, foreign_first=None)
            if os.access(path, os.R_OK | os.X_OK): entry['foreign_count'], entry['foreign_first'] = idmap.foreign(path, o, g)
            described.append(entry)
        return todo.document({'values': jd.ok(**values, choices={'model': model.names(), 'kind': kinds.names()}),
                              'unit': jd.ok(path=unit, text=text, timer_path=None if stays else timer, timer_text=None if stays else timer_text(name, every), sha256=sha),
                              'mounts': jd.ok(mounts=described),
                              'network': jd.ok(**network),
                              'effects': jd.ok(effects=effects)})
    if not given.get('yes'):
        say()
        if not ask('Write it? [y/N]').lower().startswith('y'):
            say(); say('Nothing was written.')
            return 1
    author, opened = _author(), []
    if copy:
        # Its user first: when it cannot be created, nothing has been written.
        try:
            if own is None: users.create(name, paths.state(name))
            _, gid, group = users.resolve(user)
        except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was written.') from None
        beside = users.agents_of(user, _dirs(), but=name)
        if beside:
            say(); say(f'The user {user} also runs: {", ".join(beside)}. The kernel does not separate agents of one user')
            say('from each other: each can read the other\'s files and signal its processes.')
        if user != users.SHARED: opened = users.open_state_root()
        shutil.copytree(code, dest, symlinks=True)
        try: _share(dest, author, gid)
        except PermissionError: pass                    # not root: left as it was copied
        # Its settings: root writes them, and of the agents only this one's group reads them.
        os.makedirs(etc, 0o750, exist_ok=True); _chown(etc, 0, gid); os.chmod(etc, 0o750)
    else:
        # In place. Its user first; then the mounts, which are the test of whether the filesystem
        # supports them. When one fails, the mount units are removed and nothing else was written.
        try:
            if own is None: users.create(name, home or '/nonexistent')
            uid, gid, group = users.resolve(user)
        except users.Refused as e: raise Refused(f'{str(e).rstrip(".")}. Nothing was written.') from None
        beside = users.agents_of(user, _dirs(), but=name)
        if beside:
            say(); say(f'The user {user} also runs: {", ".join(beside)}. The kernel does not separate agents of one user')
            say('from each other: each can read the other\'s files and signal its processes.')
        try: mounts, closed = idmap.plan(used, uid, gid)
        except idmap.Refused as e: raise Refused(f'{e}. Nothing was written.') from None
        if mounts:
            try: failed = idmap.start(idmap.write(name, mounts, uid, gid), [idmap.where(name, n) for n in range(1, len(mounts) + 1)], mounts, uid, gid)
            except (idmap.Refused, OSError) as e: failed = ('the mount units', getattr(e, 'strerror', None) or str(e))
            if failed:
                idmap.remove(name); _systemctl('daemon-reload')
                kept = [os.path.basename(f) for f in idmap.of(name)]          # a mount that did not stop keeps its unit
                why = failed[1] or 'systemd gave no reason'
                raise Refused(f'the ID-mapped mount {failed[0]} could not be made: {why}. ' + ('' if 'does not support' in why else 'The filesystem of the path may not support such a mount. ') +
                              (f'These mount units could not be stopped and remain: {", ".join(kept)}. No unit was written for the agent. ' if kept and all(idmap.stopped(f) is False for f in idmap.of(name)) else
                               f'These mount units remain: {"; ".join(idmap.why_left(f) for f in idmap.of(name))}. No unit was written for the agent. ' if kept else
                               'The mount units were removed, and no unit was written for the agent. ') + f'The alternatives: --copy, which runs it from a copy of its code; '
                              f'--user {_user_name(mounts[0][1])}, which runs it as the owner of its directories, with no separation from that user')
        text = unit_text(name, ' '.join(command), service, _ordered(grants + [('--ro', p) for p in ro if p != code] + [('--rw', p) for p in rw]),
                         user=user, group=group, state=False, workdir=code, stays=stays, memory=memory, groups=groups, kind=kind,
                         mapped=idmap.lines(name, mounts, closed), home=home if home and (own is None or home != _home(own)) else None,
                         code_note=f'# Its code is where it was, {code}.\n'
                                   '# /home, /srv and /run are empty for it but for what is added back here. Its own home is\n'
                                   '# an empty directory it may write, in memory.')
        os.makedirs(etc, 0o750, exist_ok=True); _chown(etc, 0, gid); os.chmod(etc, 0o750)
    if fresh: todo.step('create_user')
    if not copy and mounts: todo.step('start_mounts')
    # The unit that is written is the unit that was previewed: for an agent in place its text was
    # computed again above, with the user that now exists.
    final = hashed(text, [{'path': path, 'owner': _user_name(o), 'group': _group_name(g)} for path, o, g in (mounts if not copy else [])])
    if todo.expect is not None and final != todo.expect:
        # The user did not exist at the preview and the unit computed with it is another. What was made before
        # this comparison is stated: a user is never deleted (docs/design/agent-identity.md, decision 17).
        remains = ([f'the user {user}, which was created'] if fresh else []) + ([f'the directory {etc}'] if os.path.isdir(etc) else []) + ([f'the copy of its code, {dest}'] if copy and os.path.isdir(dest) else [])
        if not copy:
            idmap.remove(name); _systemctl('daemon-reload')
            remains += [f'the mount unit {f} ({idmap.why_left(f)})' for f in idmap.of(name)]
        raise change.Changed(f'the change is not the one that was previewed: its SHA-256 is {final}, and --expect gave {todo.expect}. The unit computed after its user '
                             f'existed is another than the one previewed. No unit was written' + ('' if copy or idmap.of(name) else ', and the mount units that were made are removed') + '. '
                             + (f'These remain: {"; ".join(remains)}. ' if remains else 'Nothing else was made. ') + 'Preview it again.')
    _write(unit, text, 0o644)
    if not stays: _write(timer, timer_text(name, every), 0o644)
    todo.step('write_unit')
    reloaded = _systemctl('daemon-reload')
    todo.step('daemon_reload', 'done' if reloaded else 'failed', None if reloaded else 'systemctl daemon-reload failed, so systemd has not loaded the new unit.')

    say(); say(f'The agent "{name}" has a unit:')
    say(f'  runs as   {user}' + ('    yours; the harness does not alter it' if own else '    a user of its own, created for it'))
    if not copy and mounts: say(f'  mounts    {len(mounts)}, each a systemd mount unit under {UNITS}: ' + ', '.join(path for path, _, _ in mounts))
    say(f'  code      {dest if copy else code}' + ('    a copy; the first one is not touched' if copy else '    where it was'))
    say(f'  unit      {unit}')
    say('  starts    at boot once it is enabled; it is not enabled' if stays else f'  timer     {timer}    {every}, not enabled')
    say(f'  model     {service["name"]}' if service else '  model     none')
    if opened:
        say(); say(f'{opened[-1]} is now mode 0751, so that a user other than {users.SHARED} reaches its own state directory.')
        if len(opened) > 1: say(f'Before that, {len(opened) - 1} entr{"y" if len(opened) == 2 else "ies"} in it lost all access for other users.')
    if not reloaded:
        say(); say(f'systemctl daemon-reload failed, so systemd has not loaded the new unit. Run it, then: sudo nobby run {name}')
        return 1
    if limited:
        from . import hosts_cli
        say()
        try: failed = hosts_cli.limit(name, listed, False, out, kind=kind, own=False)
        except (hosts_cli.Refused, hosts_cli.config.ConfigError) as e:
            say(f'Its network could not be limited: {e}'); failed = 1
        if failed:
            say(); say('It has its unit and was not started, so that it does not run with an open network.')
            say(f'Once that is fixed:  sudo nobby network limit {name}    then    sudo nobby run {name}')
            todo.step('limit_network', 'failed', 'Its network could not be limited. It has its unit and was not started, so that it does not run with an open network.')
            return 1
        todo.step('limit_network')
    own = limited and recipe is not None and hasattr(recipe, 'network')
    if stays:
        service = f'agent-{name}.service'
        if given.get('run', True):
            say(); say('Started it, in its sandbox:')
            started = _systemctl('start', service)
            if started: time.sleep(WAIT)
            if not (started and _systemctl('is-active', '--quiet', service)):
                _systemctl('stop', service)          # or systemd would restart it every five seconds
                say('It is not running, and was stopped so that systemd does not restart it in a loop.')
                todo.step('start', 'failed', 'It is not running, and was stopped so that systemd does not restart it in a loop.')
                say(); say('An agent in the sandbox often fails at first on a directory or file that was not granted.')
                say(f'Its log:                sudo journalctl -u {service} -n 50')
                say(f'See what it can reach:  sudo nobby show {name}')
                say(f'Grant it a path:        sudo nobby paths add {name} --ro PATH    (--rw PATH for one it writes)')
                say(f'then:                   sudo systemctl start {service}')
                return 1
            say(f'It is still running after {WAIT} seconds.')
            todo.step('start')
            if keys is not None:
                say()
                try: keys_cli.grant(name, keys, kind, None, given.get('provider'), out, command=command)
                except keys_cli.NotUp as e:
                    say(f'It is adopted, and {e}'); not_yet(); todo.step('grant_key', 'failed', f'It is adopted, and {e}'); return 1
                except (keys_cli.Refused, keys_cli.config.ConfigError, model.Error) as e:
                    say(f'It is adopted and runs, with the key it had: it was not given a token. {e}')
                    say(f'To try again:  sudo nobby keys grant {name} {keys}')
                    not_yet(); todo.step('grant_key', 'failed', f'It is adopted and runs, with the key it had: it was not given a token. {e}'); return 1
                todo.step('grant_key')
            if own:
                say()
                try: hosts_cli.settle(name, kind, out, command=command)
                except hosts_cli.NotUp as e:
                    say(str(e)); not_yet(); return 1
                except (hosts_cli.Refused, hosts_cli.config.ConfigError) as e:
                    say(f'It is adopted, runs and is limited. {recipe.SUMMARY}\'s own component was not configured for the egress proxy, and reaches no other machine: {e}')
                    say(f'To try again:  sudo nobby network limit {name}')
                    not_yet(); return 1
            if telemetry:
                say()
                from . import telemetry_cli
                try: failed = telemetry_cli.on(name, kind, out)
                except telemetry_cli.Refused as e:
                    say(f'It is adopted and runs. Telemetry from inside it was not turned on: {e}')
                    say(f'To try again:  sudo nobby telemetry on {name}'); failed = 1
                todo.step('telemetry_on', 'failed' if failed else 'done', 'Telemetry from inside it was not turned on.' if failed else None)
                if failed: return 1
        else:
            if own: say(); say(f'Once it runs, configure {recipe.SUMMARY}\'s own component for the egress proxy:  sudo nobby network limit {name}')
            if telemetry: say(); say(f'Once it runs, turn on telemetry from inside it:  sudo nobby telemetry on {name}')
        say()
        say(f'Start it now and at every boot:               sudo systemctl enable --now {service}')
        say(f'Follow its log:                               sudo journalctl -u {service} -f')
        say(f'See what it can reach:                        sudo nobby show {name}')
        say('What started it before, its own unit or a cron line, still exists. Remove that once this one works.')
        return 0
    status = 0
    if given.get('run', True):
        say(); say('Ran it once, in its sandbox:')
        status, seconds = _run_agent(name)
        say(f'status {status}, {seconds:.1f} seconds')
        todo.step('run_once', 'failed' if status else 'done', f'Its first run in the sandbox ended with exit status {status}.' if status else None)
        if status:
            say(); say('A first run in the sandbox often fails on a directory or file that was not granted.')
            say(f'See what it can reach:  sudo nobby show {name}')
            say(f'Grant it a path:        sudo nobby paths add {name} --ro PATH    (--rw PATH for one it writes)')
            say(f'then:                   sudo nobby run {name}')
            return status
    say()
    say(f'Run it again:           sudo nobby run {name}')
    say(f'See what it can reach:  sudo nobby show {name}')
    say(f'Schedule it:            sudo systemctl enable --now agent-{name}.timer')
    say(f'What started it before, a cron line or another unit, still exists. Remove that once this one works.')
    return status

def agent_process(main, proc='/proc'):
    """The agent's own process under a unit's main process: the first process, following first
    children, that is not bwrap or the sandbox script. None when there is none."""
    def comm(pid):
        try:
            with open(f'{proc}/{pid}/comm') as f: return f.read().strip()
        except OSError: return None
    def children(pid):
        try:
            with open(f'{proc}/{pid}/task/{pid}/children') as f: return f.read().split()
        except OSError: return []
    pid = str(main)
    for _ in range(8):
        name = comm(pid)
        if name is None: return None
        if name not in ('bwrap', 'sandbox'): return int(pid)
        below = children(pid)
        if not below: return None
        pid = below[0]
    return None

# The namespaces of the sandbox that are entered. cgroup: libexec/sandbox gives the agent a cgroup namespace of its own,
# unless its unit has --cgroup, and then the namespace entered is the machine's, which changes nothing. The command's
# process is written into the agent's cgroup before nsenter starts (inside()), so its cgroup is in the namespace it enters.
# Not entered: the user namespace, for root (docs/design/agent-configuration.md, "Not implemented"), and the network
# namespace, which the sandbox does not unshare.
SPACES = ('mount', 'pid', 'ipc', 'uts', 'cgroup')

def enter_argv(pid, spaces, uid, gid, caller):
    """The nsenter command that enters the sandbox of process pid, which runs as uid and gid, for
    a caller with that effective uid. spaces: {the name of a namespace: a file descriptor open
    on it}. Anyone but root and the agent's user is refused.

    Root enters and becomes the agent's user. For root the namespaces are named by those file
    descriptors and never by the PID, so that the sandbox entered is the one that was
    inspected: a reused PID matters most when the caller is root.

    The agent's user enters through the sandbox's own user namespace, and for that the process
    is named by its PID. The sandbox's user namespace lies inside another, which owns the
    other namespaces; they can be entered together with it, as nsenter does for a process it is
    given, and not one after the other, as it does for files. The process was held by a pidfd and confirmed
    alive a moment before, and this caller gains nothing by entering a process of its own."""
    def of(name): return f'--{name}=/proc/self/fd/{spaces[name]}'
    if caller == 0: return [NSENTER] + [of(n) for n in SPACES] + ['--setuid', str(uid), '--setgid', str(gid)]
    if caller == uid: return [NSENTER, '--target', str(pid), '--user', '--preserve-credentials'] + [f'--{n}' for n in SPACES]
    raise Refused('only root and the user the agent runs as can run a command inside it')

def _of_unit(pid, unit, proc='/proc'):
    """The cgroup path of a process when it is one of a unit's: its cgroup is the unit's, or a
    descendant of it. None when it is not, or when that cannot be read."""
    try:
        group = subprocess.run(['systemctl', 'show', unit, '-p', 'ControlGroup', '--value'], capture_output=True, text=True).stdout.strip()
        with open(f'{proc}/{pid}/cgroup') as f: mine = [line.strip().split(':', 2)[2] for line in f if line.startswith('0::')]
    except (OSError, IndexError): return None
    return mine[0] if group and mine and (mine[0] == group or mine[0].startswith(group.rstrip('/') + '/')) else None

def _login():
    """The login of the person who ran this command: the one sudo was run by, for root."""
    name = os.environ.get('SUDO_USER') if os.geteuid() == 0 else None
    if name: return name
    # pkexec sets PKEXEC_UID, SUDO_UID and SUDO_GID and not SUDO_USER (docs/trials/desktop-operations.md).
    if os.geteuid() == 0 and os.environ.get('PKEXEC_UID', '').isdigit():
        try: return pwd.getpwuid(int(os.environ['PKEXEC_UID'])).pw_name
        except KeyError: pass
    try: return pwd.getpwuid(os.getuid()).pw_name
    except KeyError: return str(os.getuid())

def inside(name, command, input=None, capture=False):
    """exec: run a command inside the sandbox of a running agent, as its user, with its environment
    and in its working directory. The exit status is the command's. input: text for the command to read.
    capture: -> (the status, what it said), with nothing shown.

    The agent's environment is the agent's to set, so it is given to the command and to nothing
    before it. nsenter runs with the caller's own environment, by its full path: run with the
    agent's, root would resolve nsenter through the agent's PATH and load what the agent's
    LD_PRELOAD names. The environment goes in as an open file that is in memory only, never as
    command-line arguments, where a key in it could be read by other users.

    Run by root, the command's process is written into the cgroup of the agent's process before
    nsenter starts, so that it is one of the unit's: a harness service takes it for the agent
    (nobby_harness/peer.py), the unit's MemoryMax= and IPAddressDeny= apply to it, and it is
    stopped with the unit. When that write fails, nothing is run. Run by the agent's user, who
    cannot write there, the command stays in the caller's cgroup.

    One journald entry is written before the command is run: the agent, the login that ran it
    and the program, without its arguments (NOBBY_EXEC_AGENT, NOBBY_EXEC_LOGIN,
    NOBBY_EXEC_PROGRAM). A journal that cannot be written does not stop the command."""
    unit = f'agent-{name}.service'
    if not unit_file.find(name, _dirs()): raise Refused(f'there is no agent "{name}"')
    from . import agent_config
    if agent_config.sandboxed(name, _dirs()) is False:
        raise Refused(agent_config.NO_SANDBOX.format(name=name, what='there is no sandbox to run a command in').replace(' Nothing was changed.', ' Nothing was run.'))
    main = subprocess.run(['systemctl', 'show', unit, '-p', 'MainPID', '--value'], capture_output=True, text=True).stdout.strip()
    pid = agent_process(main) if main.isdigit() and main != '0' else None
    if pid is None: raise Refused(f'the agent "{name}" is not running: there is no sandbox to run a command in')
    # A process is identified here by its PID, and a PID can be reused once the process has
    # exited. So a pidfd is opened first; its user, environment, working directory and
    # namespaces are read and opened; and then the kernel is asked whether the process the pidfd
    # refers to is still alive. If it is, everything read was read of that one process, and the
    # namespaces entered are the ones opened, by their file descriptors and not by the PID.
    opened = []
    try:
        try: process = os.pidfd_open(pid); opened.append(process)
        except OSError: raise Refused(f'the agent "{name}" is not running: its process ended') from None
        group = _of_unit(pid, unit)
        if not group: raise Refused(f'the process found for the agent "{name}" is not one of its unit\'s. Nothing was run.')
        try:
            st = os.stat(f'/proc/{pid}')
            caller = os.geteuid()
            if caller != 0 and caller != st.st_uid: raise Refused('only root and the user the agent runs as can run a command inside it')
            with open(f'/proc/{pid}/environ', 'rb') as f: environment = f.read()
            folder = os.readlink(f'/proc/{pid}/cwd')
            spaces = {}
            for space in SPACES if caller == 0 else ():
                spaces[space] = os.open(f'/proc/{pid}/ns/{"mnt" if space == "mount" else space}', os.O_RDONLY); opened.append(spaces[space])
        except OSError as e: raise Refused(f'the agent\'s process could not be read: {e.strerror}') from None
        try: signal.pidfd_send_signal(process, 0)
        except OSError: raise Refused(f'the agent "{name}" exited while it was being inspected. Nothing was run.') from None
        argv = enter_argv(pid, spaces, st.st_uid, st.st_gid, caller)
        held = os.memfd_create('agent-environment'); opened.append(held)
        os.write(held, environment); os.lseek(held, 0, os.SEEK_SET)
        place = None
        if caller == 0:
            procs = os.path.join(CGROUP + group, 'cgroup.procs')
            def place():                # in the new process, before it becomes nsenter
                with open(procs, 'w') as f: f.write(str(os.getpid()))
        program = (command[0] if command else '')[:200]
        journal.send({'MESSAGE': f'nobby exec: {_login()} ran {program} in the agent {name}', 'PRIORITY': '5', 'SYSLOG_IDENTIFIER': 'nobby',
                      'NOBBY_EXEC_AGENT': name, 'NOBBY_EXEC_LOGIN': _login(), 'NOBBY_EXEC_PROGRAM': program})
        try:
            r = subprocess.run(argv + [f'--wdns={folder}', '--', '/usr/bin/python3', '-I', '-c', START, str(held)] + command, pass_fds=[held] + list(spaces.values()),
                               input=input, capture_output=capture, text=True if capture or input is not None else None, preexec_fn=place)
        except subprocess.SubprocessError: raise Refused(f'the command could not be written into the cgroup of the agent "{name}" ({procs}). Nothing was run.') from None
        except OSError as e: raise Refused(f'{NSENTER} could not be run ({e.strerror})') from None
    finally:
        for fd in opened: os.close(fd)
    return (r.returncode, (r.stdout or '') + (r.stderr or '')) if capture else r.returncode

def follow(name, out):
    """run, for a daemon agent: restart it in its own unit and follow its journal
    until Ctrl-C. The agent keeps running. -> 0, or 1 when it could not be restarted."""
    service, since = f'agent-{name}.service', time.strftime('%Y-%m-%d %H:%M:%S')
    if not _systemctl('restart', service):
        print(f'systemd could not restart {service}. Its log: sudo journalctl -u {service} -n 50', file=out)
        return 1
    print(f'Restarted {service}. Its log follows. Ctrl-C ends this and leaves it running.', file=out, flush=True)
    try: subprocess.run(['journalctl', '-u', service, '-f', '-o', 'cat', '--since', since])
    except KeyboardInterrupt: pass
    except OSError as e: print(f'journalctl could not be run ({e.strerror}). The agent was restarted.', file=out)
    return 0

def _systemctl(*argv, wait=60):
    """Ask systemd for something that may well not apply -> whether it was done. Never raises."""
    try: return subprocess.run(['systemctl', *argv], capture_output=True, timeout=wait).returncode == 0
    except (OSError, subprocess.SubprocessError): return False

def listing(out, err=None, as_json=False):
    """Every agent on this machine, one line each: its name, its kind when the harness knows
    one, whether it is a daemon or scheduled, what systemd says of it, whether its
    network is limited, and whether telemetry from inside it is on (for a kind that has a plugin). An agent is a unit agent-NAME.service where the owner's units are.
    With as_json: one JSON document (docs/design/desktop.md). A directory of units that this user
    cannot list is an error, exit status 1: it is not a machine with no agent."""
    from . import agent_state, json_document as jd, telemetry_read
    err = err or sys.stderr
    try: names = agent_state.names(_dirs())
    except agent_state.Unreadable as e:
        said = f'nobby list: {e} cannot be listed by this user, so the agents on this machine are not known.'
        if as_json: return jd.write(out, jd.error('list', 'units_unreadable', said), err)
        print(said, file=err); return 1
    found = [agent_state.row(name, _dirs()) for name in names]
    if as_json: return jd.write(out, jd.document('list', {'agents': jd.ok(agents=found)}))
    if not names:
        print('There is no agent on this machine. Create one: sudo nobby new AGENT', file=out); return 0
    said = {'limited_not_loaded': 'limited, not loaded', 'unknown': 'not known'}
    rows = [('AGENT', 'KIND', 'RUNS', 'STATE', 'NETWORK', 'TELEMETRY')]
    for r in found:
        rows.append((r['name'], r['kind'] or '-', r['mode'] or 'not known', r['active_state'] or 'not known', said.get(r['network'], r['network']),
                     {'none': '-', 'unknown': 'not known'}.get(r['telemetry'], r['telemetry'])))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows: print('  '.join(c.ljust(w) for c, w in zip(r, widths)).rstrip(), file=out)
    print(f'One of them in full: nobby show AGENT    Its log: journalctl -u agent-AGENT.service', file=out)
    for state, value in (('none', 'off'), ('harness', 'harness')):
        those = [r['name'] for r in found if r['spans'] == state]
        if those: print(f'NOBBY_OTEL={value} in the unit of {", ".join(those)}: {telemetry_read.SPANS_SAID[state].replace("this agent", "such an agent")}.', file=out)
    from . import evidence
    for r in found:
        if r['evidence']['differ']:
            print(f'{r["name"]}: {", ".join(evidence.LABELS[n] for n in r["evidence"]["differ"])}: what systemd has loaded differs from what the running agent started with: nobby show {r["name"]}', file=out)
    those = [r['name'] for r in found if r['evidence']['not_compared'] == evidence.ROOT_READS]
    if those: print(f'{", ".join(those)}: whether what systemd has loaded is what the running agent started with is read by root: sudo nobby list', file=out)
    those = [r['name'] for r in found if r['evidence']['files_read_by_systemd'] is False]
    if those: print(f'{", ".join(those)}: {evidence.NOT_READ_BY_SYSTEMD}', file=out)
    if any(r['network'] == 'limited_not_loaded' for r in found):
        print('limited, not loaded: the agent has a list of hosts and its unit has no IPAddressDeny=, so it reaches any host: sudo nobby network limit AGENT', file=out)
    return 0

def about(name):
    """What is on for one agent, for nobby show -> lines, and none for a name with no unit."""
    from . import agents, approve_cli, hosts_cli, telemetry_cli
    service = f'agent-{name}.service'
    unit = unit_file.find(name, _dirs())
    if unit is None or not os.path.exists(unit): return []
    from . import agent_state
    limited = agent_state.network(name, agent_state.show(service, agent_state.SERVICE))
    limited = {'limited_not_loaded': 'limited, not loaded', 'unknown': 'not known'}.get(limited, limited)
    kind, telemetry = agents.kind_of(name, _dirs()), telemetry_cli.status(name, _dirs())
    from . import agent_config
    c = agent_config.read(name, _dirs())
    rows = [('agent', name, f'{kind or "no supported kind"}, {c.mode or "how it runs is not known"}, {_state(service) or "state not known"}'),
            ('network', limited, f'nobby network show {name}'),
            ('telemetry', telemetry, 'the harness has no plugin for this agent' if telemetry == '-' else f'sudo nobby telemetry on {name}    sudo nobby telemetry off {name}'),
            ('approvals', approve_cli.status(name, _dirs()), f'sudo nobby approvals on {name}    sudo nobby approvals off {name}'),
            ('log', '', f'journalctl -u {service}'),
            ('systemd', '', f'systemctl status {service}')]
    if unit_file.packaged(name, _dirs()): rows.append(('unit', '', f'{unit}, which a package installed'))
    who = users.identity(name, _dirs())
    other = users.differs(name, who)
    if other: rows.append(('user', who.user or 'root', other.split(', and ', 1)[1]))
    also = unit_file.others(name, _dirs())
    if also:
        # The unit in the directory nobby writes in is used in place of the others: a copy nobby made of a packaged unit
        # (docs/design/unit-location.md, decision 1), or a unit written there by other means. Which is not concluded.
        those = 'that file' if len(also) == 1 else 'those files'
        rows.append(('unit', '', f'{unit} is in effect. Of the same name: {", ".join(also)}'))
        rows.append(('', '', f'systemd uses the first and not {those}: a change to {those}, as an upgrade of a package makes, does not change this agent.'))
        rows.append(('', '', f'nobby has no command that goes back. By hand: compare the files, then sudo rm {unit} && sudo systemctl daemon-reload.'))
        rows.append(('', '', f'What {unit} sets and {those} {"does" if len(also) == 1 else "do"} not is then no longer in effect: the agent\'s user and its paths, where nobby changed them.'))
    from . import telemetry_read
    sent, where = telemetry_read.spans_of(name, _dirs())
    if sent != 'all':                                              # NOBBY_OTEL=off or =harness in the unit: stated, since no other line explains an absent trace
        rows.insert(3, ('spans', sent, f'{where} sets NOBBY_OTEL={"off" if sent == "none" else "harness"}: {telemetry_read.SPANS_SAID[sent]}'))
    if c.triggers: rows.append(('started by', ', '.join(c.triggers), ''))
    for _, text in agent_config.notes(c): rows.append(('note', '', text))
    wide = max(len(r[1]) for r in rows)
    from . import evidence
    return [f'{what:<11}{value:<{wide}}  {more}'.rstrip() for what, value, more in rows] + evidence.lines(evidence.read(name, units=_dirs()))

def _root(): return os.geteuid() == 0

def show_json(name, out, err):
    """nobby show AGENT --json: the unit file, systemd's properties and the settings files, as one
    JSON document (docs/design/desktop.md). It starts no process as the agent and requires no root."""
    from . import agent_state, json_document as jd
    unit = unit_file.source(name, _dirs())
    try: found = agent_state.sections(name, _dirs())
    except agent_state.NotFound:
        return jd.write(out, jd.error('show', 'agent_not_found', f'nobby show: there is no agent "{name}": {unit_file.absent(name, _dirs())}'), err)
    except agent_state.Unreadable:
        return jd.write(out, jd.error('show', 'units_unreadable', f'nobby show: {unit} cannot be read by this user.'), err)
    if not os.path.exists(unit):
        return jd.write(out, jd.error('show', 'agent_removed', f'nobby show: the agent "{name}" was removed while it was read: {unit} is gone.'), err)
    return jd.write(out, jd.document('show', found))

def _state(name):
    """What systemd says of a unit: active, inactive, failed and so on. None when it does not say."""
    try: r = subprocess.run(['systemctl', 'show', name, '-p', 'ActiveState', '--value'], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError): return None
    return r.stdout.strip() or None if r.returncode == 0 else None

def remove(name, purge, sure, out, stdin, err=None, flags=None):
    """nobby remove AGENT. flags: the options of nobby_harness/change.py, --preview, --expect and --json."""
    from . import change
    todo = change.Run('remove', out, err or sys.stderr, flags)
    try: return _remove(name, purge, sure, todo, stdin)
    except Refused as e:
        if not todo.json: raise
        return todo.refused(str(e))
    except change.Changed as e: return todo.refused(str(e), 'preview_changed')


def _unnamed(name):
    """Refused when something still names `name` outside an agent unit (nobby_harness/removal.py): new and adopt ask
    this before anything is written, and in a preview (docs/design/agent-removal.md, decision 9)."""
    from . import config, removal
    try: found = removal.names(name)
    except config.ConfigError as e: raise Refused(f'{e}. Whether that file names "{name}" cannot be read until it is corrected. Nothing was changed.') from None
    if found:
        raise Refused(f'"{name}" is named by what an earlier agent of that name left: {"; ".join(found)}. An agent made with that name would be served, '
                      f'decided and answered by them. Remove them first:  sudo nobby remove {name}    Nothing was changed.')

def _remove(name, purge, sure, todo, stdin):
    from . import change, json_document as jd
    out = todo.out
    def say(text=''): print(text, file=out, flush=True)
    if unit_file.packaged(name, _dirs()): raise Refused(packaged_said(name, unit_file.packaged(name, _dirs())))
    # A unit of the same name in another directory would be the one systemd uses once this agent's is deleted, without
    # this agent's limits. Refused before anything is stopped, revoked or deleted, and in a preview too (issue 92).
    found = unit_file.others(name, _dirs())
    if found: raise Refused(elsewhere(name, found, 'removed'))
    unit, timer = os.path.join(UNITS, f'agent-{name}.service'), os.path.join(UNITS, f'agent-{name}.timer')
    dropins, code = unit + '.d', os.path.join(CODE, name)
    kept = [(paths.etc(name), 'its settings'), (paths.state(name), 'its state')]
    hosts = os.path.join(paths.etc('hosts'), f'{name}.conf')          # nobby network limit wrote it; the limit itself is a drop-in
    from . import idmap
    mounts = [(p, 'a mount unit of a directory that is mapped to its user') for p in idmap.of(name)]
    going = [(unit, 'its unit'), (timer, 'its timer'), (dropins, 'drop-ins of its unit'), *mounts, (hosts, 'its list of hosts'), (code, 'its code')] + (kept if purge else [])
    going = [(p, what) for p, what in going if os.path.lexists(p)]
    # Its Unix user, read before the unit is removed. remove never deletes a user: the next user
    # created is given a deleted UID, and then owns every file the deleted one left
    # (docs/design/agent-identity.md, decision 17).
    user = users.of(name, _dirs()) if os.path.lexists(unit) else None
    stays_user = user if user and users.created(user) else None
    # A name with no unit, no timer and no code can still be named by what gives an agent something: bare is that
    # case, decided below once those are read (docs/design/agent-removal.md, "A name with authority and no agent unit").
    bare = not going
    if not todo.preview:
        for p, _ in going:
            if not os.access(os.path.dirname(p), os.W_OK): raise Refused(f'remove deletes from {os.path.dirname(p)}. Run it as root.')
    from . import agent_config
    stays = bool(agent_config.stays(name, _dirs()))
    # Its tokens of the key proxy. The count is for the list a person reads; what is revoked
    # is decided below, from the file as it is then.
    from . import key_proxy
    tokens = key_proxy.tokens_file()
    # A user who is not root cannot read the tokens file: the preview then says so (docs/design/desktop-operations.md, decision 12).
    try: has = sum(1 for agent in key_proxy.known(tokens, True).values() if agent == name)
    except PermissionError: has = None
    except OSError: has = 0                 # a file that cannot be read for another reason: the revocation below reports it
    # The secrets the unit was granted, read before the unit is removed.
    held = []
    try:
        with open(unit) as f: held = [l.split('=', 1)[1].split(':', 1)[0].strip() for l in f if l.startswith('LoadCredential=')]
    except OSError: pass

    # The harness's telemetry plugin in the agent's own directory, when any part of it exists.
    from . import telemetry_cli
    plugin = telemetry_cli.directory(name, _dirs())

    # What names the agent outside its unit: the owner's services.conf and [standing] of approvals.conf, and its socket
    # at each shared service (docs/design/agent-removal.md). Read, parsed and found replaceable before anything is
    # stopped: a file that cannot be rewritten later would leave the agent stopped with what the file gives it.
    from . import config, removal, service_cli
    try:
        serves, stands = removal.services(name), removal.standing(name)
        serving = sorted(set(serves[3]) | set(removal.sockets(name)))
        named = True
    except config.ConfigError as e: raise Refused(f'{e}. remove takes the agent out of that file, so it is corrected first. Nothing was changed.') from None
    except PermissionError as e:
        if not todo.preview: raise Refused(f'{e.filename} cannot be read by this user: remove takes the agent out of it. Run it as root.') from None
        serves, stands, serving, named = (None, None, None, []), (None, None, None, []), [], False      # the preview says so
    rewrites = [(path, new, was) for path, was, new, found in (serves, stands) if found]
    if not todo.preview:
        for path, _, _ in rewrites:
            if not os.path.isfile(path) or os.path.islink(path): raise Refused(f'{path} is not a regular file, so remove cannot take the agent out of it. Nothing was changed.')
            if not os.access(os.path.dirname(path), os.W_OK): raise Refused(f'remove rewrites {path}. Run it as root.')
        if has and not os.access(os.path.dirname(tokens), os.W_OK): raise Refused(f'remove rewrites {tokens}. Run it as root.')
    restarted = removal.restarts(name, serving, _state)
    records = removal.records(name)
    if bare and not (has or serves[3] or stands[3] or serving or records):
        unread = '' if named and has is not None else ' The key proxy\'s tokens file, services.conf or approvals.conf is not readable by this user: as root, remove reads them for this name.'
        raise Refused(f'there is no agent "{name}": no {unit} and no {code}, and no shared service, rule of [standing], approval record or key proxy token of that name.{unread}')
    # Its approval requests and decisions: retired, or deleted with --purge (step 7). approval.ask() answers a request
    # of an agent of this name from them, so they do not stay where it reads.
    if records and purge: going.append((records, 'its approval requests and decisions'))
    if records and not purge and not todo.preview:
        why = removal.retirable(name)
        if why: raise Refused(f'{why}. Nothing was changed.')

    if bare:
        say(f'There is no agent "{name}": no {unit} and no {code}. An agent of that name was removed by an earlier release, or')
        say('its unit was deleted. This removes what still names it:')
    else: say(f'This removes the agent "{name}":')
    for p, what in going: say(f'  {p}{"/" if os.path.isdir(p) and not os.path.islink(p) else ""}    {what}')
    if plugin: say(f'  {plugin}/    the harness\'s telemetry plugin, in the agent\'s own directory')
    if has: say(f'  its {has} token{"" if has == 1 else "s"} of the key proxy    the proxy then refuses {"it" if has == 1 else "them"}')
    if has is None: say('  its tokens of the key proxy, when it has any    their number is not readable without root')
    if serves[3]: say(f'  its name in {", ".join(f"[{s}]" for s in serves[3])} of {serves[0]}    {"that shared service does" if len(serves[3]) == 1 else "those shared services do"} not serve an agent of this name again')
    for s in serving:
        if service_cli.unit(s) in restarted: say(f'  its socket at the shared service {s}    {service_cli.unit(s)} is restarted: a call of another agent that is in progress at that service is ended')
        elif os.path.lexists(paths.service('run', s, name)):
            now = _state(service_cli.unit(s))
            if now in removal.SETTLED[1:]: say(f'  its socket at the shared service {s}    {service_cli.unit(s)} is not running')
            else: say(f'  its socket at the shared service {s}    {service_cli.unit(s)} is {now or "in a state systemd did not report"}: if it is active and still has that socket when that step runs, '
                      f'the removal stops there, because a restart of it is not in this list')
    if stands[3]: say(f'  its {len(stands[3])} line{"" if len(stands[3]) == 1 else "s"} in [standing] of {stands[0]}: {", ".join(stands[3])}    no rule decides an action of an agent of this name again')
    if not named: say('  its name in the owner\'s services.conf and approvals.conf, when they have it    they are not readable without root')
    if records and not purge:
        say(f'It retires its approval requests and decisions, which --purge deletes: {records}/ is moved to')
        say(f'{removal.retired_root()}/{name}.<UTC time>, where no command and no service reads it.')
    left = [(p, what) for p, what in kept if not purge and os.path.lexists(p)]
    if left:
        say('and leaves, unless --purge is given:')
        for p, what in left: say(f'  {p}/    {what}')
    if stays_user:
        say(f'It leaves the user {stays_user}, with or without --purge. The harness never deletes a user: the next user')
        say('created would be given its UID, and would own every file it left.')
    # What remove does, in order, and the hash of the whole plan: the paths it deletes and each effect (nobby_harness/change.py).
    effects = ([{'effect': 'telemetry_off', 'detail': plugin}] if plugin else []) + ([] if bare else [{'effect': 'stop', 'detail': f'agent-{name}.service'}])
    if os.path.lexists(timer): effects.append({'effect': 'stop', 'detail': f'agent-{name}.timer'})
    effects.append({'effect': 'revoke_tokens', 'detail': None})
    # Steps 4 to 6 of docs/design/agent-removal.md are effects when they change something. The new text of each
    # rewritten file is a file of the plan below, so its hash covers the text.
    # The sections and the lines are the detail: a section that named the agent after the preview and is left with
    # no agent gives the same new text, and is another change.
    if serves[3]: effects.append({'effect': 'revoke_services', 'detail': {'path': serves[0], 'sections': serves[3]}})
    if serving: effects.append({'effect': 'stop_serving', 'detail': restarted})
    if stands[3]: effects.append({'effect': 'revoke_standing', 'detail': {'path': stands[0], 'lines': stands[3]}})
    if records: effects.append({'effect': 'retire_approvals', 'detail': records})
    if not bare or going: effects += [{'effect': 'delete', 'detail': None}, {'effect': 'daemon_reload', 'detail': None}]
    # The text of the unit and the timer is part of the plan: an agent whose unit changed since the preview is another
    # agent than the one whose removal was previewed, though the same paths are deleted.
    def read(file):
        try:
            with open(file) as f: return f.read()
        except OSError: return None
    defined = [(file, read(file)) for file in (unit, timer) if os.path.lexists(file)]
    sha = change.plan('remove', files=defined + [(path, new) for path, new, _ in rewrites], deletes=[p for p, _ in going], effects=effects, purge=bool(purge), **({'no_unit': True} if bare else {}))
    todo.check(sha)
    if todo.preview:
        texts = dict(defined)
        return todo.document({'deletes': jd.ok(paths=[{'path': p, 'what': what} for p, what in going], sha256=sha, purge=bool(purge)),
                              'unit': jd.ok(path=unit if unit in texts else None, text=texts.get(unit), timer_path=timer if timer in texts else None, timer_text=texts.get(timer)),
                              'keeps': jd.ok(paths=[{'path': p, 'what': what} for p, what in left], user=stays_user),
                              'tokens': jd.ok(count=has) if has is not None else jd.unavailable('permission_denied', 'count'),
                              'authority': jd.ok(services=serves[3], services_path=serves[0] if serves[3] else None, services_text=serves[2] if serves[3] else None,
                                                 sockets=serving, restarts=restarted,
                                                 standing=stands[3], standing_path=stands[0] if stands[3] else None, standing_text=stands[2] if stands[3] else None) if named
                                           else jd.unavailable('permission_denied', 'services', 'services_path', 'services_text', 'sockets', 'restarts', 'standing', 'standing_path', 'standing_text'),
                              'approvals': jd.ok(path=records, retired_to=removal.retired_root() if records and not purge else None),
                              'effects': jd.ok(effects=effects)})
    if not sure:
        out.write('Remove it? [y/N]: '); out.flush()
        if not stdin.readline().strip().lower().startswith('y'):
            say(); say('Nothing was removed.')
            return 1
    if bare: return _named_only(name, todo, say, tokens, serves, stands, serving, restarted, records, purge, going)
    # Each step is reported as done, failed or not_attempted, in this order (docs/design/agent-removal.md, "Steps, in order").
    # A step that finds nothing to do is done.
    order = ('telemetry_off', 'stop', 'revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals', 'stop_mounts', 'delete', 'daemon_reload')
    def failed(step, said, *more):
        """The step failed and the steps after it are not attempted -> exit status 1. Nothing done is reverted."""
        say(); say(said)
        for line in more: say(line)
        todo.step(step, 'failed', said)
        for later in order[order.index(step) + 1:]: todo.step(later, 'not_attempted')
        return todo.result(1)
    # The plugin is removed while the agent is still running: the agent's own command removes it from the agent's settings.
    gone = None
    if plugin:
        # off() raises Refused, or returns 1 after it has printed why: the unit is not one it changes, or systemd did not
        # reload. In each case the plugin is still in the agent's directory. The removal goes on: the unit is deleted next.
        try: status = telemetry_cli.off(name, out)
        except telemetry_cli.Refused as e: gone = f'The telemetry plugin was not removed: {e}. It is left in {plugin}.'
        else:
            if status: gone = f'The telemetry plugin was not removed: nobby telemetry off stopped before it, for the reason it printed. It is left in {plugin}.'
        if gone: say(gone)
        say()
    todo.step('telemetry_off', 'failed' if gone else 'done', gone)
    # It is stopped first, and nothing is deleted until systemd reports that neither it nor its
    # timer is running: its unit, its code and its state are not removed while a process still
    # uses them. A stop may take as long as the unit's TimeoutStopSec=.
    if os.path.lexists(timer): _systemctl('disable', '--now', f'agent-{name}.timer')
    if os.path.lexists(unit): _systemctl(*(('disable', '--now') if stays else ('stop',)), f'agent-{name}.service', wait=150)
    for what in (f'agent-{name}.service', f'agent-{name}.timer'):
        runs = _state(what)
        if runs not in ('inactive', 'failed'):
            said = f'{what} could not be stopped: systemd ' + (f'reports it as {runs}' if runs else 'did not report whether it is running') + '. Nothing was removed.'
            return failed('stop', said, f'See: systemctl status {what}    then    sudo nobby remove {name}')
    todo.step('stop')
    # Its tokens are revoked before anything else is removed. The proxy identifies an agent by its
    # token alone, so a token left behind would still be accepted after the agent is removed. When
    # they cannot be revoked nothing is removed, and the command can be repeated.
    try: taken = key_proxy.revoke(tokens, name)
    except (OSError, ValueError) as e:
        said = f'Its tokens of the key proxy could not be revoked: {tokens}: {getattr(e, "strerror", None) or "it cannot be parsed"}. Nothing was removed.'
        return failed('revoke_tokens', said, f'The agent is stopped. Once that is fixed:  sudo nobby remove {name}')
    todo.step('revoke_tokens')
    # Steps 4 to 6: its name in services.conf, its socket at each shared service, its lines of [standing]. When one
    # fails the steps after it are not attempted: the agent stays stopped, its unit stays, and the command can be
    # repeated, because the unit is deleted only in the step `delete`.
    again = f'The agent is stopped and its unit is left. Once that is fixed:  sudo nobby remove {name}'
    def rewritten(step, at):
        """Put the new text of one of the owner's two files in place -> None, or the exit status when it failed."""
        path, was, new, found = at
        if found:
            try: config.rewrite(path, new, was)
            except config.ConfigError as e: return failed(step, f'The agent was not taken out of the file: {e}. The unit, the code and the state of the agent were not removed.', again)
        todo.step(step)
    status = rewritten('revoke_services', serves)
    if status is not None: return status
    restarted, down, left, unknown, unplanned = removal.stop_serving(name, serving, _state, _systemctl, restarted)       # from here `restarted` is what was restarted
    if unplanned: return failed('stop_serving', f'{removal.not_planned(unplanned)} The unit, the code and the state of the agent were not removed.', again)
    if unknown: return failed('stop_serving', f'{removal.not_settled(unknown)} The unit, the code and the state of the agent were not removed.', again)
    if left: return failed('stop_serving', f'Its socket at a shared service is still there: {", ".join(left)}. The unit, the code and the state of the agent were not removed.', again)
    todo.step('stop_serving', 'done', f'Not active after the restart: {", ".join(down)}.' if down else None)
    status = rewritten('revoke_standing', stands)
    if status is not None: return status
    # Step 7: its approval records leave the directory approval.ask() reads.
    retired = None
    if records and os.path.lexists(records):
        try:
            if purge: shutil.rmtree(records)
            else: retired = removal.retire(name)
        except OSError as e:
            return failed('retire_approvals', f'Its approval records were not {"deleted" if purge else "retired"}: {e.filename or records}: {e.strerror}. The unit, the code and the state of the agent were not removed.', again)
    todo.step('retire_approvals')
    # Its mounts, now that it is stopped: stopping a mount stops a unit that requires it. A mount that is
    # still there keeps its unit, so that systemd has a unit of every mount it has; the rest of the agent
    # is removed, and the exit status is 1 (docs/design/agent-identity.md, decision 34).
    idmap.remove(name)
    kept = idmap.of(name)
    todo.step('stop_mounts', *(('failed', f'{"; ".join(idmap.why_left(f) for f in kept)}. {"Its unit is" if len(kept) == 1 else "Their units are"} left.') if kept else ()))
    for p, _ in going:
        if not os.path.lexists(p) or p in kept: continue             # a mount unit: removed above, or kept
        if os.path.isdir(p) and not os.path.islink(p): shutil.rmtree(p)
        else: os.unlink(p)            # a file, or a symbolic link: the link is removed and its target stays
    todo.step('delete')
    reloaded = systemd_reload.reload()
    todo.step('daemon_reload', 'done' if reloaded else 'failed', None if reloaded else 'systemctl daemon-reload failed, so systemd still has the removed units loaded.')
    # A unit in the failed state stays loaded after its file is removed, and systemctl --failed
    # lists it until a reboot. For a unit that is not loaded or not failed this changes nothing.
    for what in (f'agent-{name}.service', f'agent-{name}.timer'): _systemctl('reset-failed', what)
    if any(p == hosts for p, _ in going):
        from . import host_proxy, hosts_cli
        if not host_proxy.agents(): _systemctl('disable', '--now', hosts_cli.UNIT)     # no agent is limited any more: as nobby network open does
    say(f'Removed the agent "{name}".')
    if not reloaded: say('systemctl daemon-reload failed, so systemd still has the removed units loaded. Run:  sudo systemctl daemon-reload')
    if kept:
        if all(idmap.stopped(f) is False for f in kept):
            say(f'{len(kept)} of its mounts could not be stopped, so {"its unit is" if len(kept) == 1 else "their units are"} left: {", ".join(kept)}.')
            say(f'A process that has a file open there keeps it: systemctl status {os.path.basename(kept[0])}. Once it has ended:  sudo nobby remove {name}')
        else:
            say(f'{len(kept)} of its mount units {"is" if len(kept) == 1 else "are"} left: {", ".join(kept)}.')
            say(f'{"; ".join(idmap.why_left(f) for f in kept)}. A mount unit is removed only when its mount is confirmed gone. Once that can be read:  sudo nobby remove {name}')
    if taken: say(f'Its {taken} token{"" if taken == 1 else "s"} of the key proxy {"was" if taken == 1 else "were"} revoked. The proxy refuses {"it" if taken == 1 else "them"} from the next request.')
    if serves[3]: say(f'Its name was taken out of {", ".join(f"[{s}]" for s in serves[3])} in {serves[0]}.')
    if stands[3]: say(f'Its {len(stands[3])} line{"" if len(stands[3]) == 1 else "s"} of [standing] in {stands[0]} {"was" if len(stands[3]) == 1 else "were"} removed: {", ".join(stands[3])}.')
    if restarted: say(f'Restarted, so that {"it stops" if len(restarted) == 1 else "they stop"} serving the agent: {", ".join(restarted)}.')
    if down:
        say(f'Not active after {"its" if len(down) == 1 else "their"} restart: {", ".join(down)}. The socket of the agent there is removed. See: systemctl status {down[0]}')
    if retired: say(f'Its approval requests and decisions are retired: {retired}. No command and no service reads them there.')
    if held: say(f'Its unit was granted these secrets, which are left in {paths.etc("private")}: {", ".join(held)}.')
    return todo.result(1 if kept or down or not reloaded else 0, tokens_revoked=taken, mounts_left=kept, approvals_retired=retired, services_revoked=serves[3], standing_revoked=stands[3], services_restarted=restarted, services_not_active=down)

def _named_only(name, todo, say, tokens, serves, stands, serving, restarted, records, purge, going):
    """nobby remove NAME for a name with no unit, no timer and no code that something still names: steps 3 to 7 of
    docs/design/agent-removal.md, revoke_tokens to retire_approvals, each reported. Nothing is stopped, no unit is
    deleted and systemd is not reloaded: there is no agent. -> the exit status."""
    from . import config, key_proxy, removal
    order = ('revoke_tokens', 'revoke_services', 'stop_serving', 'revoke_standing', 'retire_approvals')
    again = f'Once that is fixed:  sudo nobby remove {name}'
    def failed(step, said):
        say(); say(said); say(again)
        todo.step(step, 'failed', said)
        for later in order[order.index(step) + 1:]: todo.step(later, 'not_attempted')
        return todo.result(1)
    try: taken = key_proxy.revoke(tokens, name)
    except (OSError, ValueError) as e: return failed('revoke_tokens', f'The key proxy tokens of that name could not be revoked: {tokens}: {getattr(e, "strerror", None) or "it cannot be parsed"}.')
    todo.step('revoke_tokens')
    down = []
    for step, at in (('revoke_services', serves), ('stop_serving', None), ('revoke_standing', stands)):
        if at is None:
            restarted, down, left, unknown, unplanned = removal.stop_serving(name, serving, _state, _systemctl, restarted)   # from here `restarted` is what was restarted
            if unplanned: return failed(step, removal.not_planned(unplanned))
            if unknown: return failed(step, removal.not_settled(unknown))
            if left: return failed(step, f'The socket of that name at a shared service is still there: {", ".join(left)}.')
            todo.step(step, 'done', f'Not active after the restart: {", ".join(down)}.' if down else None)
            continue
        path, was, new, found = at
        if found:
            try: config.rewrite(path, new, was)
            except config.ConfigError as e: return failed(step, f'The name was not taken out of the file: {e}.')
        todo.step(step)
    retired = None
    if records and os.path.lexists(records):
        try:
            if purge: shutil.rmtree(records)
            else: retired = removal.retire(name)
        except OSError as e: return failed('retire_approvals', f'The approval records of that name were not {"deleted" if purge else "retired"}: {e.filename or records}: {e.strerror}.')
    todo.step('retire_approvals')
    say(f'Removed what named "{name}".')
    if taken: say(f'{taken} token{"" if taken == 1 else "s"} of the key proxy {"was" if taken == 1 else "were"} revoked. The proxy refuses {"it" if taken == 1 else "them"} from the next request.')
    if serves[3]: say(f'The name was taken out of {", ".join(f"[{s}]" for s in serves[3])} in {serves[0]}.')
    if stands[3]: say(f'{len(stands[3])} line{"" if len(stands[3]) == 1 else "s"} of [standing] in {stands[0]} {"was" if len(stands[3]) == 1 else "were"} removed: {", ".join(stands[3])}.')
    if restarted: say(f'Restarted, so that {"it stops" if len(restarted) == 1 else "they stop"} serving that name: {", ".join(restarted)}.')
    if down: say(f'Not active after {"its" if len(down) == 1 else "their"} restart: {", ".join(down)}. The socket of that name there is removed. See: systemctl status {down[0]}')
    if retired: say(f'The approval requests and decisions of that name are retired: {retired}. No command and no service reads them there.')
    return todo.result(1 if down else 0, tokens_revoked=taken, mounts_left=[], approvals_retired=retired, services_revoked=serves[3], standing_revoked=stands[3], services_restarted=restarted, services_not_active=down)

def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def usage(): print(USAGE, file=err); return 2
    if len(argv) < 2: return usage()
    cmd, rest = argv[0], argv[1:]
    def reserved(name):
        print(f'nobby: "{name}" is a name the harness uses for its own directory. Choose another.', file=err)
        return 2
    try:
        if cmd == 'show':
            whole, as_json = '--all' in rest, '--json' in rest
            rest = [w for w in rest if w not in ('--all', '--json')]
            if len(rest) != 1 or not NAME.match(rest[0]) or (whole and as_json): return usage()
            if as_json: return show_json(rest[0], out, err)
            if not _root():
                # The probe runs in a transient unit, which only root starts. What needs no root is printed.
                head = about(rest[0])
                if not head:
                    print(f'nobby show: there is no agent "{rest[0]}": {unit_file.absent(rest[0], _dirs())}', file=err); return 1
                out.write('\n'.join(head) + '\n'); out.flush()
                print(f'nobby show: what its sandbox allows a new run to see and reach is measured in a transient unit, which requires root. Run: sudo nobby show {rest[0]}\n'
                      f'What its unit configures, without root: nobby show {rest[0]} --json', file=err)
                return 1
            probe = os.path.join(LIBEXEC, 'sandbox-probe')
            if whole: return _run_agent(rest[0], probe)[0]
            status, text = _run_agent(rest[0], probe, capture=True)
            head = about(rest[0])
            if head: out.write('\n'.join(head) + '\n\nWhat its sandbox allows a new run to see and reach, measured in a new unit and not in the running agent:\n')
            out.write(summary(text, rest[0])); out.flush()
            return status
        if cmd == 'adopt':
            if '--' not in rest: return usage()
            from . import change
            at = rest.index('--')
            words, command, names = rest[:at], rest[at + 1:], []
            words, how = change.options(words)
            given = {'ro': None, 'rw': None}
            while words:
                word = words.pop(0)
                if word in ('--code', '--model', '--every', '--memory', '--cgroup', '--keys', '--kind', '--provider', '--ro', '--rw', '--network', '--user') and words:
                    value = words.pop(0)
                    if word in ('--ro', '--rw'): given[word[2:]] = ((given[word[2:]] or '') + ' ' + value).strip()
                    elif word == '--network':
                        if value not in ('limited', 'open'): return usage()
                        given['net'] = value
                    else: given[{'--cgroup': 'groups', '--kind': 'as'}.get(word, word[2:])] = value
                elif word == '--no-model': given['model'] = 'none'
                elif word == '--daemon': given['stays'] = 'daemon'
                elif word == '--copy': given['copy'] = True
                elif word == '--in-place': given['copy'] = False
                elif word == '--yes': given['yes'] = True
                elif word == '--no-run': given['run'] = False
                elif word == '--no-telemetry': given['telemetry'] = 'no'
                elif word.startswith('-'): return usage()
                else: names.append(word)
            if len(names) != 1 or not command: return usage()
            if not NAME.match(names[0]):
                print('nobby: a name is lower-case letters, digits and "-", and begins with a letter or a digit.', file=err)
                return 2
            if names[0] in RESERVED: return reserved(names[0])
            if not change.valid(how, given.get('yes')): return usage()
            return adopt(names[0], command, given, out, stdin, err, how)
        if cmd == 'exec':
            if len(rest) < 3 or rest[1] != '--' or not NAME.match(rest[0]): return usage()
            return inside(rest[0], rest[2:])
        if cmd == 'remove':
            from . import change
            rest, how = change.options(rest)
            flags = [w for w in rest if w.startswith('-')]
            rest = [w for w in rest if not w.startswith('-')]
            if len(rest) != 1 or not NAME.match(rest[0]) or set(flags) - {'--purge', '--yes'} or not change.valid(how, '--yes' in flags): return usage()
            if rest[0] in RESERVED: return reserved(rest[0])
            return remove(rest[0], '--purge' in flags, '--yes' in flags, out, stdin, err, how)
        if cmd == 'run':
            if len(rest) != 1 or not NAME.match(rest[0]): return usage()
            from . import agent_config
            if agent_config.stays(rest[0], _dirs()): return follow(rest[0], out)
            status, seconds = _run_agent(rest[0])
            print(f'status {status}, {seconds:.1f} seconds', file=out)
            return status
        if cmd == 'new':
            kind, asked, run, names, user = 'python', None, True, [], None
            while rest:
                word = rest.pop(0)
                if word == '--shell': kind = 'shell'
                elif word == '--no-run': run = False
                elif word == '--user' and rest: user = rest.pop(0)
                elif word.startswith('--user=') and word != '--user=': user = word.split('=', 1)[1]
                elif word == '--model' and rest: asked = rest.pop(0)
                elif word.startswith('--model=') and word != '--model=': asked = word.split('=', 1)[1]
                elif word.startswith('-'): return usage()
                else: names.append(word)
            if len(names) != 1: return usage()
            if not NAME.match(names[0]):
                print('nobby: a name is lower-case letters, digits and "-", and begins with a letter or a digit.', file=err)
                return 2
            if names[0] in RESERVED: return reserved(names[0])
            return new(names[0], kind, asked, run, out, user)
    except Refused as e:
        print(f'nobby: {e}', file=err)
        return 1
    except model.Error as e:
        print(f'nobby: {e}', file=err)
        return 1
    return usage()
