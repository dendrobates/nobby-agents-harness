# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The run span: one invoke_agent span for each run of an agent unit, sent by the harness and
not by the agent's process (docs/design/run-span.md). libexec/run-span runs this.

The package ships a drop-in for every unit named agent-*.service,
/usr/lib/systemd/system/agent-.service.d/10-nobby-run-span.conf:

    [Unit]
    OnSuccess=nobby-run-span-success@%n.service
    OnFailure=nobby-run-span-failure@%n.service

When the agent unit becomes inactive or failed, systemd starts one of the two template units.
Their ExecStart= is `/usr/libexec/nobby-agents-harness/run-span %i`. This process therefore runs
in a unit of the harness, with that unit's environment and sandboxing. No process is started
with the agent unit's Environment= or EnvironmentFile= (issue #47). There are two template
units because systemd sets the MONITOR_ variables only when one dependency type leads to the
triggered unit. `nobby run AGENT`, as root, runs the unit's ExecStart= command in a transient
unit and passes it the same two properties, with the agent's unit name (libexec/run-agent).

Inputs, and no others:

    argv[1]                                the agent's unit name, the template's %i
    $MONITOR_UNIT                          set by systemd: the unit that triggered this one, which is
                                           the agent's unit or the transient unit of `nobby run AGENT`
    $MONITOR_INVOCATION_ID                 set by systemd: that unit's invocation ID, the trace id
    $MONITOR_SERVICE_RESULT, $MONITOR_EXIT_CODE, $MONITOR_EXIT_STATUS   set by systemd
    /usr/bin/systemctl show                of the agent's unit: Environment=, for NOBBY_AGENT, NOBBY_OTEL
                                           and NOBBY_OTEL_SERVICE; of $MONITOR_UNIT: InvocationID and
                                           the ExecMain timestamps
    /usr/bin/journalctl                    PID 1's entries with INVOCATION_ID=$MONITOR_INVOCATION_ID,
                                           when $MONITOR_UNIT no longer holds that invocation

Nothing else is read from the process environment, and no command is run by name: both
programs are absolute paths. The Environment= property holds the unit's Environment= lines
only. The content of an EnvironmentFile= is not in it, so a file an agent can write sets
neither the span's name nor NOBBY_OTEL.

Output: one OTLP/JSON request with one span, `invoke_agent NAME`.

    traceId                 $MONITOR_INVOCATION_ID
    spanId                  its first 16 hex characters, so any process of the run can compute it
    start, end              ExecMainStartTimestampMonotonic and ExecMainExitTimestampMonotonic of
                            $MONITOR_UNIT, converted from CLOCK_MONOTONIC, when its InvocationID is
                            still $MONITOR_INVOCATION_ID. Otherwise (the unit has restarted, or was a
                            transient unit and is unloaded) the first and last __REALTIME_TIMESTAMP of
                            PID 1's journal entries for that invocation. Otherwise now.
    gen_ai.agent.name       NOBBY_AGENT from Environment=, or the unit name without `agent-` and `.service`
    status                  ERROR unless $MONITOR_SERVICE_RESULT is `success`
    error.type              $MONITOR_SERVICE_RESULT when it is not `success`: exit-code, signal, oom-kill, timeout, ...
    status message          $MONITOR_SERVICE_RESULT and the exit status or the signal name
    process.exit.code       $MONITOR_EXIT_STATUS when $MONITOR_EXIT_CODE is `exited`
    nobby.source            `harness`

Transport: HTTP/1.1 over the Unix domain socket telemetry_proxy.SOCKET, not TCP port 4318.
The telemetry proxy accepts only UID 0 there (SO_PEERCRED), writes NOBBY_SOURCE=harness to the
journal entry, and rejects nobby.source on the TCP port. When the socket does not exist
(ENOENT) or nothing listens on it (ECONNREFUSED), because nobby-telemetry-proxy.service is not
running or the owner runs a collector on the port, nothing is sent and nothing is logged.

A unit with Environment=NOBBY_OTEL=off gets no run span.

It always exits 0. connect(), send() and recv() share a timeout of SEND seconds, and each of
the two programs has the same timeout.
"""
import json, os, re, shlex, socket, subprocess, sys, time
from . import telemetry_proxy as tp

SYSTEMCTL, JOURNALCTL = '/usr/bin/systemctl', '/usr/bin/journalctl'
UNIT = re.compile(r'agent-([A-Za-z0-9][A-Za-z0-9_.@:-]{0,200})\.service\Z')
SERVICE = re.compile(r'[A-Za-z0-9_.@:\\-]{1,250}\.service\Z')     # any .service unit name: $MONITOR_UNIT
MONITOR = ('MONITOR_UNIT', 'MONITOR_INVOCATION_ID', 'MONITOR_SERVICE_RESULT', 'MONITOR_EXIT_CODE', 'MONITOR_EXIT_STATUS')
SETTINGS = ('NOBBY_AGENT', 'NOBBY_OTEL', 'NOBBY_OTEL_SERVICE')    # read from the unit's Environment= property, never from the process environment
SEND = 2                           # the socket timeout, and the timeout of each program, in seconds
TEXT = 200                         # the characters kept of a name or of a value systemd reports
STATUS_ERROR, KIND_INTERNAL = 2, 1

def _hex(value, length):
    value = (value or '').replace('-', '').lower()
    return value if len(value) == length and not value.strip('0123456789abcdef') and value.strip('0') else None

def _run(argv):
    """The standard output of a program given by absolute path, with an empty environment. '' on failure."""
    try: return subprocess.run(argv, capture_output=True, text=True, timeout=SEND, env={}).stdout or ''
    except (OSError, subprocess.SubprocessError): return ''

def _show(unit, *properties):
    """Properties of a unit from `systemctl show` -> {name: value}. {} on failure."""
    out = {}
    for line in _run([SYSTEMCTL, 'show', unit, *(a for p in properties for a in ('-p', p))]).splitlines():
        k, _, v = line.partition('=')
        if k in properties: out[k] = v
    return out

def settings(unit):
    """NOBBY_AGENT, NOBBY_OTEL and NOBBY_OTEL_SERVICE from the unit's Environment= property. The
    property is the unit's Environment= lines; an EnvironmentFile= is not part of it."""
    try: words = shlex.split(_show(unit, 'Environment').get('Environment', ''))
    except ValueError: return {}
    out = {}
    for w in words:
        k, eq, v = w.partition('=')
        if eq and k in SETTINGS: out[k] = v
    return out

def shown(unit, invocation):
    """The ExecMain timestamps of a unit, in microseconds of CLOCK_MONOTONIC, when the unit still
    holds this invocation ID. {} when it does not: it has restarted, or it is unloaded."""
    got = _show(unit, 'InvocationID', 'ExecMainStartTimestampMonotonic', 'ExecMainExitTimestampMonotonic', 'InactiveExitTimestampMonotonic')
    if _hex(got.get('InvocationID'), 32) != invocation: return {}
    return {k: int(v) for k, v in got.items() if k != 'InvocationID' and v.isdigit() and int(v)}

def logged(invocation):
    """(start, end) of an invocation in nanoseconds since the epoch, from the journal: the first and
    last __REALTIME_TIMESTAMP of PID 1's entries with INVOCATION_ID=invocation. None when there is none."""
    at = []
    for line in _run([JOURNALCTL, '--no-pager', '-o', 'json', '--output-fields=__REALTIME_TIMESTAMP', '_PID=1', f'INVOCATION_ID={invocation}']).splitlines():
        try: at.append(int(json.loads(line)['__REALTIME_TIMESTAMP']) * 1000)
        except (ValueError, KeyError, TypeError): continue
    return (min(at), max(at)) if at else None

def times(shown, now_ns=None, mono_ns=None):
    """(start, end) of the run in nanoseconds since the epoch, converted from systemd's CLOCK_MONOTONIC
    microseconds. A timestamp systemd does not report is taken as now."""
    now = time.time_ns() if now_ns is None else now_ns
    mono = time.clock_gettime_ns(time.CLOCK_MONOTONIC) if mono_ns is None else mono_ns
    def at(usec): return now - (mono - usec * 1000)
    start = shown.get('ExecMainStartTimestampMonotonic') or shown.get('InactiveExitTimestampMonotonic')
    end = shown.get('ExecMainExitTimestampMonotonic')
    start = min(at(start), now) if start else now
    end = min(at(end), now) if end and at(end) >= start else now
    return start, end

def span(unit, monitor, given, start, end):
    """The OTLP/JSON request for one run -> dict, or None when no run span is sent. monitor: the
    MONITOR_ variables. given: settings(unit). start, end: nanoseconds since the epoch."""
    m = UNIT.match(unit or '')
    trace = _hex(monitor.get('MONITOR_INVOCATION_ID'), 32)
    if not m or not trace or given.get('NOBBY_OTEL') == 'off': return None
    agent = (given.get('NOBBY_AGENT') or m.group(1))[:TEXT]
    result = (monitor.get('MONITOR_SERVICE_RESULT') or 'unknown')[:TEXT]
    code, status = (monitor.get('MONITOR_EXIT_CODE') or '')[:TEXT], (monitor.get('MONITOR_EXIT_STATUS') or '')[:TEXT]
    ok = result == 'success'
    attrs = [('gen_ai.operation.name', 'invoke_agent'), ('gen_ai.agent.name', agent), ('gen_ai.conversation.id', trace), (tp.SOURCE, tp.HARNESS)]
    if code == 'exited' and status.isdigit(): attrs.append(('process.exit.code', int(status)))
    if not ok: attrs.append(('error.type', result))
    said = '' if ok else result + (f': exit status {status}' if code == 'exited' and status else f': signal {status}' if code in ('killed', 'dumped') and status else '')
    def attr(k, v): return {'key': k, 'value': {'intValue': str(v)} if isinstance(v, int) else {'stringValue': v}}
    return {'resourceSpans': [{
        'resource': {'attributes': [attr('service.name', (given.get('NOBBY_OTEL_SERVICE') or 'agents')[:TEXT])]},
        'scopeSpans': [{'scope': {'name': 'nobby-agents'}, 'spans': [{
            'traceId': trace, 'spanId': trace[:16], 'name': f'invoke_agent {agent}', 'kind': KIND_INTERNAL,
            'startTimeUnixNano': str(start), 'endTimeUnixNano': str(max(start, end)),
            'attributes': [attr(k, v) for k, v in attrs],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': said}}]}]}]}

def send(doc, path=None, wait=SEND):
    """POST the request to the telemetry proxy over the Unix domain socket -> the HTTP status; None
    on ENOENT or ECONNREFUSED; 0 on any other failure. Never raises."""
    path = path or tp.SOCKET
    body = json.dumps(doc, separators=(',', ':')).encode()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(wait)
        try: s.connect(path)
        except (FileNotFoundError, ConnectionRefusedError): return None
        s.sendall(b'POST /v1/traces HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n'
                  + f'Content-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode() + body)
        got = b''
        while len(got) < 4096:                                  # read to EOF, so the server has written the whole response before close()
            more = s.recv(4096)
            if not more: break
            got += more
        first = got.split(None, 2)
        return int(first[1]) if len(first) > 1 and first[1].isdigit() else 0
    except (OSError, ValueError): return 0
    finally: s.close()

def main(argv, environ=None, err=None):
    environ, err = os.environ if environ is None else environ, err or sys.stderr
    try:
        unit = argv[0] if len(argv) == 1 else ''
        monitor = {k: environ.get(k) or '' for k in MONITOR}    # the only variables read from the process environment
        ran_as, invocation = monitor['MONITOR_UNIT'], _hex(monitor['MONITOR_INVOCATION_ID'], 32)
        if not UNIT.match(unit) or not SERVICE.match(ran_as) or not invocation: return 0
        given = settings(unit)
        if given.get('NOBBY_OTEL') == 'off': return 0
        held = shown(ran_as, invocation)
        start, end = times(held) if held else (logged(invocation) or times({}))
        doc = span(unit, monitor, given, start, end)
        if doc is not None:
            status = send(doc)
            if status is not None and status != 200:
                print(f'run-span: the telemetry proxy did not accept the run span' + (f' (HTTP {status})' if status else ''), file=err)
    except Exception as e:                                      # never a non-zero exit status
        print(f'run-span: no run span sent ({type(e).__name__})', file=err)
    return 0
