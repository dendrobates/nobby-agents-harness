# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The command line of nobby-hosts: which hosts an agent may reach (nobby_harness/host_proxy.py).

    nobby-hosts limit AGENT [NAME...] [--resolver]    the agent reaches this machine and the hosts on its list
    nobby-hosts open AGENT                            take the limit away
    nobby-hosts allow AGENT NAME...                   add hosts to the agent's list
    nobby-hosts deny AGENT NAME...                    take hosts off the agent's list
    nobby-hosts watch AGENT [--hours N | --stop]      let every host through for a time, and write each down
    nobby-hosts list [AGENT]                          each limited agent; with AGENT, its list and its hosts today

limit gives the agent an address of this machine of its own (127.0.1.N), writes its list,
/etc/nobby-agents/hosts/AGENT.conf, and writes a drop-in of its unit. The unit then lets the
agent's processes reach 127.0.0.1 and the agent's own address and nothing else, and tells them of
the way out by the usual variables (HTTPS_PROXY and the rest). The way out,
nobby-host-proxy.service, lets a request through when the host is on the agent's list. limit
starts and enables the way out, and starts the agent again when it runs. The list is empty unless
names are given. Given again for an agent that is limited, it keeps the agent's address and list,
adds the names, and writes the drop-in again.

The name service is shut for a limited agent: the way out looks names up. --resolver opens it
(127.0.0.53 and 127.0.0.54), for an agent that looks a name up itself before it asks, as a
browser does. An agent whose name service is open can send a little out in the names it looks up.
limit without --resolver shuts it again.

A NAME is a host (api.example.com), or "*." and a name of two parts or more for every host
under it (*.example.com). No line lets every host through. A host is reached on ports 443 and
80; another port is written with it (example.com:8443). A numeric address is reached only when
it is written out. allow and deny change the list at once: nothing is started again.

watch lets every host through for a time and writes each one down, for the list to be made
from: 24 hours unless --hours says another number, 168 at most. It ends by itself. --stop ends
it now. While it watches, the agent is not limited to its list.

open takes the drop-in and the list away and starts the agent again when it runs: the agent
reaches any host, as before limit.

list reads the way out's own lines for today.

What the limit covers: the processes of the agent's unit. A command run inside the agent with
nobby-agent in is not one of them and is not limited. A program that does not go by the proxy
variables reaches no other machine at all.

Run them as root; list may be run by anyone who may read the journal. Exit status: 1 when
something could not be done, 2 when the command line is wrong.
"""
import os, re, subprocess, sys, time
from . import config, host_proxy, paths

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-host-proxy.service'
DROPINS = '/etc/systemd/system'        # where an agent's unit and its drop-ins are
DROPIN = '20-hosts.conf'
RESOLVER = ('127.0.0.53', '127.0.0.54')   # where systemd's name service listens
WATCH, MOST = 24, 168                  # hours a watch lasts unless told, and at most
FIRST, LAST = 2, 254                   # an agent's address is 127.0.1.N, N from FIRST to LAST

class Refused(Exception): pass

def _root(): return os.geteuid() == 0
def _systemctl(*argv): return subprocess.run(['systemctl', *argv], capture_output=True, text=True)
def _journal():
    """The way out's own lines since the day began."""
    return subprocess.run(['journalctl', '-u', UNIT, '-o', 'cat', '--no-pager', '--since', 'today'], capture_output=True, text=True).stdout
_now = time.time

def unit(agent): return os.path.join(DROPINS, f'agent-{agent}.service')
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
    return {'address': got['address'], 'names': [_line(*l) for l in got['rules'].lines], 'watch': got['watch'], 'resolver': got['resolver']}

def _limited(agent):
    _agent(agent)
    s = state(agent)
    if s is None: raise Refused(f'the agent "{agent}" is not limited. To limit it: sudo nobby-hosts limit {agent}')
    return s

def save(agent, s):
    lines = ['# Written by nobby-hosts. The hosts this agent may reach through the way out.', '[hosts]', f'address = {s["address"]}',
             f'names = {" ".join(s["names"])}'] + (['resolver = open'] if s['resolver'] else []) + ([f'watch = {s["watch"]}'] if s['watch'] else [])
    _write(host_proxy.file_of(agent), '\n'.join(lines) + '\n')

def _free():
    """An address no agent has. Every file must read, so that no address is given twice."""
    taken = {host_proxy.read(a)['address'] for a in host_proxy.agents()}
    for n in range(FIRST, LAST + 1):
        if f'127.0.1.{n}' not in taken: return f'127.0.1.{n}'
    raise Refused('every address from 127.0.1.2 to 127.0.1.254 is an agent\'s already')

def dropin_text(address, port, resolver):
    way = f'http://{address}:{port}'
    return ('# Written by nobby-hosts limit. The agent\'s processes reach this machine at 127.0.0.1 and at the\n'
            '# agent\'s own address, where the way out listens for it, and no other address.\n'
            '[Service]\nIPAddressDeny=any\n'
            f'IPAddressAllow=127.0.0.1 {address}{"".join(" " + a for a in RESOLVER) if resolver else ""}\n'
            f'Environment=HTTPS_PROXY={way} HTTP_PROXY={way} https_proxy={way} http_proxy={way}\n'
            'Environment=NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost NODE_USE_ENV_PROXY=1\n')

def _active(name): return _systemctl('is-active', '--quiet', name).returncode == 0
def _again(agent):
    """Start the agent again when it runs -> whether it was."""
    if not _active(f'agent-{agent}.service'): return False
    _systemctl('restart', f'agent-{agent}.service'); return True

def _until(when): return time.strftime('%Y-%m-%d %H:%M', time.localtime(when))
def _shown(names): return ', '.join(names) if names else 'none: it reaches no other machine'

def limit(agent, words, resolver, out):
    _agent(agent)
    names, port = _names(words), host_proxy.settings()
    was = state(agent)
    s = was or {'address': _free(), 'names': [], 'watch': 0}
    s['names'] = sorted(set(s['names']) | set(names)); s['resolver'] = resolver
    save(agent, s)
    _write(dropin(agent), dropin_text(s['address'], port, resolver))
    _systemctl('daemon-reload')
    _systemctl('enable', '--now', UNIT)
    way, again = _active(UNIT), _again(agent)
    print(f'The agent "{agent}" is limited: it reaches this machine and the hosts on its list, and no other.', file=out)
    print(f'  way out   http://{s["address"]}:{port}    the agent\'s own address; its unit may reach no other agent\'s', file=out)
    print(f'  list      {host_proxy.file_of(agent)}    {_shown(s["names"])}', file=out)
    print(f'  unit      {dropin(agent)}', file=out)
    print(f'  The name service is {"open for it: it can send a little out in the names it looks up" if resolver else "shut for it: the way out looks names up"}.', file=out)
    print('It was started again, to be limited.' if again else 'It is not running: it is limited from its next start.', file=out)
    if not way: print(f'The way out did not start, so the agent reaches no other machine. See: systemctl status {UNIT}', file=out)
    print('A command run inside it with nobby-agent in is not limited.', file=out)
    print(file=out)
    print(f'Add a host:                          sudo nobby-hosts allow {agent} NAME...', file=out)
    print(f'See what it asks for, and refused:   nobby-hosts list {agent}', file=out)
    print(f'Let all through for a day, to see:   sudo nobby-hosts watch {agent}', file=out)
    return 0 if way else 1

def open_(agent, out):
    _agent(agent)
    had = [p for p in (dropin(agent), host_proxy.file_of(agent)) if os.path.lexists(p)]
    if not had: raise Refused(f'the agent "{agent}" is not limited')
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
    print(f'  what it asked for:   nobby-hosts list {agent}', file=out)
    print(f'  end it now:          sudo nobby-hosts watch {agent} --stop', file=out)
    return 0

LINE = re.compile(r'agent=(\S+) host=(\S+) (allowed|watched|refused=(\S+))')

def tally(text):
    """The way out's lines -> {agent: {'allowed': {host: n}, 'watched': {host: n}, 'refused': {host: {why: n}}}}."""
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
        print(f'The way out is {"running" if _active(UNIT) else "not running"}: {head}', file=out)
        names = host_proxy.agents()
        if not names: print('No agent is limited.', file=out)
        for a in names:
            try: s = state(a)
            except config.ConfigError as e:
                print(f'  {a:<20} its list does not read, so it reaches no other machine: {e}', file=out); continue
            row = today.get(a, none)
            print(f'  {a:<20} {s["address"]:<12} {len(s["names"])} name{"" if len(s["names"]) == 1 else "s"}    today: {_count(row, "allowed")} allowed, {_count(row, "watched")} watched, {_count(row, "refused")} refused', file=out)
            if s['watch'] > _now(): print(f'  {"":<20} watched until {_until(s["watch"])}: every host is let through', file=out)
            if not os.path.exists(dropin(a)): print(f'  {"":<20} its unit has no limit: sudo nobby-hosts limit {a}', file=out)
        return 0
    s, row = _limited(agent), today.get(agent, none)
    print(f'The agent "{agent}" reaches this machine and, through the way out at {s["address"]}:', file=out)
    for n in s['names']: print(f'  {n}', file=out)
    if not s['names']: print('  no host: its list is empty', file=out)
    print(f'The name service is {"open" if s["resolver"] else "shut"} for it.', file=out)
    if s['watch'] > _now(): print(f'It is watched until {_until(s["watch"])}: every host is let through and written down.', file=out)
    if not os.path.exists(dropin(agent)): print(f'Its unit has no limit, so it reaches any host: sudo nobby-hosts limit {agent}', file=out)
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
        resolver, stop, hours = flag('--resolver'), flag('--stop'), None
        if '--hours' in rest:
            i = rest.index('--hours'); hours = rest[i + 1]; del rest[i:i + 2]
            if not hours.isdigit() or not 1 <= int(hours) <= MOST: return usage()
        if any(w.startswith('-') for w in rest): return usage()
        if (resolver and cmd != 'limit') or ((stop or hours) and cmd != 'watch') or (stop and hours): return usage()
        if cmd == 'list' and len(rest) <= 1: return list_(rest[0] if rest else None, out)
        if cmd not in ('limit', 'open', 'allow', 'deny', 'watch') or not rest: return usage()
        if not _root():
            print('nobby-hosts: run it as root', file=err); return 1
        if cmd == 'limit': return limit(rest[0], rest[1:], resolver, out)
        if cmd == 'open' and len(rest) == 1: return open_(rest[0], out)
        if cmd == 'allow' and len(rest) > 1: return allow(rest[0], rest[1:], out)
        if cmd == 'deny' and len(rest) > 1: return deny(rest[0], rest[1:], out)
        if cmd == 'watch' and len(rest) == 1: return watch(rest[0], int(hours or WATCH), stop, out)
    except IndexError: return usage()
    except (Refused, config.ConfigError) as e:
        print(f'nobby-hosts: {e}', file=err); return 1
    return usage()
