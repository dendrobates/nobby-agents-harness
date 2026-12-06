# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-service: a person sees which shared services are declared, sets one
up, and looks for what is wrong. What a service is, is in service.py; this file reads arguments
and prints. Design: docs/design/services.md.

    nobby-service list                  the declared services, whether each runs, and for whom
    nobby-service setup NAME            make the service's user, socket folder and drop-in (root)
    nobby-service check                 look for what is wrong with the setup

setup starts nothing and enables nothing. Exit status: 0 done, 1 not done or check found
something wrong, 2 the command line is wrong.
"""
import grp, os, pwd, re, subprocess, sys
from . import config, paths, service

USAGE = __doc__.split('\n\n')[1]
PREFIX, CALLERS, AGENTS_USER = 'nobby-svc-', 'nobby-callers', 'nobby-agents'
LONGEST = 32 - len(PREFIX)             # a user name holds 32 characters
DROPINS = '/etc/systemd/system'        # where setup writes a service's drop-in
DROPIN = '10-private-item.conf'
TMPFILES = '/etc/tmpfiles.d'           # where setup writes the line that makes a service's socket folder
UNIT_DIRS = ('/etc/systemd/system', '/run/systemd/system', '/usr/lib/systemd/system')   # where units and their drop-ins are

class Refused(Exception):
    """The command cannot do what was asked, and says why."""

def user(name): return PREFIX + name
def unit(name): return f'nobby-service@{name}.service'
def dropin(name): return os.path.join(DROPINS, unit(name) + '.d', DROPIN)
def item(private): return paths.etc('private', private)
def tmpfile(name): return os.path.join(TMPFILES, f'nobby-service-{name}.conf')
def grant(name, agent): return '--ro-try ' + paths.service('run', name, agent)
def strict(name, agent): return '--ro ' + paths.service('run', name, agent)

# ---- what this machine has. Tests replace these; nothing else here asks the machine.

def _user(name):
    """Whether this machine has the user."""
    try: pwd.getpwnam(name); return True
    except KeyError: return False

def _in_group(login, group):
    """Whether the user is a member of the group. None when there is no such group."""
    try: g = grp.getgrnam(group)
    except KeyError: return None
    try: return login in g.gr_mem or pwd.getpwnam(login).pw_gid == g.gr_gid
    except KeyError: return False

def _active(unit_name):
    """Whether systemd says the unit is running."""
    try: return subprocess.run(['systemctl', 'is-active', '--quiet', unit_name], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError): return False

def _units():
    """{agent: the text of its unit file and of every drop-in for it} for every agent-*.service
    this machine has. A grant made in a drop-in counts the same as one in the unit file."""
    out = {}
    try:
        listed = subprocess.run(['systemctl', 'list-unit-files', 'agent-*.service', '--no-legend', '--plain'], capture_output=True, text=True, timeout=10).stdout
        for line in listed.splitlines():
            name = line.split()[0] if line.split() else ''
            if not (name.startswith('agent-') and name.endswith('.service')) or '@' in name: continue
            text = subprocess.run(['systemctl', 'cat', '--no-pager', name], capture_output=True, text=True, timeout=10).stdout
            if text.strip(): out[name[len('agent-'):-len('.service')]] = text
    except (OSError, subprocess.SubprocessError): pass
    return out

def _loaders(private):
    """The unit files and drop-ins on this machine that grant the private item `private`."""
    out, line = [], re.compile(r'^LoadCredential(Encrypted)?=' + re.escape(private) + r':', re.M)
    for top in UNIT_DIRS:
        for folder, _, files in os.walk(top):
            for name in files:
                if not name.endswith(('.service', '.conf')): continue
                path = os.path.join(folder, name)
                try:
                    with open(path) as f:
                        if line.search(f.read()): out.append(path)
                except OSError: pass
    return sorted(set(out))

def _shared(name, decl):
    """Who else holds the private item this service's declaration names -> a list of words. A
    service is meant to hold an item of its own: one that another unit also loads is a secret two
    programs can read."""
    private, out = decl['private'], []
    for other in service.declared():
        if other == name: continue
        try:
            if service.declaration(other)['private'] == private: out.append(f'the service {other}')
        except config.ConfigError: pass
    out += [p for p in _loaders(private) if p != dropin(name) and not p.startswith(os.path.join(DROPINS, 'nobby-service@'))]
    return out

def _there(path):
    """Whether the file exists. None when this person may not look: the private items store is
    root's, and a missing file and a hidden one must not be told the same way."""
    try: os.stat(path); return True
    except FileNotFoundError: return False
    except OSError: return None

def _root():
    """Whether the person running this is root."""
    return os.geteuid() == 0

def _do(argv):
    """Run a command that changes the machine. Refused, with its last line, when it fails."""
    try: r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e: raise Refused(f'{argv[0]} could not be run ({e})') from None
    if r.returncode: raise Refused(f'{" ".join(argv[:2])} failed: {(r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else "exit " + str(r.returncode)}')

# ---- the commands

def _declaration(name):
    """service.declaration, and the one limit that comes from the user's name."""
    decl = service.declaration(name)
    if len(name) > LONGEST:
        raise config.ConfigError(f'{decl["source"]}: the name "{name}" is longer than {LONGEST} characters, so its user {user(name)} cannot be made')
    return decl

def list_(out):
    rows = []
    for name in service.declared():
        try: decl = _declaration(name); state = 'running' if _active(unit(name)) else 'not running'; summary = decl['summary']
        except config.ConfigError: state, summary = 'WRONG', 'its declaration does not read (nobby-service check)'
        try: agents = ' '.join(service.served(name)) or 'nobody'
        except config.ConfigError: agents = '?'
        rows.append((name, state, 'serves ' + agents, summary))
    if not rows: print('no service is declared', file=out); return
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    for row in rows: print('  '.join(row[i].ljust(widths[i]) for i in range(3)) + '  ' + row[3], file=out)

def _dropin_text(name, private):
    return (f'# Written by nobby-service setup {name}, from the service\'s declaration. The next setup writes\n'
            f'# it again, so a change made here is lost: change the declaration.\n'
            f'[Service]\nLoadCredential={private}:{item(private)}\n')

def _tmpfile_text(name):
    return (f'# Written by nobby-service setup {name}. The socket folder of the shared service {name}: its\n'
            f'# own user, the group agents connect through, and the bit that gives that group to what is\n'
            f'# made inside. /run is empty after a boot; systemd-tmpfiles makes the folder again.\n'
            f'd {paths.service("run", name)} 2750 {user(name)} {CALLERS} -\n')

def setup(name, out):
    """Make what the service needs before its unit can start: its user, its socket folder, and
    the drop-in that grants it the private item its declaration names. Starts and enables nothing."""
    decl = _declaration(name)
    if not _root(): raise Refused('setup makes a user and writes a unit drop-in: run it with sudo')
    if _in_group(AGENTS_USER, CALLERS) is None:
        raise Refused(f'this machine has no group {CALLERS}; is nobby-agents-harness installed?')
    login = user(name)
    if _user(login): print(f'user {login} is there already', file=out)
    else:
        _do(['adduser', '--system', '--group', '--quiet', '--home', paths.service('state', name), '--no-create-home',
             '--shell', '/usr/sbin/nologin', '--comment', f'nobby-agents shared service {name}', login])
        print(f'made user {login}', file=out)
    lines = tmpfile(name)
    os.makedirs(os.path.dirname(lines), mode=0o755, exist_ok=True)
    with open(lines + '.new', 'w') as f: f.write(_tmpfile_text(name))
    os.chmod(lines + '.new', 0o644); os.replace(lines + '.new', lines)
    _do(['systemd-tmpfiles', '--create', lines])
    print(f'wrote {lines}: its socket folder {paths.service("run", name)} is made now and at every boot', file=out)
    path = dropin(name)
    if decl['private']:
        os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
        with open(path + '.new', 'w') as f: f.write(_dropin_text(name, decl['private']))
        os.chmod(path + '.new', 0o644); os.replace(path + '.new', path)
        print(f'wrote {path}: the unit is granted the private item "{decl["private"]}"', file=out)
        shared = _shared(name, decl)
        if shared: print(f'NOTE: the private item "{decl["private"]}" is also held by {", ".join(shared)}. A service is meant to hold an item of its own.', file=out)
    elif os.path.exists(path):
        os.unlink(path); print(f'removed {path}: the declaration names no private item now', file=out)
    _do(['systemctl', 'daemon-reload'])
    print('What is left for you:', file=out)
    if decl['private'] and not _there(item(decl['private'])):
        print(f'  make the private item {item(decl["private"])} (root only, mode 600), with a section [{name}]', file=out)
    agents = service.served(name)
    if not agents:
        print(f'  list the agents it serves in {paths.etc(service.OWNERS + ".conf")}:', file=out)
        print(f'      [{name}]', file=out); print('      agents = <agent> <agent>', file=out)
    for agent in agents:
        print(f'  agent {agent}: its unit needs this line among its sandbox grants:', file=out)
        print(f'      {grant(name, agent)} \\', file=out)
    print(f'  start it: systemctl enable --now {unit(name)}', file=out)

def check(out):
    wrong = []
    def ok(text): print(f'ok     {text}', file=out)
    def bad(text): wrong.append(text); print(f'WRONG  {text}', file=out)
    member = _in_group(AGENTS_USER, CALLERS)
    if member is None: bad(f'there is no group {CALLERS}')
    elif not member: bad(f'{AGENTS_USER} is not in the group {CALLERS}, so no agent can connect to a service (sudo adduser {AGENTS_USER} {CALLERS})')
    else: ok(f'{AGENTS_USER} is in the group {CALLERS}')
    names = service.declared()
    try: owners = config.load(service.OWNERS)
    except config.Missing: owners = {}
    except config.ConfigError as e: bad(str(e)); owners = {}
    for section in owners:
        if section not in names: bad(f'{paths.etc(service.OWNERS + ".conf")}: [{section}] is a service nobody declared')
    if not names: ok('no service is declared')
    units = _units() if names else {}
    for agent, text in sorted(units.items()):      # the sandbox is what tells one agent from another
        if re.search(rf'^User={AGENTS_USER}\s*$', text, re.M) and not re.search(r'^ExecStart=\S*/sandbox[\s\\]', text, re.M):
            bad(f'the unit of {agent} runs as {AGENTS_USER} without the sandbox, so it can connect to every agent\'s socket of every service and be taken for that agent')
    for name in names:
        before = len(wrong)
        try: decl = _declaration(name)
        except config.ConfigError as e: bad(str(e)); continue
        try:
            with open(tmpfile(name)) as f: lines = f.read()
        except OSError: lines = None
        if not _user(user(name)): bad(f'{name}: there is no user {user(name)} (sudo nobby-service setup {name})')
        elif lines != _tmpfile_text(name): bad(f'{name}: {tmpfile(name)} does not make its socket folder, so the service cannot start after a boot (sudo nobby-service setup {name})')
        path = dropin(name)
        try:
            with open(path) as f: written = f.read()
        except OSError: written = None
        if decl['private']:
            if written != _dropin_text(name, decl['private']): bad(f'{name}: {path} does not grant the private item "{decl["private"]}" (sudo nobby-service setup {name})')
            if _there(item(decl['private'])) is False: bad(f'{name}: the private item {item(decl["private"])} does not exist')
            shared = _shared(name, decl)
            if shared: bad(f'{name}: the private item "{decl["private"]}" is also held by {", ".join(shared)}; a service is meant to hold an item of its own')
        elif written is not None: bad(f'{name}: {path} grants a private item the declaration no longer names (sudo nobby-service setup {name})')
        try: agents = service.served(name)
        except config.ConfigError as e: bad(str(e)); agents = []
        root = paths.service('run', name)
        for agent in agents:
            if agent not in units: bad(f'{name}: {agent} is listed, and there is no unit agent-{agent}.service to give it the socket')
            elif strict(name, agent) in units[agent]:
                bad(f'{name}: the unit of {agent} adds its socket folder back with --ro; while the service is not running the agent cannot start at all. Use {grant(name, agent)}')
            elif grant(name, agent) not in units[agent]: bad(f'{name}: {agent} is listed, and its unit does not have the line {grant(name, agent)}')
        for agent, text in sorted(units.items()):
            for other in sorted(set(re.findall(re.escape(root) + r'/([a-z0-9_-]+)', text))):
                if other != agent: bad(f'{name}: the unit of {agent} adds back the socket folder of {other}; a service would take it for {other}')
                elif agent not in agents: bad(f'{name}: the unit of {agent} has the socket line, and the owner\'s file does not list {agent}, so there is no socket')
            for added in sorted(set(p.rstrip('/') or '/' for p in re.findall(r'--(?:ro|ro-try|rw)\s+(\S+)', text))):
                if added == root: bad(f'{name}: the unit of {agent} adds back the whole folder {root}, every agent\'s socket')
                elif root.startswith(added.rstrip('/') + '/'): bad(f'{name}: the unit of {agent} adds back {added}, which holds every agent\'s socket of {name}')
        if len(wrong) == before:
            ok(f'{name}: {"running" if _active(unit(name)) else "not running"}; serves ' + (', '.join(agents) or 'nobody yet') + '; its user, its drop-in and the agents\' units agree')
    print('nothing wrong found' if not wrong else f'{len(wrong)} thing(s) wrong', file=out)
    return not wrong

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv or argv[0] in ('-h', '--help'): return usage()
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == 'list' and not rest: list_(out); return 0
        if cmd == 'setup' and len(rest) == 1: setup(rest[0], out); return 0
        if cmd == 'check' and not rest: return 0 if check(out) else 1
    except (Refused, config.ConfigError) as e:
        print(f'nobby-service: {e}', file=err); return 1
    return usage()
