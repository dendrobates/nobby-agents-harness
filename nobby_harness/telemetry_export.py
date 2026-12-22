# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby telemetry export: where the telemetry proxy exports the telemetry agents send it
(docs/design/telemetry-delivery.md). telemetry_cli.py dispatches the subcommand here.

    nobby telemetry export                    where telemetry is exported, and the available backends
    nobby telemetry export BACKEND [--no-host-name]
                                              export it to that backend; asks for its key (root)
    nobby telemetry export BACKEND --address URL [--header HEADER] [--no-host-name]
                                              define a backend of your own, and export to it (root)
    nobby telemetry export off                stop the export (root)

With nothing set, the telemetry proxy stores each span in the journal and exports nothing.
With a backend set, the telemetry proxy adds host.name, this machine's host name, to each
resource of an exported request that states none; --no-host-name sets it not to
(docs/design/span-context.md). Setting a backend again without the option sets it to add it.
A backend is a name: one small file, [backend] with `address` and, when it takes a key,
`header`. The package ships a file for each backend the harness has been run against. The
owner's own are in /etc/nobby-agents/telemetry-backends and take precedence.

What setting a backend writes, and `off` removes:

  settings  /etc/nobby-agents/telemetry.conf                 [export]: the backend, the egress proxy address,
                                                             and `host_name = no` when host.name is not added
  key       /etc/nobby-agents/private/telemetry-key          asked for, never shown, readable by root
  unit      a drop-in of nobby-telemetry-proxy.service       loads the key into the unit as a systemd credential
  egress    /etc/nobby-agents/hosts/nobby-telemetry.conf     the egress proxy lets the telemetry proxy
                                                             reach the backend's host and no other

A backend on this machine, such as the owner's collector, needs no entry at the egress proxy and often no key.
The telemetry proxy's unit reaches only loopback addresses, whatever is set here.

The command restarts the telemetry proxy. When the telemetry proxy starts with a backend set, it
sends the backend one test request, with the key: at the path the backend's file names as `check`,
when it names one, and otherwise an OTLP request with no span. It writes the result to the journal
(NOBBY_TELEMETRY=export-check), and the command waits for that entry and prints it. So a key the
backend rejects, or a backend that cannot be reached, is reported immediately, and the request is sent
from the unit that exports, through the egress proxy when the backend is on another machine. The
command does not send the request itself: the egress proxy serves the telemetry proxy's address to
nobby-telemetry-proxy.service only. A backend with no `check` may reject a request with no span
though it accepts the key; that is reported as such. The settings are written regardless.

Spans are stored in the journal whatever is set. A backend's own file is not removed by
`off`: only the export to it stops.

Exit status: 0 done, 1 not done or the backend did not accept the request, 2 the command line is wrong.
"""
import getpass, ipaddress, json, os, subprocess, sys, time
from . import config, host_proxy, hosts_cli, paths, telemetry_proxy as tp

USAGE = __doc__.split('\n\n')[1]
UNIT = 'nobby-telemetry-proxy.service'
NAME = 'nobby-telemetry'               # the telemetry proxy's name at the egress proxy; no agent can have it
DROPIN = '20-export.conf'
EMPTY = tp.EMPTY
REPORT = 75                          # seconds the command waits for the telemetry proxy's entry about its test request

class Refused(Exception): pass

def settings(): return paths.etc(tp.SETTINGS + '.conf')
def key_file(): return paths.etc('private', tp.CREDENTIAL)
def dropin(): return os.path.join(hosts_cli._units(), UNIT + '.d', DROPIN)
def own_file(name): return tp.backend_files(name)[0]

def _write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
    fd = os.open(path + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as f: f.write(text)
    os.chmod(path + '.new', mode); os.replace(path + '.new', path)

def _remove(path):
    try: os.unlink(path); return True
    except FileNotFoundError: return False

def _here(host):
    """Whether a backend's host is this machine: it then needs no entry at the egress proxy."""
    if host == 'localhost': return True
    try: return ipaddress.ip_address(host).is_loopback
    except ValueError: return False

def named():
    """The backend [export] names -> (name, through); (None, None) when none is set."""
    try:
        with open(settings()) as f: got = config.parse(f.read(), settings()).get('export', {})
    except FileNotFoundError: return None, None
    return got.get('backend') or None, got.get('through') or None

def host_named():
    """Whether host.name is added to what is exported: [export] has no `host_name = no`."""
    try:
        with open(settings()) as f: got = config.parse(f.read(), settings()).get('export', {})
    except FileNotFoundError: return True
    return (got.get('host_name') or 'yes') != 'no'

def known():
    """Every backend that has a file -> {name: backend, or the ConfigError its file gives}."""
    names = set()
    for folder in (os.path.dirname(own_file('x')), tp.shipped()):
        try: names |= {n[:-5] for n in os.listdir(folder) if n.endswith('.conf') and tp.BACKEND.match(n[:-5])}
        except OSError: pass
    out = {}
    for n in sorted(names):
        try: out[n] = tp.backend(n)
        except config.ConfigError as e: out[n] = e
    return out

def show(out):
    try: name, through = named()
    except (config.ConfigError, OSError) as e:
        print(f'The settings cannot be parsed, so nothing is exported: {e}', file=out); return 1
    runs = hosts_cli._active(UNIT)
    print(f'The telemetry proxy is {"running" if runs else "not running"}: it stores each span agents send in the journal.', file=out)
    if name:
        try: to = tp.backend(name); where = f'at {to["host"]}'
        except config.ConfigError as e: where = f'whose file cannot be parsed ({e})'
        print(f'Telemetry is exported to "{name}", {where}' + (f', through the egress proxy at {through}' if through else '') + '.', file=out)
        print('  host.name, this machine\'s host name, is added to each exported request that states none.  Not to:  sudo nobby telemetry export ' + name + ' --no-host-name'
              if host_named() else '  host.name is not added to what is exported.  To add it:  sudo nobby telemetry export ' + name, file=out)
        print('  Stop the export:  sudo nobby telemetry export off', file=out)
    else: print('Nothing is exported.', file=out)
    print('Backends:', file=out)
    for n, b in known().items():
        if isinstance(b, Exception): print(f'  {n:<20} its file cannot be parsed: {b}', file=out)
        else: print(f'  {n:<20} {b["address"]:<34} {"key in " + b["header"] if b["header"] else "no key"}    {b["source"]}', file=out)
    print('  Export to one:       sudo nobby telemetry export BACKEND', file=out)
    print('  Define your own:     sudo nobby telemetry export BACKEND --address URL [--header HEADER]', file=out)
    return 0

def _ask(name, out, stdin):
    text = f'The key for "{name}" (it is not shown): '
    if stdin is sys.stdin and stdin.isatty(): key = getpass.getpass(text, stream=out)
    else: print(text, end='', file=out, flush=True); key = stdin.readline(); print(file=out)
    key = key.strip()
    if not key: raise Refused('no key was given. Nothing was changed')
    if not key.isascii() or not key.isprintable(): raise Refused('a key is one line of printable ASCII characters. Nothing was changed')
    return key

def _journalctl(invocation):
    return subprocess.run(['journalctl', '--no-pager', '-o', 'json', '--output-fields=MESSAGE,NOBBY_TELEMETRY,NOBBY_EXPORT_CHECK,NOBBY_EXPORT_STATUS',
                           f'_SYSTEMD_INVOCATION_ID={invocation}', 'NOBBY_TELEMETRY=export-check', 'NOBBY_TELEMETRY=settings'], capture_output=True, text=True).stdout

def _checked(wait=REPORT, gap=0.5):
    """The result of the test request the telemetry proxy sent when it was started just now, read from its
    journal entry -> ('sent' | 'refused' | 'later', status), ('settings', the reason it exports nothing),
    or ('unreported', None) when it wrote no such entry within `wait` seconds."""
    invocation = hosts_cli._property(UNIT, 'InvocationID')
    end = time.monotonic() + wait
    while invocation:
        try: lines = _journalctl(invocation).splitlines()
        except OSError: break
        for line in lines:
            try: e = json.loads(line)
            except ValueError: continue
            if e.get('NOBBY_TELEMETRY') == 'settings': return 'settings', str(e.get('MESSAGE') or '')
            if e.get('NOBBY_EXPORT_CHECK') in ('sent', 'refused', 'later'):
                status = str(e.get('NOBBY_EXPORT_STATUS') or '')
                return e['NOBBY_EXPORT_CHECK'], int(status) if status.isdigit() else None
        if time.monotonic() >= end: break
        time.sleep(gap)
    return 'unreported', None

def set_(name, address, header, out, stdin, host_name=True):
    if not hosts_cli._root(): raise Refused('setting a backend writes the telemetry proxy\'s settings, its key and its unit: run it with sudo')
    if not tp.BACKEND.match(name) or name == 'off': raise Refused(f'"{name}" is not a backend\'s name: lower-case letters, digits and "-"')
    if address:
        had = None
        try:
            with open(own_file(name)) as f: had = f.read()
        except FileNotFoundError: pass
        _write(own_file(name), '# Written by nobby telemetry export. A backend of the owner\'s own.\n[backend]\n' + f'address = {address}\n' + (f'header = {header}\n' if header else ''))
        try: to = tp.backend(name)
        except config.ConfigError as e:
            if had is None: _remove(own_file(name))
            else: _write(own_file(name), had)
            raise Refused(f'{e}. Nothing was changed')
    else:
        try: to = tp.backend(name)
        except config.ConfigError as e:
            names = ', '.join(n for n, b in known().items() if not isinstance(b, Exception)) or 'none'
            raise Refused(f'{e}. Available backends: {names}. Define one:  sudo nobby telemetry export {name} --address URL [--header HEADER]')
    key = _ask(name, out, stdin) if to['header'] else None
    if key: _write(key_file(), key + '\n', 0o600)
    else: _remove(key_file())
    through = None
    if _here(to['host']): _remove(host_proxy.file_of(NAME))
    else:
        s = hosts_cli.state(NAME) or {'address': hosts_cli._free(), 'watch': 0}
        s.update({'names': [hosts_cli._line(to['host'], None if to['port'] in host_proxy.PORTS else to['port'])], 'watch': 0, 'resolver': False, 'kind': None})
        hosts_cli.save(NAME, s)
        through = f'{s["address"]}:{host_proxy.settings()}'
        hosts_cli._systemctl('enable', '--now', hosts_cli.UNIT)
    _write(settings(), '# Written by nobby telemetry export. Where the telemetry proxy exports telemetry.\n[export]\n' + f'backend = {name}\n' + (f'through = {through}\n' if through else '') + ('' if host_name else 'host_name = no\n'))
    if key: _write(dropin(), '# Written by nobby telemetry export: the backend\'s key, as a secret of the unit.\n[Service]\n' + f'LoadCredential={tp.CREDENTIAL}:{key_file()}\n')
    else: _remove(dropin())
    way = through is None or hosts_cli._active(hosts_cli.UNIT)
    hosts_cli._systemctl('daemon-reload'); hosts_cli._systemctl('restart', UNIT)
    runs = hosts_cli._property(UNIT, 'ActiveState') == 'active'
    how, status = _checked() if way and runs else ('later', None)
    print(f'Telemetry is set to be exported to "{name}", at {to["host"]}.', file=out)
    print(f'  backend   {to["source"]}    {to["address"]}' + (f', its key in the header {to["header"]}' if to['header'] else ', no key'), file=out)
    if key: print(f'  key       {key_file()}    a secret of the telemetry proxy\'s unit', file=out)
    if through: print(f'  egress    {host_proxy.file_of(NAME)}    through the egress proxy at {through}, to {to["host"]} and no other host', file=out)
    print(f'  settings  {settings()}', file=out)
    print('  host.name this machine\'s host name is added to each exported request that states none' if host_name else '  host.name is not added to what is exported', file=out)
    ok = True
    if not way: ok = False; print(f'The egress proxy is not running, so nothing reaches the backend. See: systemctl status {hosts_cli.UNIT}', file=out)
    elif not runs: pass
    elif how == 'settings': ok = False; print(f'The telemetry proxy reports: {status}', file=out)
    elif how == 'unreported': ok = False; print(f'The telemetry proxy did not report the result of its test request within {REPORT} seconds. See: journalctl -u {UNIT} NOBBY_TELEMETRY=export-check', file=out)
    elif how == 'sent': print((f'The backend accepted the key (status {status}).' if key else f'The backend responded (status {status}).') if to['check'] else f'The backend accepted a request with no span (status {status}).', file=out)
    elif how == 'refused' and (to['check'] or status in (401, 403)):
        ok = False
        print(f'The backend refused the key, with status {status}.' if key else f'The backend refused, with status {status}.', file=out)
        print(f'  Set it again:  sudo nobby telemetry export {name}', file=out)
    elif how == 'refused': print(f'The backend responded to a request with no span with status {status}. It is reachable. Whether it accepts spans is known when an agent sends one:  journalctl -u {UNIT} NOBBY_TELEMETRY=not-exported', file=out)
    else: ok = False; print(f'The backend did not respond ({"status " + str(status) if status else "no response"}). Requests are queued, and are sent when it responds.', file=out)
    if not runs: ok = False; print(f'The telemetry proxy is not running, so nothing is stored or exported. See: systemctl status {UNIT}', file=out)
    print('Spans are still stored in the journal.  Stop the export:  sudo nobby telemetry export off', file=out)
    return 0 if ok else 1

def off(out):
    if not hosts_cli._root(): raise Refused('this changes the telemetry proxy\'s settings and its unit: run it with sudo')
    try: name, _ = named()
    except (config.ConfigError, OSError): name = None
    gone = [p for p in (settings(), key_file(), dropin(), host_proxy.file_of(NAME)) if _remove(p)]
    try: os.rmdir(os.path.dirname(dropin()))
    except OSError: pass                                     # other drop-ins are there, or none was
    hosts_cli._systemctl('daemon-reload'); hosts_cli._systemctl('restart', UNIT)
    runs = hosts_cli._property(UNIT, 'ActiveState') == 'active'
    print('Nothing is exported' + (f': the export to "{name}" is stopped.' if name else ', and nothing was.'), file=out)
    for p in gone: print(f'  removed   {p}', file=out)
    print('Spans are still stored in the journal.' if runs else f'The telemetry proxy is not running. See: systemctl status {UNIT}', file=out)
    return 0 if runs else 1

def main(argv, out=None, err=None, stdin=None):
    out, err, stdin = out or sys.stdout, err or sys.stderr, stdin or sys.stdin
    def usage(): print(USAGE, file=err); return 2
    rest, given = list(argv), {}
    for option in ('--address', '--header'):
        if option in rest:
            i = rest.index(option)
            if i + 1 >= len(rest) or rest[i + 1].startswith('-'): return usage()
            given[option] = rest[i + 1]; del rest[i:i + 2]
    unnamed = '--no-host-name' in rest
    if unnamed: rest.remove('--no-host-name')
    if len(rest) > 1 or any(w.startswith('-') for w in rest) or (given and not rest) or ('--header' in given and '--address' not in given): return usage()
    if unnamed and (not rest or rest[0] == 'off'): return usage()
    try:
        if not rest: return show(out)
        if rest[0] == 'off': return usage() if given else off(out)
        return set_(rest[0], given.get('--address'), given.get('--header'), out, stdin, not unnamed)
    except (Refused, hosts_cli.Refused) as e:
        print(f'nobby telemetry export: {e}', file=err); return 1
    except config.ConfigError as e:
        print(f'nobby telemetry export: {e}', file=err); return 1
