# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby network: which hosts an agent may reach (nobby_harness/host_proxy.py).

    nobby network limit AGENT [HOST...] [--dns]              the agent reaches this machine and the hosts on its list
    nobby network open AGENT [--stopped]                     remove the limit
    nobby network allow AGENT HOST...                        add hosts to the agent's list
    nobby network deny AGENT HOST...                         remove hosts from the agent's list
    nobby network watch AGENT [--hours N | --stop]           allow every host for a time, and log each
    nobby network list                                       each limited agent
    nobby network show AGENT [--since WHEN] [--json]         one agent's list, and the hosts it reached since WHEN (today)

limit gives the agent a loopback address of its own (127.0.1.N), writes its list,
/etc/nobby-agents/hosts/AGENT.conf, and writes a drop-in for its unit. The drop-in sets
IPAddressDeny=any, allows 127.0.0.1, ::1 and the agent's own address, and sets the proxy
variables (HTTPS_PROXY and the rest) to the egress proxy. The egress proxy,
nobby-host-proxy.service, forwards a request when the host is on the agent's list. limit
starts and enables the egress proxy, and restarts the agent when it is running. The list is
empty unless names are given. Run again for an agent that is limited, it keeps the agent's
address and list, adds the names, and rewrites the drop-in.

limit reports an agent as limited only when systemd confirms it. Before it writes anything it
tests whether this machine enforces systemd IP address filtering, with a short transient unit
that has IPAddressDeny=any: where that unit reaches an address, no agent is limited here and
nothing is written. After it writes, it queries systemd: whether daemon-reload succeeded,
whether the limit is loaded for the agent's unit, whether the unit's IPAddressAllow= holds no
more addresses than the limit sets, and whether a running agent was restarted. Only an answer
systemd gave counts: a missing answer is not treated as "not running". Where one of them does
not hold it says "is not limited yet" and why, and exits with status 1. A run of an agent that
is in progress is not ended: limit says that run is not limited.

DNS is blocked for a limited agent: the egress proxy resolves names. --dns allows it
(127.0.0.53 and 127.0.0.54, the stub listeners of systemd-resolved), for an agent that resolves
a name itself before it connects, as a browser does. An agent with DNS allowed can exfiltrate
data in DNS queries. limit without --dns blocks it again.

An agent of a kind the harness knows (nobby_harness/agents: openclaw, hermes) has its kind in
its unit, where nobby adopt --kind wrote it; for one adopted before the kind was stored there,
--kind KIND gives it once and it is written into the unit. A component of such an agent that
ignores the proxy variables, such as OpenClaw's browser, is configured for the egress proxy
with the agent's own commands, run inside it while it runs, and the agent is restarted. The
kind is stored with the list. open reverts those settings the same way, so an agent of such a
kind has to be running to be opened.

A NAME is a host (api.example.com), or "*." and a name of two labels or more for every host
under it (*.example.com). No entry allows every host. A host is reached on ports 443 and
80; another port is written with it (example.com:8443). A numeric address is reached only when
it is listed literally. allow and deny change the list at once: nothing is restarted. An
open connection to a host removed from the list is closed within a few seconds.

watch allows every host for a time and logs each one, for the list to be built from: 24 hours
unless --hours gives another number, 168 at most. It ends by itself. --stop ends it now. While
it watches, the agent is not limited to its list. When the watch ends, by itself or with
--stop, the connections made under it to hosts that are not on the list are closed.

open removes the drop-in and the list and restarts the agent when it is running: the agent
reaches any host, as before limit.

list and show read the egress proxy's journal lines for today; show --since WHEN reads them from
WHEN, which is what journalctl --since takes. The journal of the system is read by root and by
members of the groups adm and systemd-journal. Anyone else is told that the counts are not
known: a journal that was not read is never printed as "it requested no host". show --json
prints one JSON document (docs/design/desktop.md).

A line the egress proxy writes with host=- is a connection it refused before a request was
read. Its agent is the one whose address the connection arrived at. With refused=unidentified
the unit of the peer was not determined, so the line is no record of that agent's own process.

What the limit covers: the processes of the agent's unit. A command of sudo nobby exec is one
of them and is limited. A command run inside the agent with nobby exec by the agent's own
user, without root, is not one of them and is not limited. A program that ignores the proxy
variables reaches no other machine at all.

Run them as root; list may be run by anyone who may read the journal. Exit status: 1 when
something could not be done, 2 when the command line is wrong.
"""
import ipaddress, os, re, shlex, socket, subprocess, sys, time, errno
from . import agents, config, host_proxy, journal, paths, unit_file

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-host-proxy.service'
DROPINS = None                         # where an agent's unit and its drop-ins are: nobby's own directory unless set
DROPIN = '20-hosts.conf'
TELEMETRY = 'nobby-telemetry'            # the telemetry proxy's own list, written by nobby telemetry export
RESOLVER = ('127.0.0.53', '127.0.0.54')   # the stub listeners of systemd-resolved
WATCH, MOST = 24, 168                  # hours a watch lasts unless told, and at most
FIRST, LAST = 2, 254                   # an agent's address is 127.0.1.N, N from FIRST to LAST
RETRY = (6, 5)                         # an agent's own command: how often it is tried, and the seconds between.
                                       # The agent may have been restarted a moment ago, and not be up yet.

class Refused(Exception): pass
class NotUp(Refused):
    """The agent's own components were configured for the egress proxy, and the agent did not start after the restart."""

def _root(): return os.geteuid() == 0
def _systemctl(*argv): return subprocess.run(['systemctl', *argv], capture_output=True, text=True)
def _journal(since='today'):
    """The egress proxy's journal lines since then; by default since the start of today."""
    return subprocess.run(['journalctl', '-u', UNIT, '-o', 'cat', '--no-pager', '--since', since], capture_output=True, text=True).stdout
def _readable(): return journal.readable()
UNREAD = ('this user cannot read the journal of the system, where the egress proxy logs each connection. Run it with sudo, '
          'or as a member of the group adm or systemd-journal.')
_now = time.time

def _units():
    if DROPINS: return DROPINS
    from . import agent_cli
    return agent_cli._dirs()
def unit(agent):
    """The unit file of an agent that systemd uses, read and never written here."""
    return unit_file.source(agent, _units())
def dropin(agent):
    """The drop-in this module writes: in the first directory, whichever directory has the unit file."""
    return os.path.join(unit_file.path(agent, _units()) + '.d', DROPIN)

def _write(path, text):
    os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    with os.fdopen(fd, 'w') as f: f.write(text)
    os.chmod(path + '.new', 0o644); os.replace(path + '.new', path)

def _agent(agent):
    if not host_proxy.AGENT.match(agent) or not os.path.exists(unit(agent)): raise Refused(f'there is no agent "{agent}": {unit_file.absent(agent, _units())}')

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
    """An address no agent has. Every file must parse, so that no address is assigned twice."""
    taken = {host_proxy.read(a)['address'] for a in host_proxy.agents()}
    for n in range(FIRST, LAST + 1):
        if f'127.0.1.{n}' not in taken: return f'127.0.1.{n}'
    raise Refused('every address from 127.0.1.2 to 127.0.1.254 is already assigned to an agent')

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
    """Restart the agent when it is running -> whether it was restarted."""
    if not _active(f'agent-{agent}.service'): return False
    _systemctl('restart', f'agent-{agent}.service'); return True

def _property(name, which):
    """One property of a unit as systemd reports it now. None when systemd did not respond: a
    missing answer is never treated as an answer, such as "not running"."""
    r = _systemctl('show', name, '-p', which, '--value')
    return (r.stdout or '').strip() if r.returncode == 0 else None
DOWN = ('inactive', 'failed')          # the states in which no process of a unit runs
def _loaded(agent):
    """Whether systemd has loaded the limit for the agent's unit. systemd is queried: the written
    drop-in shows only what systemd will load after daemon-reload."""
    deny = (_property(f'agent-{agent}.service', 'IPAddressDeny') or '').split()
    return '0.0.0.0/0' in deny and '::/0' in deny
def _beyond(agent, address, resolver):
    """The addresses in the unit's IPAddressAllow= beyond those the limit sets -> a
    list, empty when there are none; None when systemd did not respond. Another drop-in of the unit
    can add to them, and the unit then reaches more than "this machine and its list"."""
    given = {ipaddress.ip_network(a) for a in ('127.0.0.1', '::1', address) + (RESOLVER if resolver else ())}
    held = _property(f'agent-{agent}.service', 'IPAddressAllow')
    if held is None: return None
    try: return sorted(str(n) for n in {ipaddress.ip_network(a, strict=False) for a in held.split()} - given)
    except ValueError: return None

# One connection attempt for each address given as ADDRESS PORT, all at once, one line each in the order given:
# reached; no-answer or not-permitted, which are the results of IPAddressDeny= (the kernel drops
# the unit's packets, or returns EPERM); or failed with the errno name.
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
    """Whether this machine enforces systemd IP address filtering -> True or False; None when it could
    not be tested. systemd accepts IPAddressDeny= on a machine whose kernel or cgroup setup cannot
    enforce it, and runs the unit without it. So it is tested: a short transient unit with
    IPAddressDeny=any connects to listeners on this machine, at 127.0.0.1 and, where the machine has it,
    at ::1, and is blocked from each where the filter is enforced. Blocked means it got no answer, or
    the kernel returned EPERM; an attempt that fails in any other way proves nothing. The
    same unit without the setting has to reach each listener a moment before, or nothing was tested."""
    def tried(*rules):
        argv = ['systemd-run', '--quiet', '--wait', '--pipe', '--collect']
        for r in rules: argv += ['-p', r]
        try: r = subprocess.run(argv + ['/usr/bin/python3', '-I', '-c', TRY] + asked, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError): return None
        return r.stdout.split('\n')[:-1] if r.returncode == 0 else None
    listeners, asked = [], []
    try:
        for family, address in ((socket.AF_INET, '127.0.0.1'), (socket.AF_INET6, '::1')):
            # A kernel without IPv6 refuses the socket itself (EAFNOSUPPORT): there is no ::1 to test.
            # Any other failure to create a socket leaves the result unknown.
            try: s = socket.socket(family)
            except OSError as e:
                if family == socket.AF_INET6 and e.errno == errno.EAFNOSUPPORT: continue
                return None
            try: s.bind((address, 0)); s.listen(8)
            except OSError:
                s.close()
                if family == socket.AF_INET: return None
                continue                                  # a machine without ::1: there is nothing to test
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
    except KeyError: raise Refused(f'the harness does not support the agent kind "{kind}". It supports: {", ".join(agents.names())}') from None

def _command(agent):
    """The command that starts an agent, from its unit: what follows " -- " in its ExecStart."""
    with open(unit(agent)) as f: found = [l.strip()[3:] for l in f.read().splitlines() if l.strip().startswith('-- ')]
    if not found: raise Refused(f'the unit of the agent "{agent}" does not start it through the sandbox')
    return shlex.split(found[-1])

def _own(agent, recipe, way, command=None):
    """Run the agent's own commands that configure its own components for the egress proxy (way None: that revert
    that), inside the agent while it runs -> how many there were."""
    from . import keys_cli
    steps = recipe.network(way) if hasattr(recipe, 'network') else []
    if not steps: return 0
    try:
        cli = recipe.cli(command or _command(agent))
        if not cli: raise Refused(f'{recipe.SUMMARY}\'s own program cannot be determined from the command that starts it')
        for words, text, may_fail in steps:
            for attempt in range(RETRY[0]):
                try: status, said = keys_cli._inside(agent, cli + words, text)
                except keys_cli.Refused as e: status, said = -1, str(e)       # it is not up: it has no sandbox to run a command in yet
                if not status or (may_fail and status > 0): break
                if attempt + 1 < RETRY[0]: keys_cli._sleep(RETRY[1])
            if status < 0: raise Refused(said)
            if status and not may_fail:
                last = (said.strip().splitlines() or ['no output'])[-1][:200]
                raise Refused(f'{recipe.SUMMARY}\'s own command failed with status {status}: {" ".join(words)}. Its output: {last}')
    except keys_cli.Refused as e: raise Refused(str(e)) from None
    return len(steps)

def settle(agent, kind, out, command=None):
    """Configure the own components of a limited, running agent of that kind for the egress proxy, and restart it."""
    s, recipe = _limited(agent), _recipe(kind)
    n = _own(agent, recipe, f'http://{s["address"]}:{host_proxy.settings()}', command)
    if n:
        service = f'agent-{agent}.service'
        up = _systemctl('restart', service).returncode == 0 and _property(service, 'ActiveState') == 'active'
        print(f'{recipe.SUMMARY}\'s own components were configured for the egress proxy, with {n} of its own settings' + (', and it was restarted.' if up else '.'), file=out)
        if not up: raise NotUp(f'It was restarted to load them, and is not active. See: systemctl status {service}')
    return n

def limit(agent, words, resolver, out, kind=None, own=True):
    """own False: the caller configures the agent's own components for the egress proxy itself, once the agent runs."""
    _agent(agent)
    names, port = _names(words), host_proxy.settings()
    enforced = _enforced()
    if enforced is False: raise Refused('this machine does not enforce systemd IP address filtering: a unit with IPAddressDeny=any reached an address. An agent cannot be limited here. Nothing was written')
    if enforced is None: raise Refused('whether this machine enforces systemd IP address filtering could not be tested (systemd-run), so an agent is not limited here. Nothing was written')
    was = state(agent)
    if kind:
        _recipe(kind)                                     # Refused for a kind the harness does not know, before anything is written
        agents.remember(agent, kind, _units())            # an agent adopted before its kind was stored in its unit
    kind = kind or (was or {}).get('kind') or agents.kind_of(agent, _units()) or None
    recipe = _recipe(kind) if kind else None
    resolver = resolver or bool(getattr(recipe, 'RESOLVER', False))
    s = was or {'address': _free(), 'names': [], 'watch': 0}
    s['kind'] = kind
    s['names'] = sorted(set(s['names']) | set(names)); s['resolver'] = resolver
    save(agent, s)
    _write(dropin(agent), dropin_text(s['address'], port, resolver))
    # What was written is not yet in force. systemd is queried: that daemon-reload succeeded, that
    # the limit is loaded for this unit, and, for a running agent, that it was restarted.
    service = f'agent-{agent}.service'
    reloaded = _systemctl('daemon-reload').returncode == 0
    _systemctl('enable', '--now', UNIT)
    way, loaded = _active(UNIT), _loaded(agent)       # what systemd has loaded, whatever daemon-reload returned: enabling a unit reloads too
    beyond = _beyond(agent, s['address'], resolver) if loaded else []
    # Whether it is running, and which invocation this is: systemd gives every start its own invocation ID.
    # Only an answer systemd gave counts. A missing answer is not "not running".
    runs, start = _property(service, 'ActiveState'), _property(service, 'InvocationID')
    again = stopped = unsure = False
    if loaded and not beyond and beyond is not None and runs in ('active', 'reloading'):
        _systemctl('restart', service)                 # its exit status is not relied on: systemd is queried for the result
        runs, now = _property(service, 'ActiveState'), _property(service, 'InvocationID')
        fresh = bool(start) and bool(now) and now != start              # a new invocation: the previous one has ended
        again = fresh and runs == 'active'
        stopped = runs in DOWN                                          # down only when systemd gave a down state
        unsure = fresh and not again and not stopped                    # a new invocation, and systemd did not report it as active or down
    unlimited = not again and not stopped and not unsure and runs not in DOWN         # a process of it may still run without the limit
    if not loaded or beyond or beyond is None or unlimited:
        print(f'The agent "{agent}" is not limited yet.', file=out)
        if not loaded and not reloaded: print('  systemctl daemon-reload failed, so the limit written for its unit is not in force.', file=out)
        elif not loaded: print(f'  systemd has not loaded the limit for its unit. See: systemctl show {service} -p IPAddressDeny', file=out)
        elif beyond is None: print(f'  systemd did not report which addresses its unit may reach. See: systemctl show {service} -p IPAddressAllow', file=out)
        elif beyond: print(f'  Its unit may reach more than the limit allows: {", ".join(beyond)}. Another drop-in of its unit adds them. See: systemctl cat {service}', file=out)
        elif runs in ('activating', 'deactivating'): print(f'  A run of it is in progress, and that run is not limited. The limit applies from its next start. To end the run now: sudo systemctl stop {service}', file=out)
        elif runs is None or runs not in ('active', 'reloading'): print(f'  systemd did not report whether it is running, so it is not known whether the running processes are limited. See: systemctl status {service}', file=out)
        else: print(f'  It could not be restarted, and the running processes are not limited. See: systemctl status {service}', file=out)
        print(f'  Its list and the drop-in of its unit are written. Once that is fixed:  sudo nobby network limit {agent}', file=out)
        return 1
    print(f'The agent "{agent}" is limited: it reaches this machine and the hosts on its list, and no other.', file=out)
    print(f'  proxy     http://{s["address"]}:{port}    the agent\'s own address; its unit may reach no other agent\'s', file=out)
    print(f'  list      {host_proxy.file_of(agent)}    {_shown(s["names"])}', file=out)
    print(f'  unit      {dropin(agent)}', file=out)
    print(f'  DNS is {"allowed for it: it can exfiltrate data in DNS queries" if resolver else "blocked for it: the egress proxy resolves names"}.', file=out)
    print('It was restarted, to be limited.' if again else f'It was stopped to be limited and did not restart. See: systemctl status {service}' if stopped
          else f'It was restarted, to be limited. systemd did not report it as active ({"state: " + runs if runs else "systemd did not respond"}). See: systemctl status {service}' if unsure
          else 'It is not running: it is limited from its next start.', file=out)
    if not way: print(f'The egress proxy did not start, so the agent reaches no other machine. See: systemctl status {UNIT}', file=out)
    failed = False
    if own and recipe is not None and hasattr(recipe, 'network'):
        if again:
            try: settle(agent, kind, out)
            except NotUp as e: failed = True; print(e, file=out)
            except Refused as e:
                failed = True
                print(f'{recipe.SUMMARY}\'s own components were not configured for the egress proxy, and reach no other machine: {e}', file=out)
                print(f'To try again:  sudo nobby network limit {agent}', file=out)
        else: print(f'{recipe.SUMMARY}\'s own components are configured for the egress proxy with its own commands while it runs. Once it runs:  sudo nobby network limit {agent}', file=out)
    print('A command of sudo nobby exec is limited too. One run with nobby exec by the agent\'s own user, without root, is not.', file=out)
    print(file=out)
    print(f'Add a host:                          sudo nobby network allow {agent} HOST...', file=out)
    print(f'See what it asks for, and refused:   nobby network show {agent}', file=out)
    print(f'Allow every host for a day, to see:  sudo nobby network watch {agent}', file=out)
    return 0 if way and not failed and not stopped and not unsure else 1

def open_(agent, out, stopped=False):
    """nobby network open AGENT [--stopped] -> 0, or 1 when systemd still has the limit loaded after the files are gone.
    stopped: for an agent of a kind with settings of its own (agents.*.network) that is not running, remove the
    limit and leave those settings, which its own commands revert only while it runs (docs/design/agent-removal.md,
    "nobby network open for an agent that is not running"). Whether it runs is the ActiveState systemd reports:
    no answer and a state other than active, inactive or failed are refused, never read as stopped."""
    _agent(agent)
    had = [p for p in (dropin(agent), host_proxy.file_of(agent)) if os.path.lexists(p)]
    if not had: raise Refused(f'the agent "{agent}" is not limited')
    try: kind = (state(agent) or {}).get('kind')
    except config.ConfigError: kind = None                # a list that cannot be parsed is removed as it is
    recipe = agents.recipe(kind) if kind in agents.names() else None
    name, left = f'agent-{agent}.service', []
    if recipe is not None and hasattr(recipe, 'network'):
        runs = _property(name, 'ActiveState')
        if runs == 'active': _own(agent, recipe, None)
        elif runs in ('inactive', 'failed'):
            if not stopped:
                raise Refused(f'{recipe.SUMMARY} has its own settings that name the egress proxy. They are reverted with its own commands while it runs. '
                              f'Start it, then open it: sudo systemctl start {name}    When it does not start with its limit: sudo nobby network open {agent} --stopped, '
                              'which removes the limit, leaves those settings and prints the commands that revert them')
            # The commands _own() would run inside the agent, for the owner to run once it is active.
            try: cli = recipe.cli(_command(agent))
            except (OSError, Refused): cli = None
            left = [' '.join((cli or [f'<the program of {recipe.SUMMARY}>']) + words) for words, _, _ in recipe.network(None)]
        else:
            raise Refused(f'systemd {"did not report whether " + name + " is running" if runs is None else "reports " + name + " as " + (runs or "in no state")}, and its own settings '
                          'that name the egress proxy are reverted while it runs, or left with --stopped when it is inactive or failed. Nothing was changed')
    for p in had: os.unlink(p)
    try: os.rmdir(os.path.dirname(dropin(agent)))
    except OSError: pass                                  # other drop-ins are there
    _systemctl('daemon-reload')
    # What systemd has for the unit now, and not whether daemon-reload exited with 0: the limit is IPAddressDeny=any,
    # which it reports as both address families. Until that is gone the agent is limited, whatever was deleted.
    deny = _property(name, 'IPAddressDeny')
    if deny is None or ('0.0.0.0/0' in deny.split() and '::/0' in deny.split()):
        print(f'The drop-in and the list of the agent "{agent}" are removed, and systemd still has the limit loaded for {name}: '
              + ('it did not report IPAddressDeny.' if deny is None else f'IPAddressDeny={deny}.'), file=out)
        print(f'daemon-reload did not take it away, or another file of the unit sets it. The agent is still limited. Run:  sudo systemctl daemon-reload    then:  systemctl show {name} -p IPAddressDeny', file=out)
        return 1
    again = _again(agent)
    if not host_proxy.agents(): _systemctl('disable', '--now', UNIT)
    print(f'The agent "{agent}" is not limited any more: it reaches any host.', file=out)
    print('It was restarted.' if again else 'It is not running: that applies from its next start.', file=out)
    if left:
        print(f'{recipe.SUMMARY}\'s own settings still name the egress proxy: the component they configure sends its requests to an address where {UNIT} refuses them.', file=out)
        print(f'Once {name} is active, revert each:', file=out)
        for line in left: print(f'  sudo nobby exec {agent} -- {line}', file=out)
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
    print(f'Removed from the list of the agent "{agent}": {", ".join(gone)}', file=out)
    print(f'  list      {_shown(s["names"])}', file=out)
    if s['watch'] > _now(): print(f'  It is watched until {_until(s["watch"])}: until then every host is allowed.', file=out)
    return 0

def watch(agent, hours, stop, out):
    s = _limited(agent)
    if stop:
        was = s['watch'] > _now(); s['watch'] = 0; save(agent, s)
        print(f'The agent "{agent}" is not watched{" any more" if was else ""}: it reaches the hosts on its list.', file=out)
        return 0
    s['watch'] = int(_now()) + hours * 3600; save(agent, s)
    print(f'The agent "{agent}" is watched for {hours} hour{"" if hours == 1 else "s"}, until {_until(s["watch"])}.', file=out)
    print('Until then every host is allowed and logged. It is not limited to its list.', file=out)
    print(f'  what it requested:   nobby network show {agent}', file=out)
    print(f'  end it now:          sudo nobby network watch {agent} --stop', file=out)
    return 0

LINE = re.compile(r'agent=(\S+) host=(\S+) (allowed|watched|refused=(\S+))')
COUNT = re.compile(r' n=(\d+)(?: |$)')

def tally(text):
    """The egress proxy's lines -> {agent: {'allowed': {host: n}, 'watched': {host: n}, 'refused': {host: {why: n}}}}."""
    found = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if not m: continue
        agent, host, what, why = m.groups()
        row = found.setdefault(agent, {'allowed': {}, 'watched': {}, 'refused': {}})
        many = COUNT.search(line)                           # a line for connections turned away before a request counts several
        if why: by = row['refused'].setdefault(host, {}); by[why] = by.get(why, 0) + (int(many.group(1)) if many else 1)
        else: row[what][host] = row[what].get(host, 0) + 1
    return found

def _count(row, what): return sum(sum(n.values()) if isinstance(n, dict) else n for n in row[what].values())

def show_json(agent, out, err, since=None):
    """nobby network show AGENT --json: sections policy and connections (docs/design/desktop.md)."""
    from . import json_document as jd
    if not host_proxy.AGENT.match(agent) or not os.path.exists(unit(agent)):
        return jd.write(out, jd.error('network show', 'agent_not_found', f'nobby network: there is no agent "{agent}": {unit_file.absent(agent, _units())}'), err)
    keys, file = ('policy', 'address', 'dns', 'watch_until', 'hosts'), host_proxy.file_of(agent)
    if not os.path.exists(file): policy = jd.ok(policy='open', address=None, dns=None, watch_until=None, hosts=[])
    elif not os.access(file, os.R_OK): policy = jd.unavailable('permission_denied', *keys)
    else:
        try:
            s = state(agent)
            loaded = _property(f'agent-{agent}.service', 'IPAddressDeny')
            policy = jd.ok(policy='unknown' if loaded is None else 'limited' if loaded else 'limited_not_loaded', address=s['address'], dns=bool(s['resolver']),
                           watch_until=jd.when(s['watch']) if s['watch'] > _now() else None, hosts=list(s['names']))
        except config.ConfigError: policy = jd.unavailable('parse_error', *keys)
    if not _readable(): reached = jd.unavailable('permission_denied', 'since', 'hosts')
    else:
        row = tally(_journal(since) if since else _journal()).get(agent, {'allowed': {}, 'watched': {}, 'refused': {}})
        hosts = sorted(set(row['allowed']) | set(row['watched']) | set(row['refused']))
        reached = jd.ok(since=since or 'today', hosts=[{'host': jd.plain(h), 'allowed': row['allowed'].get(h, 0), 'watched': row['watched'].get(h, 0),
                                             'refused': sum(row['refused'].get(h, {}).values()), 'reasons': sorted(row['refused'].get(h, {}))} for h in hosts])
    return jd.write(out, jd.document('network show', {'policy': policy, 'connections': reached}))

def list_(agent, out, since=None):
    try: head = f'on port {host_proxy.settings()} at each agent\'s own address'
    except config.ConfigError as e: head = f'its settings cannot be parsed ({e})'
    read = _readable()
    today = tally(_journal(since) if since else _journal()) if read else {}
    when = f'Since {since}' if since else 'Today'
    none = {'allowed': {}, 'watched': {}, 'refused': {}}
    if agent is None:
        print(f'The egress proxy is {"running" if _active(UNIT) else "not running"}: {head}', file=out)
        names = host_proxy.agents()
        if not names: print('No agent is limited.', file=out)
        for a in names:
            try: s = state(a)
            except config.ConfigError as e:
                print(f'  {a:<20} its list cannot be parsed, so it reaches no other machine: {e}', file=out); continue
            row = today.get(a, none)
            counts = f'today: {_count(row, "allowed")} allowed, {_count(row, "watched")} watched, {_count(row, "refused")} refused' if read else 'today: not known'
            print(f'  {a:<20} {s["address"]:<12} {len(s["names"])} name{"" if len(s["names"]) == 1 else "s"}    {counts}', file=out)
            if s['watch'] > _now(): print(f'  {"":<20} watched until {_until(s["watch"])}: every host is allowed', file=out)
            if a == TELEMETRY: print(f'  {"":<20} the telemetry proxy, not an agent: the backend telemetry is exported to (nobby telemetry export)', file=out)
            elif not os.path.exists(dropin(a)): print(f'  {"":<20} its unit has no limit: sudo nobby network limit {a}', file=out)
        if names and not read: print(f'The counts are not known: {UNREAD}', file=out)
        return 0
    s, row = _limited(agent), today.get(agent, none)
    print(f'The agent "{agent}" reaches this machine and, through the egress proxy at {s["address"]}:', file=out)
    for n in s['names']: print(f'  {n}', file=out)
    if not s['names']: print('  no host: its list is empty', file=out)
    print(f'DNS is {"allowed" if s["resolver"] else "blocked"} for it.', file=out)
    if s['watch'] > _now(): print(f'It is watched until {_until(s["watch"])}: every host is allowed and logged.', file=out)
    if not os.path.exists(dropin(agent)): print(f'Its unit has no limit, so it reaches any host: sudo nobby network limit {agent}', file=out)
    if not read:
        print(f'{when}: not known. {UNREAD[0].upper()}{UNREAD[1:]}', file=out); return 0
    print(f'{when}:' if any(row.values()) else f'{when}: it requested no host.', file=out)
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
        stopped = cmd == 'open' and flag('--stopped')
        if '--kind' in rest:
            i = rest.index('--kind'); kind = rest[i + 1]; del rest[i:i + 2]
        if '--hours' in rest:
            i = rest.index('--hours'); hours = rest[i + 1]; del rest[i:i + 2]
            if not hours.isdigit() or not 1 <= int(hours) <= MOST: return usage()
        if cmd != 'list' and any(w.startswith('-') for w in rest): return usage()
        if ((resolver or kind) and cmd != 'limit') or ((stop or hours) and cmd != 'watch') or (stop and hours): return usage()
        if cmd == 'list':
            # With an agent it is nobby network show AGENT, which also takes --json and --since WHEN; without one, nobby network list.
            as_json, since = flag('--json'), None
            if '--since' in rest:
                i = rest.index('--since'); since = rest[i + 1]; del rest[i:i + 2]
                if not since.strip() or since.startswith('-'): return usage()
            if any(w.startswith('-') for w in rest) or len(rest) > 1 or ((as_json or since) and not rest): return usage()
            if as_json: return show_json(rest[0], out, err, since)
            return list_(rest[0] if rest else None, out, since)
        if cmd not in ('limit', 'open', 'allow', 'deny', 'watch') or not rest: return usage()
        if not _root():
            print('nobby network: run it as root', file=err); return 1
        if cmd == 'limit': return limit(rest[0], rest[1:], resolver, out, kind=kind)
        if cmd == 'open' and len(rest) == 1: return open_(rest[0], out, stopped)
        if cmd == 'allow' and len(rest) > 1: return allow(rest[0], rest[1:], out)
        if cmd == 'deny' and len(rest) > 1: return deny(rest[0], rest[1:], out)
        if cmd == 'watch' and len(rest) == 1: return watch(rest[0], int(hours or WATCH), stop, out)
    except IndexError: return usage()
    except (Refused, config.ConfigError) as e:
        print(f'nobby network: {e}', file=err); return 1
    return usage()
