# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-agent: make a new agent that already runs, run it, and see what it
can reach (docs/new-agent.md).

    nobby-agent new NAME [--shell] [--model SERVICE] [--no-run]    make an agent, and run it once
    nobby-agent run NAME                                  run it now, the way its unit does
    nobby-agent see NAME                                  what its sandbox lets it see and reach

new makes an agent's code, its unit, a timer that is not enabled, and its settings folder, and
runs it once. The agent it makes works as it is: confined by the sandbox, recording telemetry,
and asking a model when a model service is set up. The code belongs to the person who ran the
command, so editing it needs no root; the agent sees it read-only. Nothing that is there
already is replaced: a name that is taken is refused.

run and see start the agent in a transient unit with the settings of its own, through
nobby-run-agent: run starts its own command and shows its output, see starts the probe.

Run all three as root. Exit status: for new with a run, and for run and see, the agent's own;
1 when something could not be made; 2 when the command line is wrong.
"""
import os, re, shutil, subprocess, sys, time
from . import model, paths

USAGE = __doc__.split('\n\n')[1]
NAME = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
UNITS = '/etc/systemd/system'                   # where an administrator's own units go
CODE = '/usr/local/share/nobby-agents'          # where an administrator's own agents go
STARTERS = os.environ.get('NOBBY_HARNESS_STARTERS') or '/usr/share/nobby-agents-harness/starters'
LIBEXEC = '/usr/libexec/nobby-agents-harness'
USER = 'nobby-agents'

class Refused(Exception):
    """Something that has to be there is not, or something is in the way. Nothing more is made."""

def starter(kind):
    """The one file of a starter -> (its path, its name). A starter is a folder in STARTERS that
    holds one file, the agent as it begins; @NAME@ in it becomes the agent's name."""
    d = os.path.join(STARTERS, kind)
    try: files = sorted(f for f in os.listdir(d) if not f.startswith('.') and os.path.isfile(os.path.join(d, f)))
    except OSError: files = []
    if len(files) != 1: raise Refused(f'there is no starter "{kind}" in {STARTERS}')
    return os.path.join(d, files[0]), files[0]

def unit_text(name, command, service):
    """The unit of a new agent. service: the model service it asks, as model.service() gives it,
    or None."""
    code, state, etc = os.path.join(CODE, name), paths.state(name), paths.etc(name)
    lines = ['[Unit]', f'Description=Agent: {name}', '', '[Service]', 'Type=oneshot', f'User={USER}', f'Group={USER}',
             '# The name its telemetry records carry.',
             f'Environment=NOBBY_AGENT={name}',
             f'Environment=NOBBY_AGENTS_CODE={CODE}', f'Environment=NOBBY_AGENTS_STATE={paths.STATE}', f'Environment=NOBBY_AGENTS_ETC={paths.ETC}',
             '# The unit gets its own runtime folder, which the sandbox hides from the agent, and the one',
             '# folder the agent may write. systemd makes both.',
             f'RuntimeDirectory=nobby-agents/{name}', f'Environment=XDG_RUNTIME_DIR=/run/nobby-agents/{name}',
             f'StateDirectory=nobby-agents/{name}',
             '# What this agent may see beyond the read-only system, one line each. Add what it needs:',
             '#   --ro PATH      a folder or a file it may read',
             '#   --rw PATH      one it may write',
             '#   --model NAME   a model service it may ask (nobby-model list)',
             '# Its code is under /usr/local, which every agent can read and none can write.',
             f'ExecStart={LIBEXEC}/sandbox \\', f'    --ro {etc} \\', f'    --rw {state} \\']
    if service: lines.append(f'    --model {service["name"]} \\')
    lines.append(f'    -- {command}')
    lines.append('# The private items this agent holds, one line each. An item is a file in')
    lines.append(f'# {paths.etc("private")}, mode 600, that only root reads.')
    if service and service['key']:
        lines.append(f'LoadCredential={service["key"]}:{paths.etc("private", service["key"])}')
    lines.append(f'#LoadCredential=NAME:{paths.etc("private", "NAME")}')
    lines += ['# What it may use.', 'MemoryMax=512M', 'TimeoutStartSec=600', 'NoNewPrivileges=yes', '']
    return '\n'.join(lines)

def timer_text(name):
    return '\n'.join(['[Unit]', f'Description=When the agent {name} runs', '', '[Timer]',
                      '# Every hour. Other forms: OnCalendar=daily, OnCalendar=Mon..Fri 08:00, or',
                      '# OnBootSec=2min with OnUnitActiveSec=15min for every 15 minutes. systemd.time(7).',
                      'OnCalendar=hourly', '# A run missed while the machine was off is made up at the next start.',
                      'Persistent=true', '', '[Install]', 'WantedBy=timers.target', ''])

def _write(path, text, mode, owner=None):
    """A new file, never in place of one that is there."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), 'w') as f: f.write(text)
    os.chmod(path, mode)
    if owner: os.chown(path, *owner)

def _author():
    """The person who ran this through sudo, as (uid, gid), or None: the code is theirs to edit."""
    try: uid, gid = int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID'])
    except (KeyError, ValueError): return None
    return (uid, gid) if uid and os.geteuid() == 0 else None

def _run_agent(name, *command):
    """Start the agent through nobby-run-agent, with its output here -> (exit status, seconds)."""
    tool = shutil.which('nobby-run-agent') or '/usr/bin/nobby-run-agent'
    start = time.time()
    try: status = subprocess.run([tool, name] + (['--', *command] if command else [])).returncode
    except OSError as e: raise Refused(f'nobby-run-agent could not be run ({e.strerror})') from None
    return status, time.time() - start

def new(name, kind, asked, run, out):
    def say(text=''): print(text, file=out, flush=True)
    unit, timer = os.path.join(UNITS, f'agent-{name}.service'), os.path.join(UNITS, f'agent-{name}.timer')
    code, etc = os.path.join(CODE, name), paths.etc(name)
    for path in (unit, timer, code):
        if os.path.lexists(path): raise Refused(f'there is an agent "{name}" already: {path}. Nothing was changed.')
    source, file = starter(kind)
    service = None
    if asked: service = model.service(asked)
    elif model.names(): service = model.service(model.names()[0])
    try:
        for d in (UNITS, CODE, paths.ETC): os.makedirs(d, 0o755, exist_ok=True)
        if not all(os.access(d, os.W_OK) for d in (UNITS, CODE, paths.ETC)): raise PermissionError
    except OSError: raise Refused(f'new writes in {UNITS}, {CODE} and {paths.ETC}. Run it as root.') from None

    author = _author()
    os.mkdir(code, 0o755)
    if author: os.chown(code, *author)
    with open(source) as f: text = f.read().replace('@NAME@', name)
    program = os.path.join(code, file)
    _write(program, text, 0o755, author)
    os.makedirs(etc, 0o755, exist_ok=True)
    _write(unit, unit_text(name, program, service), 0o644)
    _write(timer, timer_text(name), 0o644)
    try: reloaded = subprocess.run(['systemctl', 'daemon-reload'], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError): reloaded = False

    say(f'Made the agent "{name}":')
    say(f'  code      {program}' + ('    yours to edit, no sudo' if author else ''))
    say(f'  unit      {unit}')
    say(f'  timer     {timer}    not enabled')
    say(f'  settings  {etc}/')
    say(f'  state     {paths.state(name)}/    made when it first runs')
    say(f'  model     {service["name"]}    the service it asks' if service
        else '  model     none: sudo nobby-model setup, then add --model NAME to its unit')
    if not reloaded:
        say(); say('systemd could not be told of the new unit (systemctl daemon-reload). Do that, then: '
                   f'sudo nobby-agent run {name}')
        return 1
    status = 0
    if run:
        say(); say('Ran it once, in its sandbox:')
        status, seconds = _run_agent(name)
        say(f'status {status}, {seconds:.1f} seconds')
    say()
    say(f'Edit the code, then:    sudo nobby-agent run {name}')
    say(f'See what it can reach:  sudo nobby-agent see {name}')
    say(f'Schedule it:            sudo systemctl enable --now agent-{name}.timer')
    return status

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if len(argv) < 2: return usage()
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd in ('run', 'see'):
            if len(rest) != 1 or not NAME.match(rest[0]): return usage()
            if cmd == 'see': return _run_agent(rest[0], os.path.join(LIBEXEC, 'sandbox-probe'))[0]
            status, seconds = _run_agent(rest[0])
            print(f'status {status}, {seconds:.1f} seconds', file=out)
            return status
        if cmd == 'new':
            kind, asked, run, names = 'python', None, True, []
            while rest:
                word = rest.pop(0)
                if word == '--shell': kind = 'shell'
                elif word == '--no-run': run = False
                elif word == '--model' and rest: asked = rest.pop(0)
                elif word.startswith('--model=') and word != '--model=': asked = word.split('=', 1)[1]
                elif word.startswith('-'): return usage()
                else: names.append(word)
            if len(names) != 1: return usage()
            if not NAME.match(names[0]):
                print('nobby-agent: a name is lower-case letters, digits and "-", and begins with a letter or a digit.', file=err)
                return 2
            return new(names[0], kind, asked, run, out)
    except Refused as e:
        print(f'nobby-agent: {e}', file=err)
        return 1
    except model.Error as e:
        print(f'nobby-agent: {e}', file=err)
        return 1
    return usage()
