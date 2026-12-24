# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The run span: one invoke_agent span for each run of an agent unit, sent by the harness and
not by the agent's process (docs/design/run-span.md). libexec/run-span runs this.

The package ships a drop-in for every unit named agent-*.service,
/usr/lib/systemd/system/agent-.service.d/10-nobby-run-span.conf:

    [Unit]
    OnSuccess=nobby-run-span-success@%n.service
    OnFailure=nobby-run-span-failure@%n.service

    [Service]
    Environment=NOBBY_RUN_SPAN=1

When the agent unit becomes inactive or failed, systemd starts one of the two template units.
Their ExecStart= is `/usr/libexec/nobby-agents-harness/run-span %i`. This process therefore runs
in a unit of the harness, with that unit's environment and sandboxing. No process is started
with the agent unit's Environment= or EnvironmentFile= (issue #47). There are two template
units because systemd sets the MONITOR_ variables only when one dependency type leads to the
triggered unit. `nobby run AGENT`, as root, runs the unit's ExecStart= command in a transient
unit named agent-NAME.run-ID.service (libexec/run-agent). The drop-in applies to that unit too,
so its handler is the instance named for the transient unit, and no other unit names that
instance: systemd sets the MONITOR_ variables only when one unit names a template unit
instance as its handler (issue #58). The run span of such a run has nobby.run.trigger =
manual. The transient unit of `nobby run AGENT -- COMMAND` is named agent-NAME.cmd-ID.service;
it is not a run of the agent, and nothing is sent for it.

Inputs, and no others:

    argv[1]                                the template's %i: the agent's unit name, or the name of the
                                           transient unit of `nobby run AGENT`, agent-NAME.run-ID.service
    $MONITOR_UNIT                          set by systemd: the unit that triggered this one, which is
                                           the agent's unit or the transient unit of `nobby run AGENT`
    $MONITOR_INVOCATION_ID                 set by systemd: that unit's invocation ID, the trace id
    $MONITOR_SERVICE_RESULT, $MONITOR_EXIT_CODE, $MONITOR_EXIT_STATUS   set by systemd
    /usr/bin/systemctl show                of the agent's unit: Environment=, for NOBBY_AGENT, NOBBY_OTEL,
                                           NOBBY_OTEL_SERVICE and NOBBY_AGENT_KIND; ExecStart, User,
                                           MemoryMax and IPAddressDeny. Of $MONITOR_UNIT: InvocationID,
                                           the ExecMain timestamps, MemoryPeak, CPUUsageNSec and NRestarts
    /etc/nobby-agents/hosts/AGENT.conf     the agent's egress allowlist, when the unit has IPAddressDeny=:
                                           the number of entries in `names`. Only root can write it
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
    nobby.run_id            $MONITOR_INVOCATION_ID, which is also the trace ID: the attribute the telemetry proxy adds to
                            the spans of the agent's own process (span_context.py), so one filter returns the whole run

And what the harness and systemd know about the run (decision 5 of the design note):

    nobby.version                 the harness's version
    nobby.unit                    the agent's unit name
    nobby.run.trigger             `manual` for a run by `nobby run AGENT`. Omitted for every other run: systemd
                                  does not report what started a unit
    nobby.agent.kind              NOBBY_AGENT_KIND from Environment=, when set
    nobby.agent.mode              how the unit runs, from what systemd has loaded (agent_config.how()): `daemon`, `scheduled`,
                                  `triggered` or `manual`. Omitted when systemd did not give TriggeredBy=, Restart= or the commands of ExecStart=
    nobby.model.service           the NAME of each --model NAME given to libexec/sandbox, joined with commas
    nobby.network.limited         true when the unit's IPAddressDeny property is not empty
    nobby.network.allowed_hosts   the number of entries in the agent's egress allowlist, when limited. Omitted
                                  when the file cannot be parsed, and while its `watch` allows every host
    nobby.memory.max              the unit's MemoryMax in bytes, when it has one
    nobby.memory.peak             MemoryPeak in bytes        } of $MONITOR_UNIT, and only when its InvocationID
    nobby.cpu.time                CPUUsageNSec in seconds    } is still $MONITOR_INVOCATION_ID: a unit that has
    nobby.restarts                NRestarts                  } restarted or is unloaded reports another run's values
    process.owner                 the unit's User=, or `root` when it has none

    nobby.settings.kind           `started` when the mode, the model services, the network, the memory limit and
                                  the owner above are those of the start record of this invocation
                                  (nobby_harness/start_record.py): what the run was given. `loaded_after_run` when
                                  no record was found and they were read from systemd after the run, which is also
                                  the case for a run by `nobby run AGENT`

The start record of an invocation is the newest record of $MONITOR_UNIT written before the
invocation began: by InactiveExitTimestampMonotonic when the unit still holds the invocation,
else by the time of its first journal entry. NOBBY_AGENT, NOBBY_OTEL, NOBBY_OTEL_SERVICE and
NOBBY_AGENT_KIND are read after the run in both cases: a start record holds the name of a
variable and no value. An attribute whose value is not known is omitted. A failure to read
any of these leaves the run span with the attributes above them.

When $1 names a transient unit of `nobby run`, its start records are deleted: no later unit
has that name.

Transport: HTTP/1.1 over the Unix domain socket telemetry_proxy.SOCKET, not TCP port 4318.
The telemetry proxy accepts only UID 0 there (SO_PEERCRED), writes NOBBY_SOURCE=harness to the
journal entry, and rejects nobby.source on the TCP port.

When the socket does not exist (ENOENT) or nothing listens on it (ECONNREFUSED), the same
request without the attribute nobby.source is sent over TCP to 127.0.0.1:4318, where agents
send by default: the owner runs another program there, such as an OpenTelemetry Collector, and
nobby-telemetry-proxy.service does not start. No program checks who sent that request, so it
does not carry an attribute that says the harness did. When nothing listens there either,
nothing is sent and nothing is logged. The unit's NOBBY_OTEL_ENDPOINT is not used. When it is
nobby-telemetry-proxy.service that listens there, its socket being absent, it rejects the
request: a run span's IDs are accepted on the socket only (telemetry_proxy.has_run_span()).

A unit with Environment=NOBBY_OTEL=off gets no run span. NOBBY_OTEL=harness does not disable it.

It always exits 0. connect(), send() and recv() share a timeout of SEND seconds, and each of
the two programs has the same timeout.
"""
import json, os, re, shlex, socket, subprocess, sys, time
from . import __version__, peer, telemetry_proxy as tp


SYSTEMCTL, JOURNALCTL = '/usr/bin/systemctl', '/usr/bin/journalctl'
UNIT = re.compile(r'agent-([A-Za-z0-9][A-Za-z0-9_.@:-]{0,200})\.service\Z')
SERVICE = re.compile(r'[A-Za-z0-9_.@:\\-]{1,250}\.service\Z')     # any .service unit name: $MONITOR_UNIT
MONITOR = ('MONITOR_UNIT', 'MONITOR_INVOCATION_ID', 'MONITOR_SERVICE_RESULT', 'MONITOR_EXIT_CODE', 'MONITOR_EXIT_STATUS')
SETTINGS = ('NOBBY_AGENT', 'NOBBY_OTEL', 'NOBBY_OTEL_SERVICE', 'NOBBY_AGENT_KIND')    # read from the unit's Environment= property, never from the process environment
DESCRIBED = ('TriggeredBy', 'Restart', 'User', 'MemoryMax', 'IPAddressDeny')   # properties of the agent's unit: its settings when run-span reads them
USED = ('MemoryPeak', 'CPUUsageNSec', 'NRestarts')                # properties of $MONITOR_UNIT, valid for the invocation it holds
UNSET = 2 ** 64 - 1                # the value systemd reports for a counter it has no value for
RUNS = '/run/nobby-agents-harness/runs'    # the start records (nobby_harness/start_record.py)
HOSTS = '/etc/nobby-agents/hosts'  # the egress allowlists, one file for each limited agent (nobby_harness/host_proxy.py)
KIND = re.compile(r'[a-z0-9][a-z0-9_.-]{0,63}\Z')
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
SEND = 2                           # the socket timeout, and the timeout of each program, in seconds
TCP = (tp.HOST, tp.PORT)           # where the run span is sent when the telemetry proxy's socket has no listener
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
    """The ExecMain timestamps of a unit, in microseconds of CLOCK_MONOTONIC, and its MemoryPeak,
    CPUUsageNSec and NRestarts, when the unit still holds this invocation ID. {} when it does
    not: it has restarted, or it is unloaded. A property with no value is left out."""
    got = _show(unit, 'InvocationID', 'ExecMainStartTimestampMonotonic', 'ExecMainExitTimestampMonotonic', 'InactiveExitTimestampMonotonic', *USED)
    if _hex(got.get('InvocationID'), 32) != invocation: return {}
    return {k: int(v) for k, v in got.items() if k != 'InvocationID' and v.isdigit() and int(v) != UNSET and (int(v) or k == 'NRestarts')}

def allowed_hosts(agent, now=None):
    """The number of entries in the agent's egress allowlist -> int. None when it has no file,
    when the file cannot be parsed, and while its `watch` allows every host."""
    try:
        from . import host_proxy
        got = host_proxy.read(agent, os.path.join(HOSTS, f'{agent}.conf'))
        return None if got['watch'] > (time.time() if now is None else now) else len(got['rules'].lines)
    except Exception: return None

def about(unit, given, described, held, manual=False, found=None):
    """The attributes of decision 5 -> [(key, value)]. given: settings(unit). described: the
    DESCRIBED properties of the agent's unit. held: shown($MONITOR_UNIT, invocation). manual:
    the run was made by `nobby run AGENT`. found: the commands of the agent unit's ExecStart=,
    as agent_config.commands() returns them, or None when they were not read."""
    from . import agent_config
    out = [('nobby.version', __version__), ('nobby.unit', unit)]
    if manual: out.append(('nobby.run.trigger', 'manual'))
    if KIND.match(given.get('NOBBY_AGENT_KIND') or ''): out.append(('nobby.agent.kind', given['NOBBY_AGENT_KIND']))
    mode, options = agent_config.how(described, found)
    if mode is not None: out.append(('nobby.agent.mode', mode))
    if options is not None:
        models = [options[i + 1] for i, word in enumerate(options[:-1]) if word == '--model' and MODEL.match(options[i + 1])]
        if models: out.append(('nobby.model.service', ','.join(models)[:TEXT]))
    if 'IPAddressDeny' in described:
        limited = bool(described['IPAddressDeny'].strip())
        out.append(('nobby.network.limited', limited))
        hosts = allowed_hosts(UNIT.match(unit).group(1)) if limited else None
        if hosts is not None: out.append(('nobby.network.allowed_hosts', hosts))
    most = described.get('MemoryMax', '')
    if most.isdigit() and int(most) != UNSET: out.append(('nobby.memory.max', int(most)))
    if 'MemoryPeak' in held: out.append(('nobby.memory.peak', held['MemoryPeak']))
    if 'CPUUsageNSec' in held: out.append(('nobby.cpu.time', held['CPUUsageNSec'] / 1e9))
    if 'NRestarts' in held: out.append(('nobby.restarts', held['NRestarts']))
    if 'User' in described: out.append(('process.owner', (described['User'] or 'root')[:TEXT]))
    return out

def from_record(rec):
    """A start record -> (described, found): the same two values about() takes from systemd after a run."""
    memory = rec.get('memory_max')
    described = {'TriggeredBy': ' '.join(rec.get('triggered_by') or ()), 'Restart': rec.get('restart') or '', 'User': rec.get('user') or '',
                 'MemoryMax': str(memory) if isinstance(memory, int) else '', 'IPAddressDeny': ' '.join(rec.get('ip_address_deny') or ())}
    found = rec.get('command')
    return described, found if isinstance(found, list) else None

def started_with(ran_as, held, invocation):
    """The start record of the invocation of $MONITOR_UNIT, or None."""
    from . import start_record
    began = held.get('InactiveExitTimestampMonotonic') or held.get('ExecMainStartTimestampMonotonic')     # the record is written before both
    if began: return start_record.find(ran_as, began=began, runs=RUNS)[0]
    if held: return None                                        # the unit holds the invocation and gave no time for its start
    at = logged(invocation)
    return start_record.find(ran_as, realtime=at[0] / 1e9, runs=RUNS)[0] if at else None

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

def span(unit, monitor, given, start, end, more=()):
    """The OTLP/JSON request for one run -> dict, or None when no run span is sent. monitor: the
    MONITOR_ variables. given: settings(unit). start, end: nanoseconds since the epoch. more:
    about(...), further attributes as (key, value) with a str, bool, int or float value."""
    m = UNIT.match(unit or '')
    trace = _hex(monitor.get('MONITOR_INVOCATION_ID'), 32)
    if not m or not trace or given.get('NOBBY_OTEL') == 'off': return None
    agent = (given.get('NOBBY_AGENT') or m.group(1))[:TEXT]
    result = (monitor.get('MONITOR_SERVICE_RESULT') or 'unknown')[:TEXT]
    code, status = (monitor.get('MONITOR_EXIT_CODE') or '')[:TEXT], (monitor.get('MONITOR_EXIT_STATUS') or '')[:TEXT]
    ok = result == 'success'
    attrs = [('gen_ai.operation.name', 'invoke_agent'), ('gen_ai.agent.name', agent), ('gen_ai.conversation.id', trace), ('nobby.run_id', trace), (tp.SOURCE, tp.HARNESS)]
    if code == 'exited' and status.isdigit(): attrs.append(('process.exit.code', int(status)))
    if not ok: attrs.append(('error.type', result))
    said = '' if ok else result + (f': exit status {status}' if code == 'exited' and status else f': signal {status}' if code in ('killed', 'dumped') and status else '')
    attrs += list(more)
    def attr(k, v): return {'key': k, 'value': {'boolValue': v} if isinstance(v, bool) else {'intValue': str(v)} if isinstance(v, int) else {'doubleValue': v} if isinstance(v, float) else {'stringValue': v}}
    return {'resourceSpans': [{
        'resource': {'attributes': [attr('service.name', (given.get('NOBBY_OTEL_SERVICE') or 'agents')[:TEXT])]},
        'scopeSpans': [{'scope': {'name': 'nobby-agents'}, 'spans': [{
            'traceId': trace, 'spanId': trace[:16], 'name': f'invoke_agent {agent}', 'kind': KIND_INTERNAL,
            'startTimeUnixNano': str(start), 'endTimeUnixNano': str(max(start, end)),
            'attributes': [attr(k, v) for k, v in attrs],
            'status': {} if ok else {'code': STATUS_ERROR, 'message': said}}]}]}]}

def without_source(doc):
    """A copy of the request in which no span has the attribute nobby.source."""
    doc = json.loads(json.dumps(doc))
    for resource in doc['resourceSpans']:
        for scope in resource['scopeSpans']:
            for one in scope['spans']: one['attributes'] = [a for a in one['attributes'] if a['key'] != tp.SOURCE]
    return doc

def send(doc, path=None, wait=SEND, address=None):
    """POST the request -> the HTTP status; None on ENOENT or ECONNREFUSED; 0 on any other failure.
    Never raises. To the telemetry proxy over the Unix domain socket at path; or, given address,
    a (host, port), to that address over TCP."""
    body = json.dumps(doc, separators=(',', ':')).encode()
    try: s = socket.socket(socket.AF_INET if address else socket.AF_UNIX, socket.SOCK_STREAM)
    except OSError: return 0
    try:
        s.settimeout(wait)
        try: s.connect(tuple(address) if address else path or tp.SOCKET)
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
        named, manual = peer.manual(unit), False
        if named:                                               # the transient unit of a manual run
            from . import start_record
            start_record.forget(unit, RUNS)                     # no later unit has this name
            if named[1] != 'run': return 0                      # `nobby run AGENT -- COMMAND`: not a run of the agent
            unit, manual = named[0], True                       # `nobby run AGENT`
        monitor = {k: environ.get(k) or '' for k in MONITOR}    # the only variables read from the process environment
        ran_as, invocation = monitor['MONITOR_UNIT'], _hex(monitor['MONITOR_INVOCATION_ID'], 32)
        if not UNIT.match(unit) or not SERVICE.match(ran_as) or not invocation: return 0
        given = settings(unit)
        if given.get('NOBBY_OTEL') == 'off': return 0
        held = shown(ran_as, invocation)
        stamps = {k: v for k, v in held.items() if k.endswith('Monotonic')}
        start, end = times(stamps) if stamps else (logged(invocation) or times({}))
        try:
            from . import agent_config
            rec = None if manual else started_with(ran_as, held, invocation)
            described, found = from_record(rec) if rec else (_show(unit, *DESCRIBED), agent_config.commands(unit, SEND))
            more = about(unit, given, described, held, manual, found) + [('nobby.settings.kind', 'started' if rec else 'loaded_after_run')]
        except Exception: more = []                             # the run span is sent without them
        doc = span(unit, monitor, given, start, end, more)
        if doc is not None:
            status, to = send(doc), 'the telemetry proxy'
            if status is None: status, to = send(without_source(doc), address=TCP), f'the program on {TCP[0]}:{TCP[1]}'
            if status is not None and not 200 <= status < 300:
                print(f'run-span: {to} did not accept the run span' + (f' (HTTP {status})' if status else ''), file=err)
    except Exception as e:                                      # never a non-zero exit status
        print(f'run-span: no run span sent ({type(e).__name__})', file=err)
    return 0
