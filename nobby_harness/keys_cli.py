# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby keys: the key proxy for a person (nobby_harness/key_proxy.py).

    nobby keys add SERVICE... [--port PORT] [--cap N]        the key proxy holds the keys of these model services
    nobby keys grant AGENT SERVICE                           make a token and put it into the agent itself, for a kind the harness knows
    nobby keys grant AGENT SERVICE --show [--like PREFIX]    make a token for any agent, and show it this once
    nobby keys revoke AGENT                                  revoke the agent's tokens, at once
    nobby keys list                                          each agent with a token, and its requests today

The key proxy holds the keys of model services so that an agent holds none. An agent's own client
is pointed at the proxy and given a token in place of the key; the proxy puts the real key in.

setup writes the proxy's settings, /etc/nobby-agents/key-proxy.conf, and the lines that hand it
the keys of the services named, as private items of its unit. Each SERVICE is a model service
there already is (nobby model list). --cap is the most requests each agent may make in a day. A request the service answers 404 or
405, an address or a method it has not, is not one of them.
It starts and enables nothing, and says the command that does. Two more lines may be written in
the settings by hand, and setup keeps them: requests, the most requests one agent may have under
way at once (16), and connections, the most the proxy holds at once (256).

token makes a token for an agent and prints it once, with the address the agent's client is to be
given. Only the token's SHA-256 is kept. The token begins as keys of that kind are known to
begin (sk-ant-api03-, sk-proj-, sk- and so on), for a client that goes by that, and holds nothing
else of the key; --like gives another beginning. The token is good for that model service and
no other. It is one more token: the agent's older ones stay good until revoke.

give is token for an agent the harness knows (nobby_harness/agents: openclaw, hermes). It makes
the token and gives the agent the address and the token itself, with the agent's own commands,
run inside the agent while it runs; then it starts the agent again. The token is never shown.
The agent's own program is worked out from its unit; --with "PROGRAM WORDS" names it. The agent
is told the provider SERVICE unless --provider names the one it calls it by. Once the agent has
its new token, the tokens it had for that model service are taken away. When one of the
agent's commands fails, the token is taken away again and the agent is left as it was found,
but for a setting an earlier command changed.

revoke takes away every token of an agent. The proxy refuses the agent's next request.

list reads the proxy's own lines for today. For each agent: how many requests the model service
answered; how many the service refused or did not answer, by its status; and how many the proxy
refused and did not send on, by the reason. Then the requests that carried no token the proxy
gave. A status of the service's is the service's word, which the agent also got: 401 or 403,
the key; 400, the request or the account; 429, too many; 404, an address the service has not.

Run them as root. Exit status: 1 when something could not be done, 2 when the command line is
wrong.
"""
import os, pwd, re, shlex, subprocess, sys, time
from . import agents, config, key_proxy, model, paths

USAGE = __doc__.split('\n\n')[1]
USER = 'nobby-keys'                    # the proxy's own user, made when the package is installed
UNIT = 'nobby-key-proxy.service'
DROPINS = '/etc/systemd/system'        # where setup writes the unit's drop-in
DROPIN = '10-keys.conf'
PORT = 9400

class Refused(Exception): pass
class NotUp(Refused):
    """The agent was given its token, and did not come up again to read it."""

def dropin(): return os.path.join(DROPINS, UNIT + '.d', DROPIN)
def _root(): return os.geteuid() == 0
def _owner():
    """The proxy's user -> (uid, gid). Refused when the package has not made it."""
    try: u = pwd.getpwnam(USER)
    except KeyError: raise Refused(f'there is no user {USER}: the package makes it when it is installed') from None
    return u.pw_uid, u.pw_gid
def _systemctl(*argv): return subprocess.run(['systemctl', *argv], capture_output=True, text=True)
def _property(name, which):
    """One property of a unit as systemd holds it now. None when systemd did not answer: an
    answer that was not given is never read as one."""
    r = _systemctl('show', name, '-p', which, '--value')
    return (r.stdout or '').strip() if r.returncode == 0 else None
def _journal():
    """The proxy's own lines since the day began."""
    return subprocess.run(['journalctl', '-u', UNIT, '-o', 'cat', '--no-pager', '--since', 'today'], capture_output=True, text=True).stdout

def _inside(agent, argv, text):
    """Run one command inside a running agent -> (status, what it said)."""
    from . import agent_cli
    try: return agent_cli.inside(agent, argv, input=text, capture=True)
    except agent_cli.Refused as e: raise Refused(str(e)) from None       # it is not running, or is not this caller's to enter
def _unit_command(agent):
    """The command that starts an agent, from its unit: what follows " -- " in its ExecStart."""
    from . import agent_cli
    try:
        with open(os.path.join(agent_cli.UNITS, f'agent-{agent}.service')) as f: lines = f.read().splitlines()
    except OSError: raise Refused(f'there is no agent "{agent}"') from None
    found = [l.strip()[3:] for l in lines if l.strip().startswith('-- ')]
    if not found: raise Refused(f'the unit of the agent "{agent}" does not start it through the sandbox')
    return shlex.split(found[-1])
RETRY = (3, 5)                         # give: how often an agent's own command is tried, and the seconds between
_sleep = time.sleep

def _write(path, text, mode):
    os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as f: f.write(text)
    os.chmod(path + '.new', mode); os.replace(path + '.new', path)

def setup(names, port, cap, out):
    services = [model.service(n) for n in names]         # each is checked; one that is not there is refused
    try: given = key_proxy.settings()['given']          # lines a person added by hand are kept
    except config.ConfigError: given = {}
    lines = (['# Written by nobby keys add. The key proxy holds the keys of these model services.',
              f'[{key_proxy.SETTINGS}]', f'port = {port}', f'services = {" ".join(names)}'] + ([f'cap = {cap}'] if cap else [])
             + [f'{k} = {v}' for k, v in given.items()])
    _write(paths.etc(key_proxy.SETTINGS + '.conf'), '\n'.join(lines) + '\n', 0o644)
    items = sorted({s['key'] for s in services if s['key']})
    _write(dropin(), '# Written by nobby keys add: the keys the proxy holds, as private items of its unit.\n[Service]\n'
           + ''.join(f'LoadCredential={i}:{paths.etc("private", i)}\n' for i in items), 0o644)
    _systemctl('daemon-reload')
    print(f'The key proxy holds the keys of: {", ".join(names)}', file=out)
    print(f'  settings  {paths.etc(key_proxy.SETTINGS + ".conf")}', file=out)
    print(f'  keys      {dropin()}    {len(items)} private item{"" if len(items) == 1 else "s"}', file=out)
    for s in services:
        if not s['key']: print(f'  {s["name"]} has no key: the proxy sends its requests on without one', file=out)
    running = _systemctl('is-active', '--quiet', UNIT).returncode == 0
    print(file=out)
    print(f'{"Start it again, to read this:" if running else "Start it, now and with the machine:"}  '
          f'sudo systemctl {"restart" if running else "enable --now"} {UNIT}', file=out)
    print('Then, for each agent:                 sudo nobby keys grant AGENT SERVICE', file=out)
    return 0

# How keys are known to begin: the part that says what kind of key it is, which the services
# publish. (how the key begins, how the token then begins), the first that fits. A token is given
# one of these and never anything else of the key: the part after it is the secret, and a "-" can
# be one of its characters. The beginning matters to an agent: Hermes Agent takes a key that
# begins sk-ant- without a kind it knows for a sign-in token, asks the service in that way, and is
# refused. So a key of Anthropic's whose kind is not listed gets the beginning of an API key.
BEGINNINGS = (('sk-ant-usr-', 'sk-ant-usr-'), ('sk-ant-api03-', 'sk-ant-api03-'), ('sk-ant-', 'sk-ant-api03-'),
              ('sk-proj-', 'sk-proj-'), ('sk-or-v1-', 'sk-or-v1-'), ('sk-', 'sk-'), ('gsk_', 'gsk_'), ('xai-', 'xai-'), ('nvapi-', 'nvapi-'))

def _beginning(svc):
    """How a token for this service begins: by how its key begins, from the list; '' when the key
    begins in no way that is listed, or there is none."""
    try: key = model.key(svc) or ''
    except model.Error: return ''
    return next((use for begins, use in BEGINNINGS if key.startswith(begins)), '')

def _make(agent, name, like):
    """Make a token for an agent -> (the token, the proxy's settings)."""
    s = key_proxy.settings()
    if name not in s['services']:
        raise Refused(f'the key proxy does not serve "{name}". It serves: {", ".join(s["services"])}. To change that: sudo nobby keys add SERVICE...')
    if not key_proxy.AGENT.match(agent): raise Refused('an agent\'s name is lower-case letters, digits and "-"')
    uid, gid = _owner()
    path = key_proxy.tokens_file()
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path), 0o700); os.chown(os.path.dirname(path), uid, gid)
    made = key_proxy.issue(path, agent, like if like is not None else _beginning(model.service(name)), service=name)
    os.chown(path, uid, gid)
    return made, s

def token(agent, name, like, out):
    made, s = _make(agent, name, like)
    print(f'A token for the agent "{agent}". It is shown this once; only its SHA-256 is kept.', file=out)
    print(file=out)
    print(f'  address   http://127.0.0.1:{s["port"]}/{name}', file=out)
    print(f'  token     {made}', file=out)
    if like is None and not _beginning(model.service(name)) and model.service(name)['key']:
        print('  The service\'s key begins in no way that is listed, so the token has no beginning of that kind.', file=out)
        print('  An agent that goes by how a key begins may need one: --like PREFIX.', file=out)
    print(file=out)
    print('Give the agent\'s own client that address in place of the service\'s, and the token in place of the key.', file=out)
    print(f'A key the agent held before is still in its files: change that key where it was made.', file=out)
    print(f'Take the token away:  sudo nobby keys revoke {agent}', file=out)
    return 0

def ready(name, kind, command, provider, program=None):
    """Whether an agent of that kind, started by that command, can be given a token for that
    service -> (its file, its own program, the address, the provider). Refused with the reason.
    program: the words of its own program, when the person names it; otherwise it is worked out."""
    try: recipe = agents.recipe(kind)
    except KeyError: raise Refused(f'the harness knows no agent "{kind}". It knows: {", ".join(agents.names())}. For another, give it by hand: sudo nobby keys grant AGENT SERVICE') from None
    try: s = key_proxy.settings()
    except config.ConfigError as e: raise Refused(str(e)) from None
    if name not in s['services']:
        raise Refused(f'the key proxy does not serve "{name}". It serves: {", ".join(s["services"])}. To change that: sudo nobby keys add SERVICE...')
    cli = shlex.split(program) if program else recipe.cli(command)
    if not cli: raise Refused(f'{recipe.SUMMARY}\'s own program cannot be worked out from the command that starts it. Name it: sudo nobby keys grant AGENT {name} --with "PROGRAM"')
    address, provider = f'http://127.0.0.1:{s["port"]}/{name}', provider or name
    why = recipe.wrong(address, provider)
    if why: raise Refused(why)
    return recipe, cli, address, provider

def give(agent, name, kind, program, provider, out, command=None):
    """Make a token and give it to the agent itself, with the agent's own commands. command: the
    command that starts the agent, when the caller has it; otherwise it is read from the unit."""
    recipe, cli, address, provider = ready(name, kind, None if program else (command or _unit_command(agent)), provider, program)
    made, _ = _make(agent, name, None)
    try:
        for words, text, may_fail in recipe.steps(address, provider):
            for attempt in range(RETRY[0]):
                status, said = _inside(agent, cli + [w.replace('{token}', made) for w in words], text.replace('{token}', made) if text else None)
                if not status or may_fail: break
                if attempt + 1 < RETRY[0]: _sleep(RETRY[1])
            if status and not may_fail:
                last = (said.replace(made, '<the token>').strip().splitlines() or ['it said nothing'])[-1][:200]
                raise Refused(f'{recipe.SUMMARY}\'s own command failed with status {status}: {" ".join(w for w in words if "{token}" not in w)}. It said: {last}')
    except BaseException:                 # whatever went wrong, the token made for this is not left behind
        key_proxy.revoke(key_proxy.tokens_file(), agent, only=made)
        raise
    older = key_proxy.revoke(key_proxy.tokens_file(), agent, service=name, keep=made)   # it holds the new one now
    before = f' The {older} token{"" if older == 1 else "s"} it had for {name} before {"was" if older == 1 else "were"} taken away.' if older else ''
    # It reads the address and the token when it starts. That it started again is systemd's to say, not this command's.
    service = f'agent-{agent}.service'
    r = _systemctl('restart', service)
    state = _property(service, 'ActiveState') if r.returncode == 0 else None
    if state != 'active':
        if r.returncode: why = 'systemd could not start it again: ' + ((getattr(r, 'stderr', '') or '').strip().splitlines() or [f'status {r.returncode}'])[-1][:200].rstrip('.')
        else: why = f'systemd says it is "{state}"' if state else 'systemd did not say whether it runs'
        raise NotUp(f'the agent "{agent}" ({recipe.SUMMARY}) was given the address of the key proxy and a token of its own for {name}, and did not come up again to read them: {why}.'
                    f'{before} If it still runs, it has not read them{", and the proxy refuses the token it holds" if older else ""}.'
                    f' Start it again:  sudo systemctl restart {service}')
    print(f'The agent "{agent}" ({recipe.SUMMARY}) now asks {name} through the key proxy, with a token of its own.', file=out)
    print(f'  address   {address}    given to it as the address of its provider "{provider}"', file=out)
    print('  token     given to the agent, not shown; only its SHA-256 is kept', file=out)
    print('It was started again, to read them.' + before, file=out)
    print('A key the agent held before is still in its files: change that key where it was made.', file=out)
    print(f'Take the token away:  sudo nobby keys revoke {agent}', file=out)
    return 0

def revoke(agent, out):
    n = key_proxy.revoke(key_proxy.tokens_file(), agent)
    if not n: raise Refused(f'the agent "{agent}" has no token')
    print(f'Took away {n} token{"" if n == 1 else "s"} of the agent "{agent}". The proxy refuses its next request.', file=out)
    return 0

LINE = re.compile(r'agent=(\S+) (?:service=(\S+)|refused=(\S+)) \S+ (\S+) (\S+)')

def tally(text):
    """The proxy's lines -> {agent: {service: {'answered': n, 'service': {status: n}, 'here': {why: n}}}}.
    answered: the model service answered the request. service: the service refused it or did not
    answer, by its status. here: the proxy refused it and sent nothing on, by the reason. The
    agent '-' is a request that carried no token the proxy gave. A request the proxy refused
    names its service by the first part of its path, '-' when it has none."""
    out = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if not m: continue
        agent, service, why, path, status = m.groups()
        if why: service = path.lstrip('/').split('/')[0] or '-'
        row = out.setdefault(agent, {}).setdefault(service, {'answered': 0, 'service': {}, 'here': {}})
        if why: row['here'][why] = row['here'].get(why, 0) + 1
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
    today = tally(_journal())
    try: s = key_proxy.settings(); head = f'serves {", ".join(s["services"])} on 127.0.0.1:{s["port"]}' + (f', {s["cap"]} requests a day for each agent' if s['cap'] else ', no limit on requests')
    except config.ConfigError as e: head = f'not set up ({e})'
    running = _systemctl('is-active', '--quiet', UNIT).returncode == 0
    print(f'The key proxy is {"running" if running else "not running"}: {head}', file=out)
    names = sorted(set(holders) | (set(today) - {'-'}))
    if not names: print('No agent has a token.', file=out)
    for a in names:
        held = sorted(holders.get(a, []))
        print(f'  {a:<24} ' + (f'{len(held)} token{"" if len(held) == 1 else "s"}, for {", ".join(held)}' if held else '0 tokens, taken away'), file=out)
        for service, row in sorted(today.get(a, {}).items()):
            print(f'      {service:<20} today: {row["answered"]} answered', file=out)
            if row['service']: print(f'      {"":<20} the model service refused or did not answer: {_by(row["service"])}', file=out)
            if row['here']: print(f'      {"":<20} the proxy refused, and sent nothing on: {_by(row["here"])}', file=out)
    none = {}
    for row in today.get('-', {}).values():
        for why, n in row['here'].items(): none[why] = none.get(why, 0) + n
    if none: print(f'  requests today with no token the proxy gave, refused: {_by(none)}', file=out)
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
        if cmd != 'give' and (kind, program, provider) != (None, None, None): return usage()
        if any(w.startswith('-') for w in rest): return usage()
        if cmd == 'list' and not rest and (port, cap, like) == (None, None, None): return list_(out)
        if not _root():
            print('nobby keys: run it as root', file=err); return 1
        if cmd == 'setup' and rest and like is None:
            for value, least in ((port, 1024), (cap, 1)):
                if value is not None and not (value.isdigit() and least <= int(value) <= (65535 if value is port else 10 ** 9)): return usage()
            return setup(rest, int(port or PORT), int(cap) if cap else None, out)
        if cmd == 'token' and len(rest) == 2 and (port, cap) == (None, None): return token(rest[0], rest[1], like, out)
        if cmd == 'give' and len(rest) == 2 and kind is None: kind = agents.kind_of(rest[0], DROPINS) or None
        if cmd == 'give' and len(rest) == 2 and kind and (port, cap, like) == (None, None, None):
            agents.remember(rest[0], kind, DROPINS, reload=lambda: _systemctl('daemon-reload'))   # give starts the agent again: systemd has to have read the line
            return give(rest[0], rest[1], kind, program, provider, out)
        if cmd == 'revoke' and len(rest) == 1 and (port, cap, like) == (None, None, None): return revoke(rest[0], out)
    except IndexError: return usage()
    except (Refused, config.ConfigError, model.Error) as e:
        print(f'nobby keys: {e}', file=err); return 1
    return usage()
