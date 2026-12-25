# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby keys: the key proxy for a person (nobby_harness/key_proxy.py).

    nobby keys add SERVICE... [--port PORT] [--cap N]        the key proxy holds the keys of these model services
    nobby keys grant AGENT SERVICE                           create a token and set it in the agent, for a kind the harness knows
    nobby keys grant AGENT SERVICE --show [--like PREFIX]    create a token for any agent, and show it once
    nobby keys revoke AGENT                                  revoke the agent's tokens, at once
    nobby keys list                                          each agent with a token, and its requests today

The key proxy holds the keys of model services so that an agent holds none. An agent's own client
is pointed at the proxy and given a token in place of the key; the proxy adds the real key.

add writes the proxy's settings, /etc/nobby-agents/key-proxy.conf, and the drop-in that loads
the keys of the named services into its unit as systemd credentials. Each SERVICE is an existing
model service (nobby model list). --cap is the number of requests each agent may make in a day.
A request the service answers with 404 or 405, an unknown path or method, is not counted.
It starts and enables nothing, and prints the command that does. Three more settings may be
added to the file by hand, and add keeps them: requests, the most requests one agent may have in
progress at once (16); agent_connections, the most connections one agent may have at once (32);
and connections, the most connections the proxy holds at once (256).

The proxy serves the unit of an agent only. It reads the systemd unit of each caller from the
kernel, and a request must come from the unit of the agent its token was issued to. A program
started by hand is in no agent's unit: run it inside the agent with sudo nobby exec AGENT -- COMMAND.

grant --show creates a token for an agent and prints it once, with the address to give the
agent's client. Only the token's SHA-256 is stored. The token starts with the prefix that keys
of that kind have (sk-ant-api03-, sk-proj-, sk- and so on), for a client that checks the prefix,
and contains nothing else of the key; --like gives another prefix. The token is valid for that
model service and no other. It is an additional token: the agent's older ones stay valid until
revoke.

grant without --show is for an agent the harness knows (nobby_harness/agents: openclaw, hermes).
It creates the token and sets the address and the token in the agent, with the agent's own
commands, run inside the agent while it runs; then it restarts the agent. The token is never
shown. The agent's own program is determined from its unit; --with "PROGRAM WORDS" names it. The
agent is given the provider name SERVICE unless --provider gives the name the agent uses for it.
Once the agent has its new token, the tokens it had for that model service are revoked. When
one of the agent's commands fails, the token is revoked and the agent is left as it was found,
except for a setting an earlier command changed.

revoke invalidates every token of an agent. The proxy refuses the agent's next request.

list reads the proxy's journal lines for today. For each agent: how many requests the model
service answered; how many the service refused or did not respond, by HTTP status; and how many
the proxy refused and did not forward, by reason. Then the connections and requests it refused
that came from no agent's unit, or carried no token it issued. A status from the service is the HTTP status the service returned, which the agent
also received: 401 or 403, the key; 400, the request or the account; 429, rate limited; 404, a
path the service does not have.

Run them as root. Exit status: 1 when something could not be done, 2 when the command line is
wrong.
"""
import os, pwd, re, shlex, subprocess, sys, time
from . import agents, config, key_proxy, model, paths

USAGE = __doc__.split('\n\n')[1]
USER = 'nobby-keys'                    # the proxy's own user, created when the package is installed
UNIT = 'nobby-key-proxy.service'
DROPINS = '/etc/systemd/system'        # where setup writes the unit's drop-in
DROPIN = '10-keys.conf'
PORT = 9400

class Refused(Exception): pass
class NotUp(Refused):
    """The agent was given its token, and did not start after the restart to load it."""

def dropin(): return os.path.join(DROPINS, UNIT + '.d', DROPIN)
def _root(): return os.geteuid() == 0
def _owner():
    """The proxy's user -> (uid, gid). Refused when the package has not created it."""
    try: u = pwd.getpwnam(USER)
    except KeyError: raise Refused(f'there is no user {USER}: the package creates it when it is installed') from None
    return u.pw_uid, u.pw_gid
def _systemctl(*argv): return subprocess.run(['systemctl', *argv], capture_output=True, text=True)
def _property(name, which):
    """One property of a unit as systemd reports it now. None when systemd did not respond: a
    missing answer is never treated as an answer."""
    r = _systemctl('show', name, '-p', which, '--value')
    return (r.stdout or '').strip() if r.returncode == 0 else None
def _journal():
    """The proxy's journal lines since the start of today."""
    return subprocess.run(['journalctl', '-u', UNIT, '-o', 'cat', '--no-pager', '--since', 'today'], capture_output=True, text=True).stdout
def _readable():
    from . import journal
    return journal.readable()
def _tokens_readable(path):
    """Whether this user can read the tokens file, or see that there is none. Its directory is
    mode 0700 and owned by the key proxy's user, so a user who is not root cannot."""
    return os.access(path, os.R_OK) if os.path.exists(path) else os.access(os.path.dirname(path), os.X_OK) or not os.path.exists(os.path.dirname(path))

def _own_command(agent, argv, text):
    """Run one command of the agent's own program for the harness -> (status, its output). In a transient unit,
    whether the agent is running or not, with nothing read of a running agent's process (nobby_harness/own_command.py)."""
    from . import own_command
    return own_command.run(agent, argv, text)
def _unit_command(agent):
    """The command that starts an agent, from its unit: what follows " -- " in its ExecStart."""
    from . import agent_cli
    try:
        from . import unit_file
        with open(unit_file.source(agent, agent_cli._dirs())) as f: lines = f.read().splitlines()
    except OSError: raise Refused(f'there is no agent "{agent}"') from None
    found = [l.strip()[3:] for l in lines if l.strip().startswith('-- ')]
    if not found: raise Refused(f'the unit of the agent "{agent}" does not start it through the sandbox')
    return shlex.split(found[-1])
RETRY = (3, 5)                         # grant: how many times an agent's own command is tried, and the seconds between
_sleep = time.sleep

def _write(path, text, mode):
    os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as f: f.write(text)
    os.chmod(path + '.new', mode); os.replace(path + '.new', path)

def add(names, port, cap, out):
    services = [model.service(n) for n in names]         # each is checked; one that does not exist is refused
    try: given = key_proxy.settings()['given']          # lines a person added by hand are kept
    except config.ConfigError: given = {}
    lines = (['# Written by nobby keys add. The key proxy holds the keys of these model services.',
              f'[{key_proxy.SETTINGS}]', f'port = {port}', f'services = {" ".join(names)}'] + ([f'cap = {cap}'] if cap else [])
             + [f'{k} = {v}' for k, v in given.items()])
    _write(paths.etc(key_proxy.SETTINGS + '.conf'), '\n'.join(lines) + '\n', 0o644)
    items = sorted({s['key'] for s in services if s['key']})
    _write(dropin(), '# Written by nobby keys add: the keys the proxy holds, as secrets of its unit.\n[Service]\n'
           + ''.join(f'LoadCredential={i}:{paths.etc("private", i)}\n' for i in items), 0o644)
    _systemctl('daemon-reload')
    print(f'The key proxy holds the keys of: {", ".join(names)}', file=out)
    print(f'  settings  {paths.etc(key_proxy.SETTINGS + ".conf")}', file=out)
    print(f'  keys      {dropin()}    {len(items)} secret{"" if len(items) == 1 else "s"}', file=out)
    for s in services:
        if not s['key']: print(f'  {s["name"]} has no key: the proxy forwards its requests without one', file=out)
    running = _systemctl('is-active', '--quiet', UNIT).returncode == 0
    print(file=out)
    print(f'{"Restart it, to load this:" if running else "Start it now and at every boot:"}  '
          f'sudo systemctl {"restart" if running else "enable --now"} {UNIT}', file=out)
    print('Then, for each agent:                 sudo nobby keys grant AGENT SERVICE', file=out)
    return 0

# Key prefixes: the part that identifies the kind of key, which the services
# publish. (the key's prefix, the token's prefix), the first that matches. A token is given
# one of these and never anything else of the key: the part after it is the secret, and a "-" can
# be one of its characters. The prefix matters to an agent: Hermes Agent treats a key that
# starts with sk-ant- and has no kind it knows as a sign-in token, calls the service that way, and is
# refused. So an Anthropic key whose kind is not listed gets the prefix of an API key.
BEGINNINGS = (('sk-ant-usr-', 'sk-ant-usr-'), ('sk-ant-api03-', 'sk-ant-api03-'), ('sk-ant-', 'sk-ant-api03-'),
              ('sk-proj-', 'sk-proj-'), ('sk-or-v1-', 'sk-or-v1-'), ('sk-', 'sk-'), ('gsk_', 'gsk_'), ('xai-', 'xai-'), ('nvapi-', 'nvapi-'))

def _beginning(svc):
    """The prefix of a token for this service: from the list, by its key's prefix; '' when the key
    has no listed prefix, or there is no key."""
    try: key = model.key(svc) or ''
    except model.Error: return ''
    return next((use for begins, use in BEGINNINGS if key.startswith(begins)), '')

def _make(agent, name, like):
    """Create a token for an agent -> (the token, the proxy's settings)."""
    s = key_proxy.settings()
    if name not in s['services']:
        raise Refused(f'the key proxy does not serve "{name}". It serves: {", ".join(s["services"])}. To change that: sudo nobby keys add SERVICE...')
    if not key_proxy.AGENT.match(agent): raise Refused('an agent\'s name is lower-case letters, digits and "-"')
    uid, gid = _owner()
    path = key_proxy.tokens_file()
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path), 0o700); os.chown(os.path.dirname(path), uid, gid)
    # The tokens file gets its owner before it has its name: the running proxy never finds one it cannot read (issue 112).
    made = key_proxy.issue(path, agent, like if like is not None else _beginning(model.service(name)), service=name, owner=(uid, gid))
    return made, s

def grant_show(agent, name, like, out):
    made, s = _make(agent, name, like)
    print(f'A token for the agent "{agent}". It is shown once; only its SHA-256 is stored.', file=out)
    print(file=out)
    print(f'  address   http://127.0.0.1:{s["port"]}/{name}', file=out)
    print(f'  token     {made}', file=out)
    if like is None and not _beginning(model.service(name)) and model.service(name)['key']:
        print('  The service\'s key has no listed prefix, so the token has no such prefix.', file=out)
        print('  An agent that checks a key\'s prefix may need one: --like PREFIX.', file=out)
    print(file=out)
    print('Give the agent\'s own client that address in place of the service\'s, and the token in place of the key.', file=out)
    print(f'A key the agent held before is still in its files: rotate that key with the provider.', file=out)
    print(f'Revoke the token:  sudo nobby keys revoke {agent}', file=out)
    return 0

def ready(name, kind, command, provider, program=None):
    """Whether an agent of that kind, started by that command, can be given a token for that
    service -> (its file, its own program, the address, the provider). Refused with the reason.
    program: the arguments of its own program, when the person names it; otherwise it is determined from the unit."""
    try: recipe = agents.recipe(kind)
    except KeyError: raise Refused(f'the harness does not support the agent kind "{kind}". It supports: {", ".join(agents.names())}. For another, give it by hand: sudo nobby keys grant AGENT SERVICE') from None
    try: s = key_proxy.settings()
    except config.ConfigError as e: raise Refused(str(e)) from None
    if name not in s['services']:
        raise Refused(f'the key proxy does not serve "{name}". It serves: {", ".join(s["services"])}. To change that: sudo nobby keys add SERVICE...')
    cli = shlex.split(program) if program else recipe.cli(command)
    if not cli: raise Refused(f'{recipe.SUMMARY}\'s own program cannot be determined from the command that starts it. Name it: sudo nobby keys grant AGENT {name} --with "PROGRAM"')
    address, provider = f'http://127.0.0.1:{s["port"]}/{name}', provider or name
    why = recipe.wrong(address, provider)
    if why: raise Refused(why)
    return recipe, cli, address, provider

def grant(agent, name, kind, program, provider, out, command=None):
    """Create a token and set it in the agent, with the agent's own commands. command: the
    command that starts the agent, when the caller has it; otherwise it is read from the unit."""
    recipe, cli, address, provider = ready(name, kind, None if program else (command or _unit_command(agent)), provider, program)
    made, _ = _make(agent, name, None)
    try:
        for words, text, may_fail in recipe.steps(address, provider):
            for attempt in range(RETRY[0]):
                status, said = _own_command(agent, cli + [w.replace('{token}', made) for w in words], text.replace('{token}', made) if text else None)
                if not status or may_fail: break
                if attempt + 1 < RETRY[0]: _sleep(RETRY[1])
            if status and not may_fail:
                last = (said.replace(made, '<the token>').strip().splitlines() or ['no output'])[-1][:200]
                raise Refused(f'{recipe.SUMMARY}\'s own command failed with status {status}: {" ".join(w for w in words if "{token}" not in w)}. Its output: {last}')
    except BaseException:                 # whatever went wrong, the token made for this is not left behind
        key_proxy.revoke(key_proxy.tokens_file(), agent, only=made)
        raise
    older = key_proxy.revoke(key_proxy.tokens_file(), agent, service=name, keep=made)   # it holds the new one now
    before = f' The {older} token{"" if older == 1 else "s"} it had for {name} before {"was" if older == 1 else "were"} revoked.' if older else ''
    # It reads the address and the token when it starts. Whether it restarted is taken from systemd, not assumed.
    service = f'agent-{agent}.service'
    r = _systemctl('restart', service)
    state = _property(service, 'ActiveState') if r.returncode == 0 else None
    if state != 'active':
        if r.returncode: why = 'systemd could not restart it: ' + ((getattr(r, 'stderr', '') or '').strip().splitlines() or [f'status {r.returncode}'])[-1][:200].rstrip('.')
        else: why = f'systemd reports it as "{state}"' if state else 'systemd did not report whether it is running'
        raise NotUp(f'the agent "{agent}" ({recipe.SUMMARY}) was given the address of the key proxy and its own token for {name}, and did not start after the restart to load them: {why}.'
                    f'{before} If it is still running, it has not loaded them{", and the proxy refuses the token it holds" if older else ""}.'
                    f' Restart it:  sudo systemctl restart {service}')
    print(f'The agent "{agent}" ({recipe.SUMMARY}) now calls {name} through the key proxy, with its own token.', file=out)
    print(f'  address   {address}    given to it as the address of its provider "{provider}"', file=out)
    print('  token     given to the agent, not shown; only its SHA-256 is stored', file=out)
    print('It was restarted, to load them.' + before, file=out)
    print('A key the agent held before is still in its files: rotate that key with the provider.', file=out)
    print(f'Revoke the token:  sudo nobby keys revoke {agent}', file=out)
    return 0

def revoke(agent, out):
    n = key_proxy.revoke(key_proxy.tokens_file(), agent)
    if not n: raise Refused(f'the agent "{agent}" has no token')
    print(f'Revoked {n} token{"" if n == 1 else "s"} of the agent "{agent}". The proxy refuses its next request.', file=out)
    return 0

LINE = re.compile(r'agent=(\S+) (?:service=(\S+)|refused=(\S+)) \S+ (\S+) (\S+)')
COUNT = re.compile(r' n=(\d+)(?: |$)')

def tally(text):
    """The proxy's lines -> {agent: {service: {'answered': n, 'service': {status: n}, 'here': {why: n}}}}.
    answered: the model service answered the request. service: the service refused it or did not
    answer, by its status. here: the proxy refused it and forwarded nothing, by the reason. The
    agent '-' is a request that carried no token the proxy issued. A request the proxy refused
    names its service by the first part of its path, '-' when it has none."""
    out = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if not m: continue
        agent, service, why, path, status = m.groups()
        if why: service = path.lstrip('/').split('/')[0] or '-'
        row = out.setdefault(agent, {}).setdefault(service, {'answered': 0, 'service': {}, 'here': {}})
        many = COUNT.search(line)                       # a line for connections turned away before a request counts several
        if why: row['here'][why] = row['here'].get(why, 0) + (int(many.group(1)) if many else 1)
        elif status[:1] in '23' and status.isdigit(): row['answered'] += 1
        else: row['service'][status] = row['service'].get(status, 0) + 1
    return out

def _by(counts):
    """{'400': 2, '404': 1} -> '3 (400: 2, 404: 1)'."""
    return f'{sum(counts.values())} (' + ', '.join(f'{k}: {v}' for k, v in sorted(counts.items())) + ')'

def list_(out):
    path = key_proxy.tokens_file()
    agents_, good = key_proxy.known(path), key_proxy.made_for(path)
    holders = {}                                       # agent -> the services its tokens are good for, one for each token
    for h, agent in agents_.items(): holders.setdefault(agent, []).append(good.get(h) or 'every service')
    seen, read = _tokens_readable(path), _readable()
    today = tally(_journal()) if read else {}
    try: s = key_proxy.settings(); head = f'serves {", ".join(s["services"])} on 127.0.0.1:{s["port"]}' + (f', {s["cap"]} requests a day for each agent' if s['cap'] else ', no limit on requests')
    except config.ConfigError as e: head = f'not set up ({e})'
    running = _systemctl('is-active', '--quiet', UNIT).returncode == 0
    print(f'The key proxy is {"running" if running else "not running"}: {head}', file=out)
    names = sorted(set(holders) | (set(today) - {'-'}))
    if not seen: print(f'Which agents hold a token is not known: this user cannot read {path}. Run it with sudo.', file=out)
    elif not names: print('No agent has a token.', file=out)
    if not read: print('The requests of today are not known: this user cannot read the journal of the system. Run it with sudo, or as a member of the group adm or systemd-journal.', file=out)
    for a in names:
        held = sorted(holders.get(a, []))
        print(f'  {a:<24} ' + (f'{len(held)} token{"" if len(held) == 1 else "s"}, for {", ".join(held)}' if held else '0 tokens, revoked' if seen else 'tokens not known'), file=out)
        for service, row in sorted(today.get(a, {}).items()):
            print(f'      {service:<20} today: {row["answered"]} answered', file=out)
            if row['service']: print(f'      {"":<20} the model service refused or did not respond: {_by(row["service"])}', file=out)
            if row['here']: print(f'      {"":<20} the proxy refused, and forwarded nothing: {_by(row["here"])}', file=out)
    none = {}
    for row in today.get('-', {}).values():
        for why, n in row['here'].items(): none[why] = none.get(why, 0) + n
    if none: print(f'  refused today, from no agent\'s unit or with no token the proxy issued: {_by(none)}', file=out)
    return 0

OUTSIDE = ('no-agent-unit', 'token-of-another-agent', 'unidentified')

def check(out):
    """The key proxy's lines of nobby check -> 0 when nothing is wrong, 1 when the proxy is set up and
    does not run. What it refused today because of where it came from is counted, and does not change the status."""
    try: key_proxy.settings()
    except config.Missing:
        print('not set up: there are no settings for the key proxy, so no agent calls a model service through it', file=out); return 0
    except config.ConfigError as e:
        print(f'WRONG  the settings of the key proxy cannot be used: {e}', file=out); return 1
    if _systemctl('is-active', '--quiet', UNIT).returncode != 0:
        print(f'WRONG  the key proxy is set up and is not running, so every agent that calls a model service through it is refused. See: systemctl status {UNIT}', file=out); return 1
    found = {}
    for agent, services in tally(_journal()).items():
        for row in services.values():
            for why, n in row['here'].items():
                if why in OUTSIDE: found[why] = found.get(why, 0) + n
    said = 'the key proxy is running'
    if found: said += ('; refused today for where a connection or a token came from: ' + _by(found) +
                       f'. The units and agents: journalctl -u {UNIT} --since today | grep refused=')
    print(said, file=out)
    return 0

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    cmd, rest = argv[0], list(argv[1:])
    def option(name):
        if name not in rest: return None
        i = rest.index(name)
        if i + 1 >= len(rest): raise IndexError
        value = rest[i + 1]; del rest[i:i + 2]; return value
    try:
        port, cap, like = option('--port'), option('--cap'), option('--like')
        kind, program, provider = option('--kind'), option('--with'), option('--provider')
        show = cmd == 'grant' and '--show' in rest
        if show: rest.remove('--show')
        if (cmd != 'grant' or show) and (kind, program, provider) != (None, None, None): return usage()
        if any(w.startswith('-') for w in rest): return usage()
        if cmd == 'list' and not rest and (port, cap, like) == (None, None, None): return list_(out)
        if not _root():
            print('nobby keys: run it as root', file=err); return 1
        if cmd == 'add' and rest and like is None:
            for value, least in ((port, 1024), (cap, 1)):
                if value is not None and not (value.isdigit() and least <= int(value) <= (65535 if value is port else 10 ** 9)): return usage()
            return add(rest, int(port or PORT), int(cap) if cap else None, out)
        if show: return grant_show(rest[0], rest[1], like, out) if len(rest) == 2 and (port, cap) == (None, None) else usage()
        if cmd == 'grant' and len(rest) == 2 and kind is None: kind = agents.kind_of(rest[0], DROPINS) or None
        if cmd == 'grant' and len(rest) == 2 and kind and (port, cap, like) == (None, None, None):
            if kind not in agents.names(): raise Refused(f'the harness does not support the agent kind "{kind[:40]}". It supports: {", ".join(agents.names())}. Nothing was written')
            agents.remember(rest[0], kind, DROPINS, reload=lambda: _systemctl('daemon-reload'))   # grant restarts the agent: systemd must have loaded the line
            return grant(rest[0], rest[1], kind, program, provider, out)
        if cmd == 'revoke' and len(rest) == 1 and (port, cap, like) == (None, None, None): return revoke(rest[0], out)
    except IndexError: return usage()
    except (Refused, config.ConfigError, model.Error) as e:
        print(f'nobby keys: {e}', file=err); return 1
    return usage()
