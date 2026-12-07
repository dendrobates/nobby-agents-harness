# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby network: which hosts an agent may reach (nobby_harness/host_proxy.py).

    nobby network limit AGENT [HOST...] [--dns]              the agent reaches this machine and the hosts on its list
    nobby network open AGENT                                 remove the limit
    nobby network allow AGENT HOST...                        add hosts to the agent's list
    nobby network deny AGENT HOST...                         remove hosts from the agent's list
    nobby network watch AGENT [--hours N | --stop]           let every host through for a time, and record each
    nobby network list                                       each limited agent
    nobby network show AGENT                                 one agent's list, and the hosts it reached today

limit gives the agent an address of this machine of its own (127.0.1.N), writes its list,
/etc/nobby-agents/hosts/AGENT.conf, and writes a drop-in of its unit. The unit then lets the
agent's processes reach 127.0.0.1 and the agent's own address and nothing else, and tells them of
the egress proxy by the usual variables (HTTPS_PROXY and the rest). The egress proxy,
nobby-host-proxy.service, lets a request through when the host is on the agent's list. limit
starts and enables the egress proxy, and starts the agent again when it runs. The list is empty unless
names are given. Given again for an agent that is limited, it keeps the agent's address and list,
adds the names, and writes the drop-in again.

limit says an agent is limited only when systemd confirms it. Before it writes anything it tries
whether this machine enforces a unit's address rules, with a short transient unit that may reach
no address: where that unit reaches one, no agent is limited here and nothing is written. After
it writes, it asks systemd whether it read its units again, whether it holds the limit for the
agent's unit, whether the unit may reach no more addresses than the limit gives it, and whether
an agent that runs began again. Only an answer systemd gave counts: one it did not give is not
read as "it does not run". Where one of them is not so it says "is not limited yet" and why,
and ends with status 1. A run of an agent that is under way is not ended: limit says that run
is not limited.

The name service is shut for a limited agent: the egress proxy looks names up. --dns opens it
(127.0.0.53 and 127.0.0.54), for an agent that looks a name up itself before it asks, as a
browser does. An agent whose name service is open can send a little out in the names it looks up.
limit without --dns shuts it again.

An agent of a kind the harness knows (nobby_harness/agents: openclaw, hermes) has its kind in
its unit, where nobby adopt --kind wrote it; for one adopted before the kind was kept there,
--kind KIND says it once and it is written into the unit. A part of
such an agent that does not go by the proxy variables, as OpenClaw's browser, is told of the way
out with the agent's own commands, run inside it while it runs, and the agent is started again.
The kind is kept with the list. open takes those settings back the same way, so an agent of such
a kind has to be running to be opened.

A NAME is a host (api.example.com), or "*." and a name of two parts or more for every host
under it (*.example.com). No line lets every host through. A host is reached on ports 443 and
80; another port is written with it (example.com:8443). A numeric address is reached only when
it is written out. allow and deny change the list at once: nothing is started again. A
connection that is open to a host taken off the list is ended within a few seconds.

watch lets every host through for a time and writes each one down, for the list to be made
from: 24 hours unless --hours says another number, 168 at most. It ends by itself. --stop ends
it now. While it watches, the agent is not limited to its list. When the watch ends, by itself
or with --stop, the connections made under it to hosts that are not on the list are ended.

open takes the drop-in and the list away and starts the agent again when it runs: the agent
reaches any host, as before limit.

list reads the egress proxy's own lines for today.

What the limit covers: the processes of the agent's unit. A command run inside the agent with
nobby exec is not one of them and is not limited. A program that does not go by the proxy
variables reaches no other machine at all.

Run them as root; list may be run by anyone who may read the journal. Exit status: 1 when
something could not be done, 2 when the command line is wrong.
"""
import ipaddress, os, re, shlex, socket, subprocess, sys, time
from . import agents, config, host_proxy, paths

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-host-proxy.service'
DROPINS = None                         # where an agent's unit and its drop-ins are: nobby's own folder unless set
DROPIN = '20-hosts.conf'
TELEMETRY = 'nobby-telemetry'            # the telemetry proxy's own list, written by nobby telemetry export
RESOLVER = ('127.0.0.53', '127.0.0.54')   # where systemd's name service listens
WATCH, MOST = 24, 168                  # hours a watch lasts unless told, and at most
FIRST, LAST = 2, 254                   # an agent's address is 127.0.1.N, N from FIRST to LAST
RETRY = (6, 5)                         # an agent's own command: how often it is tried, and the seconds between.
                                       # The agent may have been started again a moment ago, and not be up yet.

class Refused(Exception): pass
class NotUp(Refused):
    """The agent's own parts were told of the egress proxy, and the agent did not come up again."""

def _root(): return os.geteuid() == 0
def _systemctl(*argv): return subprocess.run(['systemctl', *argv], capture_output=True, text=True)
def _journal():
    """The egress proxy's own lines since the day began."""
    return subprocess.run(['journalctl', '-u', UNIT, '-o', 'cat', '--no-pager', '--since', 'today'], capture_output=True, text=True).stdout
_now = time.time

def _units():
    if DROPINS: return DROPINS
    from . import agent_cli
    return agent_cli.UNITS
def unit(agent): return os.path.join(_units(), f'agent-{agent}.service')
def dropin(agent): return os.path.join(unit(agent) + '.d', DROPIN)

def _write(path, text):
    os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, 'w') as f: f.write(text)
    os.chmod(path + '.new', 0o644); os.replace(path + '.new', path)

def _agent(agent):
    if not host_proxy.AGENT.match(agent) or not os.path.exists(unit(agent)): raise Refused(f'there is no agent "{agent}": no {unit(agent)}')

def _line(name, port): return f'{name}:{port}' if port else name
def _names(words):
    """Names as given -> as they are written in a list. Refused with what is wrong with one."""
    try: return [_line(*host_proxy.name(w)) for w in words]
    except ValueError as e: raise Refused(str(e)) from None

def state(agent):
    """A limited agent's file -> {address, names, watch, resolver}; None when it has none."""
    if not os.path.exists(host_proxy.file_of(agent)): return None
    got = host_proxy.read(agent)
    return {'address': got['address'], 'names': [_line(*l) for l in got['rules'].lines], 'watch': got['watch'], 'resolver': got['resolver'], 'kind': got['kind']}

def _limited(agent):
    _agent(agent)
    s = state(agent)
    if s is None: raise Refused(f'the agent "{agent}" is not limited. To limit it: sudo nobby network limit {agent}')
    return s

def save(agent, s):
    lines = ['# Written by nobby network. The hosts this agent may reach through the egress proxy.', '[hosts]', f'address = {s["address"]}',
             f'names = {" ".join(s["names"])}'] + (['resolver = open'] if s['resolver'] else []) + ([f'kind = {s["kind"]}'] if s.get('kind') else []) + ([f'watch = {s["watch"]}'] if s['watch'] else [])
    _write(host_proxy.file_of(agent), '\n'.join(lines) + '\n')

def _free():
    """An address no agent has. Every file must read, so that no address is given twice."""
    taken = {host_proxy.read(a)['address'] for a in host_proxy.agents()}
    for n in range(FIRST, LAST + 1):
        if f'127.0.1.{n}' not in taken: return f'127.0.1.{n}'
    raise Refused('every address from 127.0.1.2 to 127.0.1.254 is an agent\'s already')

def dropin_text(address, port, resolver):
    way = f'http://{address}:{port}'
    return ('# Written by nobby network limit. The agent\'s processes reach this machine at 127.0.0.1, ::1 and the\n'
            '# agent\'s own address, where the egress proxy listens for it, and no other address.\n'
            '[Service]\nIPAddressDeny=any\n'
            f'IPAddressAllow=127.0.0.1 ::1 {address}{"".join(" " + a for a in RESOLVER) if resolver else ""}\n'
            f'Environment=HTTPS_PROXY={way} HTTP_PROXY={way} https_proxy={way} http_proxy={way}\n'
            'Environment=NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost NODE_USE_ENV_PROXY=1\n')

def _active(name): return _systemctl('is-active', '--quiet', name).returncode == 0
def _again(agent):
    """Start the agent again when it runs -> whether it was."""
    if not _active(f'agent-{agent}.service'): return False
    _systemctl('restart', f'agent-{agent}.service'); return True

def _property(name, which):
    """One property of a unit as systemd holds it now. None when systemd did not answer: an
    answer that was not given is never read as one, such as "not running"."""
    r = _systemctl('show', name, '-p', which, '--value')
    return (r.stdout or '').strip() if r.returncode == 0 else None
DOWN = ('inactive', 'failed')          # the states in which nothing of a unit runs
def _loaded(agent):
    """Whether systemd holds the limit for the agent's unit. It is asked of systemd: the drop-in
    being written says only what systemd will hold once it has read its units again."""
    deny = (_property(f'agent-{agent}.service', 'IPAddressDeny') or '').split()
    return '0.0.0.0/0' in deny and '::/0' in deny
def _beyond(agent, address, resolver):
    """The addresses systemd lets the agent's unit reach beyond those the limit gives it -> a
    list, empty when there are none; None when systemd did not say. Another drop-in of the unit
    can add to them, and the unit then reaches more than "this machine and its list"."""
    given = {ipaddress.ip_network(a) for a in ('127.0.0.1', '::1', address) + (RESOLVER if resolver else ())}
    held = _property(f'agent-{agent}.service', 'IPAddressAllow')
    if held is None: return None
    try: return sorted(str(n) for n in {ipaddress.ip_network(a, strict=False) for a in held.split()} - given)
    except ValueError: return None

# One try for each address given as ADDRESS PORT, all at once, a line for each in the order given:
# reached; no-answer or not-permitted, which are what a unit's address rule gives (the kernel drops
# what the unit sends, or says it is not permitted); or failed with what went wrong.
TRY = ('import errno, socket, sys, threading\n'
       'said = {}\n'
       'def one(i):\n'
       '    s = socket.socket(socket.AF_INET6 if ":" in sys.argv[i] else socket.AF_INET); s.settimeout(2)\n'
       '    try: s.connect((sys.argv[i], int(sys.argv[i + 1]))); said[i] = "reached"\n'
       '    except socket.timeout: said[i] = "no-answer"\n'
       '    except PermissionError: said[i] = "not-permitted"\n'
       '    except OSError as e: said[i] = "failed " + str(errno.errorcode.get(e.errno, e.errno))\n'
       'threads = [threading.Thread(target=one, args=(i,)) for i in range(1, len(sys.argv), 2)]\n'
       'for t in threads: t.start()\n'
       'for t in threads: t.join()\n'
       'for i in sorted(said): print(said[i])\n')
def _enforced():
    """Whether this machine enforces a unit's address rules -> True or False; None when it could
    not be tried. systemd accepts the rules on a machine whose kernel or control groups cannot
    enforce them, and runs the unit without them. So it is tried: a short transient unit that may
    reach no address asks listeners of this machine, at 127.0.0.1 and, where the machine has it,
    at ::1, and is kept from each where the rules hold. Kept from it means it got no answer, or
    the kernel said it is not permitted; a try that fails in any other way shows nothing. The
    same unit without the rule has to reach each listener a moment before, or nothing was shown."""
    def tried(*rules):
        argv = ['systemd-run', '--quiet', '--wait', '--pipe', '--collect']
        for r in rules: argv += ['-p', r]
        try: r = subprocess.run(argv + ['/usr/bin/python3', '-I', '-c', TRY] + asked, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError): return None
        return r.stdout.split('\n')[:-1] if r.returncode == 0 else None
    listeners, asked = [], []
    try:
        for family, address in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
            s = socket.socket(family)
            try: s.bind((address, 0)); s.listen(8)
            except OSError:
                s.close()
                if family == socket.AF_INET: return None
                continue                                  # a machine without ::1: there is nothing of it to try
            listeners.append(s); asked += [address, str(s.getsockname()[1])]
        if tried() != ['reached'] * len(listeners): return None
        with_rule = tried('IPAddressDeny=any')
    finally:
        for s in listeners: s.close()
    if with_rule is None or len(with_rule) != len(listeners): return None
    if all(w in ('no-answer', 'not-permitted') for w in with_rule): return True
    return False if 'reached' in with_rule else None

def _until(when): return time.strftime('%Y-%m-%d %H:%M', time.localtime(when))
def _shown(names): return ', '.join(names) if names else 'none: it reaches no other machine'

def _recipe(kind):
    try: return agents.recipe(kind)
    except KeyError: raise Refused(f'the harness knows no agent "{kind}". It knows: {", ".join(agents.names())}') from None

def _command(agent):
    """The command that starts an agent, from its unit: what follows " -- " in its ExecStart."""
    with open(unit(agent)) as f: found = [l.strip()[3:] for l in f.read().splitlines() if l.strip().startswith('-- ')]
    if not found: raise Refused(f'the unit of the agent "{agent}" does not start it through the sandbox')
    return shlex.split(found[-1])

def _own(agent, recipe, way, command=None):
    """Run the agent's own commands that send its own parts through the egress proxy (way None: that take
    that back), inside the agent while it runs -> how many there were."""
    from . import keys_cli
    steps = recipe.network(way) if hasattr(recipe, 'network') else []
    if not steps: return 0
    try:
        cli = recipe.cli(command or _command(agent))
        if not cli: raise Refused(f'{recipe.SUMMARY}\'s own program cannot be worked out from the command that starts it')
        for words, text, may_fail in steps:
            for attempt in range(RETRY[0]):
                try: status, said = keys_cli._inside(agent, cli + words, text)
                except keys_cli.Refused as e: status, said = -1, str(e)       # it is not up: it has no sandbox to run a command in yet
                if not status or (may_fail and status > 0): break
                if attempt + 1 < RETRY[0]: keys_cli._sleep(RETRY[1])
            if status < 0: raise Refused(said)
            if status and not may_fail:
                last = (said.strip().splitlines() or ['it said nothing'])[-1][:200]
                raise Refused(f'{recipe.SUMMARY}\'s own command failed with status {status}: {" ".join(words)}. It said: {last}')
    except keys_cli.Refused as e: raise Refused(str(e)) from None
    return len(steps)

def settle(agent, kind, out, command=None):
    """Tell the own parts of a limited, running agent of that kind of the egress proxy, and start it again."""
    s, recipe = _limited(agent), _recipe(kind)
    n = _own(agent, recipe, f'http://{s["address"]}:{host_proxy.settings()}', command)
    if n:
        service = f'agent-{agent}.service'
        up = _systemctl('restart', service).returncode == 0 and _property(service, 'ActiveState') == 'active'
        print(f'{recipe.SUMMARY}\'s own parts were told of the egress proxy, with {n} of its own settings' + (', and it was started again.' if up else '.'), file=out)
        if not up: raise NotUp(f'It was to be started again to read them, and is not up. See: systemctl status {service}')
    return n

def limit(agent, words, resolver, out, kind=None, own=True):
    """own False: the caller tells the agent's own parts of the egress proxy itself, once the agent runs."""
    _agent(agent)
    names, port = _names(words), host_proxy.settings()
    enforced = _enforced()
    if enforced is False: raise Refused('this machine does not enforce a unit\'s address rules: a unit that may reach no address reached one. An agent cannot be limited here. Nothing was written')
    if enforced is None: raise Refused('whether this machine enforces a unit\'s address rules could not be tried (systemd-run), so an agent is not limited here. Nothing was written')
    was = state(agent)
    if kind: agents.remember(agent, kind, _units())       # an agent adopted before its kind was kept in its unit
    kind = kind or (was or {}).get('kind') or agents.kind_of(agent, _units()) or None
    recipe = _recipe(kind) if kind else None
    resolver = resolver or bool(getattr(recipe, 'RESOLVER', False))
    s = was or {'address': _free(), 'names': [], 'watch': 0}
    s['kind'] = kind
    s['names'] = sorted(set(s['names']) | set(names)); s['resolver'] = resolver
    save(agent, s)
    _write(dropin(agent), dropin_text(s['address'], port, resolver))
    # What was written is not yet what holds. systemd is asked: that it read its units again, that
    # it holds the limit for this unit, and, for an agent that runs, that it was started again.
    service = f'agent-{agent}.service'
    reloaded = _systemctl('daemon-reload').returncode == 0
    _systemctl('enable', '--now', UNIT)
    way, loaded = _active(UNIT), _loaded(agent)       # what systemd holds, whatever daemon-reload said: enabling a unit reads them again too
    beyond = _beyond(agent, s['address'], resolver) if loaded else []
    # Whether it runs, and which start of it this is: systemd gives every start an id of its own.
    # Only an answer systemd gave counts. One it did not give is not "it does not run".
    runs, start = _property(service, 'ActiveState'), _property(service, 'InvocationID')
    again = stopped = unsure = False
    if loaded and not beyond and beyond is not None and runs in ('active', 'reloading'):
        _systemctl('restart', service)                 # what it says is not gone by: systemd is asked what came of it
        runs, now = _property(service, 'ActiveState'), _property(service, 'InvocationID')
        fresh = bool(start) and bool(now) and now != start              # another start of it: what ran before is gone
        again = fresh and runs == 'active'
        stopped = runs in DOWN                                          # down only when systemd gave a down state
        unsure = fresh and not again and not stopped                    # another start, and systemd did not say it is up or down
    unlimited = not again and not stopped and not unsure and runs not in DOWN         # something of it may run as it ran before
    if not loaded or beyond or beyond is None or unlimited:
        print(f'The agent "{agent}" is not limited yet.', file=out)
        if not loaded and not reloaded: print('  systemd could not read its units again (systemctl daemon-reload), so the limit written for its unit is not in force.', file=out)
        elif not loaded: print(f'  systemd does not hold the limit for its unit. See: systemctl show {service} -p IPAddressDeny', file=out)
        elif beyond is None: print(f'  systemd did not say which addresses its unit may reach. See: systemctl show {service} -p IPAddressAllow', file=out)
        elif beyond: print(f'  Its unit may reach more than the limit gives it: {", ".join(beyond)}. Another drop-in of its unit adds that. See: systemctl cat {service}', file=out)
        elif runs in ('activating', 'deactivating'): print(f'  A run of it is under way, and that run is not limited. The limit holds from its next start. To end the run now: sudo systemctl stop {service}', file=out)
        elif runs is None or runs not in ('active', 'reloading'): print(f'  systemd did not say whether it runs, so it is not known that what runs is limited. See: systemctl status {service}', file=out)
        else: print(f'  It could not be started again, and what runs now is not limited. See: systemctl status {service}', file=out)
        print(f'  Its list and the drop-in of its unit are written. Once that is put right:  sudo nobby network limit {agent}', file=out)
        return 1
    print(f'The agent "{agent}" is limited: it reaches this machine and the hosts on its list, and no other.', file=out)
    print(f'  proxy     http://{s["address"]}:{port}    the agent\'s own address; its unit may reach no other agent\'s', file=out)
    print(f'  list      {host_proxy.file_of(agent)}    {_shown(s["names"])}', file=out)
    print(f'  unit      {dropin(agent)}', file=out)
    print(f'  The name service is {"open for it: it can send a little out in the names it looks up" if resolver else "shut for it: the egress proxy looks names up"}.', file=out)
    print('It was started again, to be limited.' if again else f'It was stopped to be limited and did not start again. See: systemctl status {service}' if stopped
          else f'It was started again, to be limited. systemd did not say that it is up ({"state: " + runs if runs else "systemd did not answer"}). See: systemctl status {service}' if unsure
          else 'It is not running: it is limited from its next start.', file=out)
    if not way: print(f'The egress proxy did not start, so the agent reaches no other machine. See: systemctl status {UNIT}', file=out)
    failed = False
    if own and recipe is not None and hasattr(recipe, 'network'):
        if again:
            try: settle(agent, kind, out)
            except NotUp as e: failed = True; print(e, file=out)
            except Refused as e:
                failed = True
                print(f'{recipe.SUMMARY}\'s own parts were not told of the egress proxy, and reach no other machine: {e}', file=out)
                print(f'To try again:  sudo nobby network limit {agent}', file=out)
        else: print(f'{recipe.SUMMARY}\'s own parts are told of the egress proxy with its own commands while it runs. Once it runs:  sudo nobby network limit {agent}', file=out)
    print('A command run inside it with nobby exec is not limited.', file=out)
    print(file=out)
    print(f'Add a host:                          sudo nobby network allow {agent} HOST...', file=out)
    print(f'See what it asks for, and refused:   nobby network show {agent}', file=out)
    print(f'Let all through for a day, to see:   sudo nobby network watch {agent}', file=out)
    return 0 if way and not failed and not stopped and not unsure else 1

def open_(agent, out):
    _agent(agent)
    had = [p for p in (dropin(agent), host_proxy.file_of(agent)) if os.path.lexists(p)]
    if not had: raise Refused(f'the agent "{agent}" is not limited')
    try: kind = (state(agent) or {}).get('kind')
    except config.ConfigError: kind = None                # a list that does not read is taken away as it is
    recipe = agents.recipe(kind) if kind in agents.names() else None
    if recipe is not None and hasattr(recipe, 'network'):
        if not _active(f'agent-{agent}.service'):
            raise Refused(f'{recipe.SUMMARY} holds settings of its own that name the egress proxy. They are taken back with its own commands while it runs. '
                          f'Start it, then open it: sudo systemctl start agent-{agent}.service')
        _own(agent, recipe, None)
    for p in had: os.unlink(p)
    try: os.rmdir(os.path.dirname(dropin(agent)))
    except OSError: pass                                  # other drop-ins are there
    _systemctl('daemon-reload')
    again = _again(agent)
    if not host_proxy.agents(): _systemctl('disable', '--now', UNIT)
    print(f'The agent "{agent}" is not limited any more: it reaches any host.', file=out)
    print('It was started again.' if again else 'It is not running: that holds from its next start.', file=out)
    return 0

def allow(agent, words, out):
    s = _limited(agent)
    new = [n for n in dict.fromkeys(_names(words)) if n not in s['names']]
    s['names'] = sorted(set(s['names']) | set(new)); save(agent, s)
    print(f'The agent "{agent}" may now reach: {", ".join(new)}' if new else f'Already on the list of the agent "{agent}".', file=out)
    print(f'  list      {_shown(s["names"])}', file=out)
    return 0

def deny(agent, words, out):
    s = _limited(agent)
    gone = list(dict.fromkeys(_names(words)))
    missing = [n for n in gone if n not in s['names']]
    if missing: raise Refused(f'not on the list of the agent "{agent}": {", ".join(missing)}. Its list: {_shown(s["names"])}')
    s['names'] = [n for n in s['names'] if n not in gone]; save(agent, s)
    print(f'Taken off the list of the agent "{agent}": {", ".join(gone)}', file=out)
    print(f'  list      {_shown(s["names"])}', file=out)
    if s['watch'] > _now(): print(f'  It is watched until {_until(s["watch"])}: until then every host is let through.', file=out)
    return 0

def watch(agent, hours, stop, out):
    s = _limited(agent)
    if stop:
        was = s['watch'] > _now(); s['watch'] = 0; save(agent, s)
        print(f'The agent "{agent}" is not watched{" any more" if was else ""}: it reaches the hosts on its list.', file=out)
        return 0
    s['watch'] = int(_now()) + hours * 3600; save(agent, s)
    print(f'The agent "{agent}" is watched for {hours} hour{"" if hours == 1 else "s"}, until {_until(s["watch"])}.', file=out)
    print('Until then every host is let through and written down. It is not limited to its list.', file=out)
    print(f'  what it asked for:   nobby network show {agent}', file=out)
    print(f'  end it now:          sudo nobby network watch {agent} --stop', file=out)
    return 0

LINE = re.compile(r'agent=(\S+) host=(\S+) (allowed|watched|refused=(\S+))')

def tally(text):
    """The egress proxy's lines -> {agent: {'allowed': {host: n}, 'watched': {host: n}, 'refused': {host: {why: n}}}}."""
    found = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if not m: continue
        agent, host, what, why = m.groups()
        row = found.setdefault(agent, {'allowed': {}, 'watched': {}, 'refused': {}})
        if why: by = row['refused'].setdefault(host, {}); by[why] = by.get(why, 0) + 1
        else: row[what][host] = row[what].get(host, 0) + 1
    return found

def _count(row, what): return sum(sum(n.values()) if isinstance(n, dict) else n for n in row[what].values())

def list_(agent, out):
    try: head = f'on port {host_proxy.settings()} at each agent\'s own address'
    except config.ConfigError as e: head = f'its settings do not read ({e})'
    today = tally(_journal())
    none = {'allowed': {}, 'watched': {}, 'refused': {}}
    if agent is None:
        print(f'The egress proxy is {"running" if _active(UNIT) else "not running"}: {head}', file=out)
        names = host_proxy.agents()
        if not names: print('No agent is limited.', file=out)
        for a in names:
            try: s = state(a)
            except config.ConfigError as e:
                print(f'  {a:<20} its list does not read, so it reaches no other machine: {e}', file=out); continue
            row = today.get(a, none)
            print(f'  {a:<20} {s["address"]:<12} {len(s["names"])} name{"" if len(s["names"]) == 1 else "s"}    today: {_count(row, "allowed")} allowed, {_count(row, "watched")} watched, {_count(row, "refused")} refused', file=out)
            if s['watch'] > _now(): print(f'  {"":<20} watched until {_until(s["watch"])}: every host is let through', file=out)
            if a == TELEMETRY: print(f'  {"":<20} the telemetry proxy, not an agent: the backend telemetry is sent on to (nobby telemetry export)', file=out)
            elif not os.path.exists(dropin(a)): print(f'  {"":<20} its unit has no limit: sudo nobby network limit {a}', file=out)
        return 0
    s, row = _limited(agent), today.get(agent, none)
    print(f'The agent "{agent}" reaches this machine and, through the egress proxy at {s["address"]}:', file=out)
    for n in s['names']: print(f'  {n}', file=out)
    if not s['names']: print('  no host: its list is empty', file=out)
    print(f'The name service is {"open" if s["resolver"] else "shut"} for it.', file=out)
    if s['watch'] > _now(): print(f'It is watched until {_until(s["watch"])}: every host is let through and written down.', file=out)
    if not os.path.exists(dropin(agent)): print(f'Its unit has no limit, so it reaches any host: sudo nobby network limit {agent}', file=out)
    print('Today:' if any(row.values()) else 'Today: it asked for no host.', file=out)
    for h, n in sorted(row['allowed'].items()): print(f'  allowed   {h:<44} {n}', file=out)
    rules = host_proxy.Rules(s['names'])
    for h, n in sorted(row['watched'].items()):
        host, _, port = h.rpartition(':')
        print(f'  watched   {h:<44} {n}{"" if rules.allows(host, int(port)) else "    not on its list"}', file=out)
    for h, by in sorted(row['refused'].items()):
        print(f'  refused   {h:<44} {sum(by.values())}    {", ".join(sorted(by))}', file=out)
    return 0

def main(argv, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    def usage(): print(USAGE, file=err); return 2
    if not argv: return usage()
    cmd, rest = argv[0], list(argv[1:])
    def flag(name):
        if name not in rest: return False
        rest.remove(name); return True
    try:
        resolver, stop, hours, kind = flag('--dns'), flag('--stop'), None, None
        if '--kind' in rest:
            i = rest.index('--kind'); kind = rest[i + 1]; del rest[i:i + 2]
        if '--hours' in rest:
            i = rest.index('--hours'); hours = rest[i + 1]; del rest[i:i + 2]
            if not hours.isdigit() or not 1 <= int(hours) <= MOST: return usage()
        if any(w.startswith('-') for w in rest): return usage()
        if ((resolver or kind) and cmd != 'limit') or ((stop or hours) and cmd != 'watch') or (stop and hours): return usage()
        if cmd == 'list' and len(rest) <= 1: return list_(rest[0] if rest else None, out)
        if cmd not in ('limit', 'open', 'allow', 'deny', 'watch') or not rest: return usage()
        if not _root():
            print('nobby network: run it as root', file=err); return 1
        if cmd == 'limit': return limit(rest[0], rest[1:], resolver, out, kind=kind)
        if cmd == 'open' and len(rest) == 1: return open_(rest[0], out)
        if cmd == 'allow' and len(rest) > 1: return allow(rest[0], rest[1:], out)
        if cmd == 'deny' and len(rest) > 1: return deny(rest[0], rest[1:], out)
        if cmd == 'watch' and len(rest) == 1: return watch(rest[0], int(hours or WATCH), stop, out)
    except IndexError: return usage()
    except (Refused, config.ConfigError) as e:
        print(f'nobby network: {e}', file=err); return 1
    return usage()
