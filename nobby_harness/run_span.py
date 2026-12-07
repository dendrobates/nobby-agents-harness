# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The run span: one invoke_agent span for each run of an agent unit, sent by the harness and
not by the agent's process (docs/design/run-span.md). libexec/run-span runs this.

The package ships a drop-in for every unit named agent-*.service,
/usr/lib/systemd/system/agent-.service.d/10-nobby-run-span.conf:

    ExecStopPost=-+/usr/libexec/nobby-agents-harness/run-span %n

systemd runs ExecStopPost= after the unit's main process has exited, whatever the result. The
+ prefix runs the line with full privileges: UID 0, without the unit's User= and outside its
sandboxing. The - prefix ignores a non-zero exit status. `nobby run AGENT`, as root, runs the
unit's ExecStart= command in a transient unit and passes it the same property, with the
agent's unit name in place of %n (libexec/run-agent).

Inputs, and no others:

    argv[1]                                the agent's unit name
    $INVOCATION_ID                         set by systemd: the trace id
    $SERVICE_RESULT, $EXIT_CODE, $EXIT_STATUS   set by systemd for ExecStopPost=
    $NOBBY_AGENT, $NOBBY_OTEL, $NOBBY_OTEL_SERVICE   the unit's Environment= lines
    /proc/self/cgroup                      the unit this process runs in: the agent's unit, or
                                           the transient unit of `nobby run AGENT`
    systemctl show UNIT                    ExecMainStartTimestampMonotonic,
                                           ExecMainExitTimestampMonotonic, InactiveExitTimestampMonotonic

It reads no file an agent can write. A unit with EnvironmentFile= naming a file its agent can
write lets that agent set the three NOBBY_ variables; no unit the harness writes has one.
libexec/run-span starts Python with -I, so the unit's PYTHON* variables are ignored.

Output: one OTLP/JSON request with one span, `invoke_agent NAME`.

    traceId                 $INVOCATION_ID
    spanId                  its first 16 hex characters, so any process of the run can compute it
    start, end              the two ExecMain timestamps, converted from CLOCK_MONOTONIC; now, for
                            one systemd does not report
    gen_ai.agent.name       $NOBBY_AGENT, or the unit name without `agent-` and `.service`
    status                  ERROR unless $SERVICE_RESULT is `success`
    error.type              $SERVICE_RESULT when it is not `success`: exit-code, signal, oom-kill, timeout, ...
    status message          $SERVICE_RESULT and the exit status or the signal name
    process.exit.code       $EXIT_STATUS when $EXIT_CODE is `exited`
    nobby.source            `harness`

Transport: HTTP/1.1 over the Unix domain socket telemetry_proxy.SOCKET, not TCP port 4318.
The telemetry proxy accepts only UID 0 there (SO_PEERCRED), writes NOBBY_SOURCE=harness to the
journal entry, and rejects nobby.source on the TCP port. When the socket does not exist
(ENOENT) or nothing listens on it (ECONNREFUSED), because nobby-telemetry-proxy.service is not
running or the owner runs a collector on the port, nothing is sent and nothing is logged.

A unit with NOBBY_OTEL=off gets no run span.

It always exits 0. connect(), send() and recv() share a timeout of SEND seconds.
"""
import json, os, re, socket, subprocess, sys, time
from . import telemetry_proxy as tp

UNIT = re.compile(r'agent-([A-Za-z0-9][A-Za-z0-9_.@:-]{0,200})\.service\Z')
RAN_AS = re.compile(r'[A-Za-z0-9_.@:\\-]{1,250}\.service\Z')      # a .service unit name as a cgroup path component
SEND = 2                           # the socket timeout, and the timeout of `systemctl show`, in seconds
TEXT = 200                         # the characters kept of a name or a word from the environment
STATUS_ERROR, KIND_INTERNAL = 2, 1

def _hex(value, length):
    value = (value or '').replace('-', '').lower()
    return value if len(value) == length and not value.strip('0123456789abcdef') and value.strip('0') else None

def _within(text=None):
    """The name of the unit this process runs in, from /proc/self/cgroup: the last path component
    that is a .service unit name. '' when there is none."""
    if text is None:
        try:
            with open('/proc/self/cgroup') as f: text = f.read()
        except OSError: return ''
    for line in text.splitlines():
        parts = [p for p in line.split(':', 2)[-1].split('/') if RAN_AS.match(p)]
        if parts: return parts[-1]
    return ''

def _show(unit):
    """The unit's ExecMain and InactiveExit timestamps from `systemctl show`, in microseconds of CLOCK_MONOTONIC. {} on failure."""
    try: r = subprocess.run(['systemctl', 'show', unit, '-p', 'ExecMainStartTimestampMonotonic', '-p', 'ExecMainExitTimestampMonotonic',
                             '-p', 'InactiveExitTimestampMonotonic'], capture_output=True, text=True, timeout=SEND)
    except (OSError, subprocess.SubprocessError): return {}
    out = {}
    for line in (r.stdout or '').splitlines():
        k, _, v = line.partition('=')
        if v.isdigit() and int(v): out[k] = int(v)
    return out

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

def span(unit, environ, shown, now_ns=None, mono_ns=None):
    """The OTLP/JSON request for one run -> dict, or None when no run span is sent."""
    m = UNIT.match(unit or '')
    trace = _hex(environ.get('INVOCATION_ID'), 32)
    if not m or not trace or environ.get('NOBBY_OTEL') == 'off': return None
    agent = (environ.get('NOBBY_AGENT') or m.group(1))[:TEXT]
    result = (environ.get('SERVICE_RESULT') or 'unknown')[:TEXT]
    code, status = (environ.get('EXIT_CODE') or '')[:TEXT], (environ.get('EXIT_STATUS') or '')[:TEXT]
    ok = result == 'success'
    start, end = times(shown, now_ns, mono_ns)
    attrs = [('gen_ai.operation.name', 'invoke_agent'), ('gen_ai.agent.name', agent), ('gen_ai.conversation.id', trace), (tp.SOURCE, tp.HARNESS)]
    if code == 'exited' and status.isdigit(): attrs.append(('process.exit.code', int(status)))
    if not ok: attrs.append(('error.type', result))
    said = '' if ok else result + (f': exit status {status}' if code == 'exited' and status else f': signal {status}' if code in ('killed', 'dumped') and status else '')
    def attr(k, v): return {'key': k, 'value': {'intValue': str(v)} if isinstance(v, int) else {'stringValue': v}}
    return {'resourceSpans': [{
        'resource': {'attributes': [attr('service.name', (environ.get('NOBBY_OTEL_SERVICE') or 'agents')[:TEXT])]},
        'scopeSpans': [{'scope': {'name': 'nobby-agents'}, 'spans': [{
            'traceId': trace, 'spanId': trace[:16], 'name': f'invoke_agent {agent}', 'kind': KIND_INTERNAL,
            'startTimeUnixNano': str(start), 'endTimeUnixNano': str(end),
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
        doc = span(unit, environ, _show(_within() or unit) if UNIT.match(unit) else {})
        if doc is not None:
            status = send(doc)
            if status is not None and status != 200:
                print(f'run-span: the telemetry proxy did not take the span for this run' + (f' (status {status})' if status else ''), file=err)
    except Exception as e:                                      # never a non-zero exit status: this is ExecStopPost= of the agent's unit
        print(f'run-span: no span for this run ({type(e).__name__})', file=err)
    return 0
