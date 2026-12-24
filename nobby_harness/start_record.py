# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The start record: what an agent unit is given at a start, written by the harness before the
agent's first process exists (docs/design/agent-configuration.md, decisions 6, 10 and 14).
libexec/record-start runs this.

The package ships a drop-in for every unit named agent-*.service,
/usr/lib/systemd/system/agent-.service.d/05-nobby-start-record.conf:

    [Unit]
    Wants=nobby-start-record@%n.service
    After=nobby-start-record@%n.service

Before each start of the agent's unit systemd starts that instance of
nobby-start-record@.service and waits for it. Its ExecStart= is
`/usr/libexec/nobby-agents-harness/record-start %i`. This process therefore runs in a unit of
the harness, as root, with that unit's environment. No command runs in the agent's unit: a
command there has the agent unit's Environment= and EnvironmentFile= (issue #47).

Inputs, and no others:

    argv[1]          the template's %i: the name of the agent's unit, or of a transient unit
                     of `nobby run`, agent-NAME.run-ID.service or agent-NAME.cmd-ID.service
    /usr/bin/busctl  two calls on the unit's object of org.freedesktop.systemd1:
                     org.freedesktop.DBus.Properties.GetAll, every property with its type and
                     its value, and org.freedesktop.DBus.Introspectable.Introspect, which
                     states for each property whether systemd marks it constant
    the two clocks   CLOCK_MONOTONIC, which systemd's ...TimestampMonotonic properties use,
                     and the time of day

Nothing is read from the process environment, and the one program is an absolute path.

Output: RUNS/UNIT/TIME.json, mode 0600, in a directory of mode 0700. TIME is CLOCK_MONOTONIC
in microseconds, 20 digits. The record of an invocation is the newest record of its unit
written before the invocation began. systemd assigns an invocation ID when the unit starts,
after this process has ended, so the record holds the ID the unit had before: `previous`.

    version           1
    unit              argv[1]
    at                {"monotonic_usec", "realtime"}
    state             ActiveState and SubState of the unit: inactive and dead, or activating
                      and auto-restart-queued before a restart
    previous          the invocation ID of the unit before this start, or ""
    files             {"unit": FragmentPath, "drop_ins": DropInPaths}, as systemd loaded them
    command           the commands of ExecStart=, each a list of arguments
    sandboxed, options, mode     as nobby_harness/agent_config.py derives them from the above
    triggered_by, restart        TriggeredBy= and Restart=
    user, group, no_new_privileges
    bind_paths, bind_read_only_paths      [{"source", "destination"}]
    ip_address_deny, ip_address_allow     addresses with a prefix length
    memory_max        bytes, or "infinity"
    environment       {"names", "files", "passed"}: the names of Environment=, the paths of
                      EnvironmentFile=, the names of PassEnvironment=. No value, and no
                      content of a file
    credentials       the names of LoadCredential=, LoadCredentialEncrypted=, SetCredential=,
                      SetCredentialEncrypted= and ImportCredential=. No value
    digests           {"settings": {"sha256", "properties"}, "resource_control": {the same}}

digests.settings is over every property of org.freedesktop.systemd1.Service whose
introspection data has org.freedesktop.DBus.Property.EmitsChangedSignal = const: name, type
and value. The properties of LISTED are in neither digest: the record states each of them
whole, so a digest that differs states that something the record does not list differs, such
as a setting with no field here, the value of a variable or the source of a credential. systemd's marking decides what is in it, so a setting a later systemd adds is in it.
digests.resource_control is over the properties named in RESOURCE_CONTROL that the unit has;
systemd applies those to a running unit and does not mark them. The properties of
org.freedesktop.systemd1.Unit are in neither: its dependency lists change when other units are
loaded.

What started the invocation is not here. systemd publishes it in the unit's property
ActivationDetails once the unit has started.

It keeps the KEEP newest records of a unit. find() is the pairing of a record with an invocation,
for nobby_harness/evidence.py and for the run span; forget() deletes the records of a transient
unit when its run has ended (nobby_harness/run_span.py). Exit status: 0 when the record is written, 1 when
it is not, with one line on standard error. The agent starts either way (Wants=).

Python standard library only.
"""
import hashlib, ipaddress, json, os, re, sys, time
import xml.etree.ElementTree as ET
from . import agent_config

RUNS = '/run/nobby-agents-harness/runs'
KEEP = 8
TIMEOUT = 3                        # seconds, for each of the two calls
UNIT_NAME = re.compile(r'agent-[A-Za-z0-9:_.-]+\.service\Z')
DESTINATION, SERVICE, UNIT = 'org.freedesktop.systemd1', 'org.freedesktop.systemd1.Service', 'org.freedesktop.systemd1.Unit'
CONSTANT = ('org.freedesktop.DBus.Property.EmitsChangedSignal', 'const')
INFINITY = 2**64 - 1
# The properties of bus_cgroup_vtable in systemd's src/core/dbus-cgroup.c (systemd main, 2026-12-24), and Slice.
RESOURCE_CONTROL = (
    'Delegate', 'DelegateControllers', 'DelegateSubgroup', 'CPUWeight', 'StartupCPUWeight', 'CPUQuotaPerSecUSec', 'CPUQuotaPeriodUSec',
    'AllowedCPUs', 'StartupAllowedCPUs', 'AllowedMemoryNodes', 'StartupAllowedMemoryNodes', 'CPUSetPartition', 'IOAccounting', 'IOWeight',
    'StartupIOWeight', 'IODeviceWeight', 'IOReadBandwidthMax', 'IOWriteBandwidthMax', 'IOReadIOPSMax', 'IOWriteIOPSMax',
    'IODeviceLatencyTargetUSec', 'MemoryAccounting', 'MemoryMin', 'MemoryLow', 'StartupMemoryLow', 'MemoryHigh', 'StartupMemoryHigh',
    'MemoryMax', 'StartupMemoryMax', 'MemorySwapMax', 'StartupMemorySwapMax', 'MemoryZSwapMax', 'StartupMemoryZSwapMax',
    'MemoryZSwapWriteback', 'DevicePolicy', 'DeviceAllow', 'TasksAccounting', 'TasksMax', 'IPAccounting', 'IPAddressAllow', 'IPAddressDeny',
    'IPIngressFilterPath', 'IPEgressFilterPath', 'DisableControllers', 'ManagedOOMSwap', 'ManagedOOMMemoryPressure',
    'ManagedOOMMemoryPressureLimit', 'ManagedOOMMemoryPressureDurationUSec', 'ManagedOOMPreference', 'OOMRules', 'BPFProgram',
    'SocketBindAllow', 'SocketBindDeny', 'RestrictNetworkInterfaces', 'BindNetworkInterface', 'MemoryPressureWatch',
    'MemoryPressureThresholdUSec', 'CPUPressureWatch', 'CPUPressureThresholdUSec', 'IOPressureWatch', 'IOPressureThresholdUSec', 'NFTSet',
    'CoredumpReceive', 'MemoryLimit', 'CPUShares', 'StartupCPUShares', 'BlockIOAccounting', 'BlockIOWeight', 'StartupBlockIOWeight',
    'BlockIODeviceWeight', 'BlockIOReadBandwidth', 'BlockIOWriteBandwidth', 'CPUAccounting', 'DefaultMemoryMin', 'DefaultMemoryLow',
    'DefaultStartupMemoryLow', 'Slice')


# The properties a field of the record states whole. They are in no digest.
LISTED = ('User', 'Group', 'NoNewPrivileges', 'BindPaths', 'BindReadOnlyPaths', 'Restart', 'PassEnvironment', 'EnvironmentFiles',
          'MemoryMax', 'IPAddressAllow', 'IPAddressDeny')


class NotRecorded(Exception):
    """The record is not written. Its text is the one line on standard error."""


def ask(unit, interface, method, *arguments):
    """One method call on the unit's object -> the first value of the answer. None when systemd did not answer."""
    out = agent_config._run([agent_config.BUSCTL, '--system', '--json=short', 'call', DESTINATION, agent_config.object_path(unit),
                             interface, method, *arguments], TIMEOUT)
    if out is None: return None
    try: return json.loads(out)['data'][0]
    except (ValueError, KeyError, IndexError, TypeError): return None


def properties(unit, ask=ask):
    """Every property of the unit -> {name: {"type": signature, "data": value}}. None when systemd did not answer."""
    got = ask(unit, 'org.freedesktop.DBus.Properties', 'GetAll', 's', '')
    if not isinstance(got, dict) or not all(isinstance(v, dict) and 'type' in v and 'data' in v for v in got.values()): return None
    return got


def constant(unit, ask=ask):
    """The names of the properties of the Service interface that systemd marks constant. None when systemd did
    not answer or the answer is not introspection data with that interface."""
    text = ask(unit, 'org.freedesktop.DBus.Introspectable', 'Introspect')
    if not isinstance(text, str): return None
    try: root = ET.fromstring(text)
    except ET.ParseError: return None
    for interface in root.findall('interface'):
        if interface.get('name') == SERVICE:
            return {p.get('name') for p in interface.findall('property')
                    if any((a.get('name'), a.get('value')) == CONSTANT for a in p.findall('annotation'))}
    return None


def digest(found, names):
    """One SHA-256 over the name, type and value of each property of `names` that the unit has and that is not
    in LISTED, in the order of the names -> {"sha256", "properties": how many}."""
    rows = [[n, found[n]['type'], found[n]['data']] for n in sorted(names) if n in found and n not in LISTED]
    text = json.dumps(rows, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return {'sha256': hashlib.sha256(text.encode()).hexdigest(), 'properties': len(rows)}


def _value(found, name, default=None):
    entry = found.get(name)
    return default if entry is None else entry['data']


def addresses(entries):
    """IPAddressDeny= or IPAddressAllow= as systemd holds it, [family, bytes, prefix length] each -> ["ADDRESS/N", ...].
    An entry that is not an address is given as it is, as JSON."""
    out = []
    for entry in entries or ():
        try: out.append(f'{ipaddress.ip_address(bytes(entry[1]))}/{int(entry[2])}')
        except (ValueError, TypeError, IndexError): out.append(json.dumps(entry))
    return out


def _paths(entries):
    return [{'source': e[0], 'destination': e[1]} for e in entries or () if isinstance(e, list) and len(e) >= 2]


def _first(found, *names):
    """The first field of each entry of the named properties, sorted, each once."""
    return sorted({e[0] if isinstance(e, list) else e for n in names for e in _value(found, n, ()) if e and (isinstance(e, str) or e[0])})


def record(unit, found, marked, monotonic_usec, realtime):
    """The record of one start. found: properties(). marked: constant()."""
    commands = [list(e[1]) for e in _value(found, 'ExecStart', ()) if isinstance(e, list) and len(e) > 1 and isinstance(e[1], list)]
    triggered_by, restart = list(_value(found, 'TriggeredBy', ())), _value(found, 'Restart')
    mode, options = agent_config.how({'TriggeredBy': ' '.join(triggered_by), 'Restart': restart} if 'TriggeredBy' in found else {}, commands)
    memory = _value(found, 'MemoryMax')
    return {
        'version': 1, 'unit': unit, 'at': {'monotonic_usec': monotonic_usec, 'realtime': realtime},
        'state': [_value(found, 'ActiveState'), _value(found, 'SubState')],
        'previous': bytes(_value(found, 'InvocationID', ())).hex(),
        'files': {'unit': _value(found, 'FragmentPath'), 'drop_ins': list(_value(found, 'DropInPaths', ()))},
        'command': commands, 'sandboxed': options is not None, 'options': options, 'mode': mode,
        'triggered_by': triggered_by, 'restart': restart,
        'user': _value(found, 'User'), 'group': _value(found, 'Group'), 'no_new_privileges': _value(found, 'NoNewPrivileges'),
        'bind_paths': _paths(_value(found, 'BindPaths')), 'bind_read_only_paths': _paths(_value(found, 'BindReadOnlyPaths')),
        'ip_address_deny': addresses(_value(found, 'IPAddressDeny')), 'ip_address_allow': addresses(_value(found, 'IPAddressAllow')),
        'memory_max': 'infinity' if memory == INFINITY else memory,
        'environment': {'names': sorted({e.split('=', 1)[0] for e in _value(found, 'Environment', ()) if isinstance(e, str)}),
                        'files': [e[0] for e in _value(found, 'EnvironmentFiles', ()) if isinstance(e, list) and e],
                        'passed': sorted(_value(found, 'PassEnvironment', ()))},
        'credentials': _first(found, 'LoadCredential', 'LoadCredentialEncrypted', 'SetCredential', 'SetCredentialEncrypted', 'ImportCredential'),
        'digests': {'settings': digest(found, marked), 'resource_control': digest(found, RESOURCE_CONTROL)},
    }


def write(runs, unit, rec):
    """Write the record and delete all but the KEEP newest of the unit -> the file's path."""
    directory = os.path.join(runs, unit)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    name = f'{rec["at"]["monotonic_usec"]:020d}.json'
    path, part = os.path.join(directory, name), os.path.join(directory, '.' + name)
    try: os.unlink(part)
    except FileNotFoundError: pass
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as f: json.dump(rec, f, sort_keys=True); f.write('\n')
    os.rename(part, path)
    for old in sorted(n for n in os.listdir(directory) if re.fullmatch(r'\d{20}\.json', n))[:-KEEP]:
        os.unlink(os.path.join(directory, old))
    return path


ROOT_READS = 'only root reads the start record'
RECORD = re.compile(r'\d{20}\.json\Z')


def find(unit, began=None, realtime=None, runs=RUNS):
    """The start record of one invocation of a unit: the newest record written before the invocation began
    -> (record, path), or (None, why). began: when it began on CLOCK_MONOTONIC, in microseconds, which is
    systemd's InactiveExitTimestampMonotonic. realtime: when it began as seconds since the epoch, for an
    invocation whose unit systemd no longer holds, from its first journal entry. One of the two is given."""
    directory = os.path.join(runs, unit)
    try: names = sorted(n for n in os.listdir(directory) if RECORD.match(n))
    except PermissionError: return None, ROOT_READS
    except OSError: return None, 'no start record was written for this unit'
    for name in reversed(names):
        if began is not None and int(name[:20]) > began: continue
        path = os.path.join(directory, name)
        try:
            with open(path) as f: rec = json.load(f)
        except PermissionError: return None, ROOT_READS
        except (OSError, ValueError): return None, 'the start record could not be read'
        if not isinstance(rec, dict) or rec.get('unit') != unit: return None, 'the start record is not of this unit'
        if began is None:
            at = (rec.get('at') or {}).get('realtime')
            if not isinstance(at, (int, float)) or realtime is None or at > realtime: continue
        return rec, path
    return None, 'no start record was written before this invocation began'


def forget(unit, runs=RUNS):
    """Delete the records of a unit and its directory. For a transient unit, whose name no later unit has."""
    directory = os.path.join(runs, unit)
    try:
        for name in os.listdir(directory): os.unlink(os.path.join(directory, name))
        os.rmdir(directory)
    except OSError: pass


def main(argv, err=None, runs=RUNS, ask=ask):
    err = err or sys.stderr
    os.umask(0o077)
    try:
        if len(argv) != 1 or not UNIT_NAME.match(argv[0]) or len(argv[0]) > 255 or '..' in argv[0]:
            raise NotRecorded('usage: record-start agent-NAME.service')
        unit = argv[0]
        found = properties(unit, ask)
        if found is None: raise NotRecorded(f'{unit}: systemd did not give its properties')
        if _value(found, 'LoadState') != 'loaded': raise NotRecorded(f'{unit}: systemd has no such unit loaded')
        marked = constant(unit, ask)
        if marked is None: raise NotRecorded(f'{unit}: systemd did not state which properties are constant')
        rec = record(unit, found, marked, time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000, time.time())
        try: write(runs, unit, rec)
        except OSError as e: raise NotRecorded(f'{unit}: the record was not written: {e}')
    except NotRecorded as e:
        print(f'record-start: {e}', file=err)
        return 1
    return 0
