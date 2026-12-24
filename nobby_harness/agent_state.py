# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What is known of an agent without starting a process as it and without root: its unit file,
systemd's properties of the unit, and its settings files (docs/design/desktop.md).

    agent_state.names()            every agent: a unit agent-NAME.service in a directory of unit_file.UNIT_DIRS
    agent_state.row(name)          the keys of one agent in nobby list --json
    agent_state.sections(name)     the sections of nobby show AGENT --json

nobby list and the first lines of nobby show read the same functions, so the text output and
the JSON output state the same facts. Nothing here runs libexec/sandbox-probe: what the sandbox
gives a running agent is measured by nobby show AGENT, as root.

A grant read from the unit file is what the unit configures. It is not verified against the
mount namespace of a running agent.

Sources, and what a user who is not root reads of each (docs/trials/desktop.md):
    /etc/systemd/system/agent-NAME.service   mode 0644: read
    systemctl show                           read
    /etc/nobby-agents/hosts/NAME.conf        mode 0644: read
No value of an Environment= line and no path or content of a credential is returned: of a
LoadCredential= line, the name before the colon only.

Python standard library only.
"""
import os, pwd, subprocess
from . import agent_config, evidence, approve_cli, agents, hosts_cli, host_proxy, json_document as jd, telemetry_cli, telemetry_read, unit_file, users

SERVICE = ('ActiveState', 'SubState', 'Result', 'ExecMainStatus', 'InvocationID', 'ExecMainStartTimestamp', 'ExecMainExitTimestamp',
           'NRestarts', 'MemoryMax', 'IPAddressDeny')
TIMER = ('ActiveState', 'LastTriggerUSec', 'NextElapseUSecRealtime')
NETWORK = ('open', 'limited', 'limited_not_loaded', 'unknown')


class Unreadable(Exception):
    """A directory or a file that this user cannot read. The message is its path."""

class NotFound(Exception):
    """There is no unit of that agent."""


def _units(units=None): return units or unit_file.UNITS


def names(units=None):
    """Every agent, in order. Unreadable when the directory of units cannot be listed: that is
    not the same as a machine with no agent."""
    from . import agent_cli
    try: found = unit_file.names(units)
    except OSError as e: raise Unreadable(e.filename or unit_file.dirs(units)[0]) from None
    return [n for n in found if agent_cli.NAME.match(n)]


def lines(agent, units=None):
    """The lines of the agent's unit file. NotFound, or Unreadable."""
    path = unit_file.source(agent, units)
    try:
        with open(path, errors='replace') as f: return f.read().split('\n')
    except FileNotFoundError: raise NotFound(agent) from None
    except OSError: raise Unreadable(path) from None


def show(unit, properties):
    """Properties of a unit from `systemctl show` -> {name: value}, times as seconds since the
    epoch ("@N"). None when systemd did not respond: a missing answer is never an answer."""
    try:
        r = subprocess.run(['systemctl', 'show', unit, '--timestamp=unix', *[f'--property={p}' for p in properties]],
                           capture_output=True, text=True, errors='replace', timeout=60)
    except (OSError, subprocess.SubprocessError): return None
    if r.returncode != 0: return None
    got = {}
    for line in r.stdout.splitlines():
        key, eq, value = line.partition('=')
        if eq and key in properties: got[key] = value.strip()
    return got


def _time(value):
    """A timestamp property printed with --timestamp=unix -> seconds, or None when it is not set."""
    value = (value or '').strip()
    if not value.startswith('@'): return None
    try: n = int(value[1:])
    except ValueError: return None
    return n if n > 0 else None


def _whole(value):
    try: return int(value)
    except (TypeError, ValueError): return None


def result(shown):
    """systemd's Result of the unit's last invocation, or None when the unit has none to report: Result is
    "success" for a unit that never ran and for one that is running, so "success" is returned only with the
    time its main process exited. Any other value is a failure and is returned as it is."""
    value = (shown or {}).get('Result') or None
    if value == 'success' and _time((shown or {}).get('ExecMainExitTimestamp')) is None: return None
    return value


def runs(c):
    """The keys of nobby list --json and of the agent section of nobby show --json that agent_config.read()
    gives (docs/design/agent-configuration.md): how the agent runs, what starts it, whether a run of it ends,
    and whether its unit runs the sandbox. None: not known."""
    return {'mode': c.mode, 'stays': c.stays, 'triggers': c.triggers, 'sandboxed': c.sandboxed}


def _value(text, key):
    """The last value of `key=` in the unit's lines, comments excluded. None when it has none."""
    found = [l.strip()[len(key) + 1:].strip() for l in text if l.strip().startswith(key + '=')]
    return found[-1] if found else None


def credentials(text):
    """The names of the unit's credentials: the part of each LoadCredential= and
    LoadCredentialEncrypted= value before the first colon. Never a path."""
    found = []
    for l in text:
        l = l.strip()
        for key in ('LoadCredential=', 'LoadCredentialEncrypted='):
            if l.startswith(key):
                name = l[len(key):].split(':', 1)[0].strip()
                if name and name not in found: found.append(name)
    return found


def network(agent, shown):
    """The agent's network policy -> one of NETWORK. shown: its unit's properties, or None.
    open: it has no allowlist file. limited: it has one, and the unit's IPAddressDeny is set.
    limited_not_loaded: it has one, and the unit's IPAddressDeny is empty, so systemd blocks
    nothing. unknown: the file cannot be read or parsed, or systemd did not respond."""
    try:
        if not os.path.exists(host_proxy.file_of(agent)): return 'open'
        hosts_cli.state(agent)
    except Exception: return 'unknown'
    if shown is None or 'IPAddressDeny' not in shown: return 'unknown'
    return 'limited' if shown['IPAddressDeny'].strip() else 'limited_not_loaded'


def row(agent, units=None):
    """One agent's keys in nobby list --json."""
    unit = f'agent-{agent}.service'
    shown = show(unit, SERVICE)
    telemetry = telemetry_cli.status(agent, _units(units))
    return {'name': agent, 'unit': unit, 'kind': agents.kind_of(agent, _units(units)) or None,
            **runs(agent_config.read(agent, units)),
            'evidence': evidence.summary(evidence.read(agent, kinds=('loaded', 'started'), units=units)),
            'active_state': (shown or {}).get('ActiveState') or None,
            'last_result': result(shown),
            'last_exit': jd.when(_time((shown or {}).get('ExecMainExitTimestamp'))),
            'network': network(agent, shown),
            'telemetry': {'-': 'none', 'not known': 'unknown'}.get(telemetry, telemetry),
            'spans': telemetry_read.spans_of(agent, _units(units))[0]}


def _systemd(agent, c):
    unit = f'agent-{agent}.service'
    keys = ('active_state', 'sub_state', 'result', 'exit_status', 'invocation_id', 'started', 'exited', 'restarts', 'memory_max', 'timer')
    shown = show(unit, SERVICE)
    if shown is None: return jd.unavailable('command_failed', *keys), None
    timer = None
    started_by = next((t for t in c.triggers or () if t.endswith('.timer')), None)
    if started_by:
        t = show(started_by, TIMER) or {}
        timer = {'unit': started_by, 'active_state': t.get('ActiveState') or None, 'last': jd.when(_time(t.get('LastTriggerUSec'))),
                 'next': jd.when(_time(t.get('NextElapseUSecRealtime')))}
    return jd.ok(active_state=shown.get('ActiveState') or None, sub_state=shown.get('SubState') or None,
                 result=result(shown),
                 exit_status=_whole(shown.get('ExecMainStatus')) if _time(shown.get('ExecMainExitTimestamp')) is not None else None,
                 invocation_id=shown.get('InvocationID') or None,
                 started=jd.when(_time(shown.get('ExecMainStartTimestamp'))), exited=jd.when(_time(shown.get('ExecMainExitTimestamp'))),
                 restarts=_whole(shown.get('NRestarts')), memory_max=_whole(shown.get('MemoryMax')), timer=timer), shown


def _identity(agent, text, units):
    # The user the agent runs as: systemd's answer for the loaded unit, which has every drop-in systemd applies;
    # the files when systemd was not asked or gave none (users.identities()). The same source decides shared_with.
    who = users.identity(agent, _units(units))
    user = who.user or 'root'
    try: uid = pwd.getpwnam(user).pw_uid
    except KeyError: uid = None
    try: beside = users.agents_of(who.user, _units(units), but=agent)
    except Exception: beside = []
    return jd.ok(user=user, group=who.group, uid=uid, shared_with=beside, source=who.source,
                 unit_file_user=(who.file_user or 'root') if (who.file_user or 'root') != user else None, set_in=who.set_in, needs_reload=who.reload)


def _grants(agent, text, units):
    got = unit_file.grants(agent, _units(units))
    names_ = credentials(text)
    if got is None: return jd.ok(evidence='configured', recognized=False, paths=None, models=None, credentials=names_)
    return jd.ok(evidence='configured', recognized=True,
                 paths=[{'option': option, 'path': path} for option, path in got if path is not None and option != '--model'],
                 models=[path for option, path in got if option == '--model' and path],
                 credentials=names_)


def _network(agent, shown):
    keys = ('policy', 'dns', 'watch_until', 'hosts')
    file = host_proxy.file_of(agent)
    try: there = os.path.exists(file)
    except OSError: there = False
    if not there:
        return jd.ok(policy='open', dns=None, watch_until=None, hosts=None)
    if not os.access(file, os.R_OK): return jd.unavailable('permission_denied', *keys)
    try: s = hosts_cli.state(agent)
    except Exception: return jd.unavailable('parse_error', *keys)
    watch = s.get('watch') or 0
    return jd.ok(policy=network(agent, shown), dns=bool(s.get('resolver')), watch_until=jd.when(watch) if watch > hosts_cli._now() else None,
                 hosts=len(s.get('names') or []))


def sections(agent, units=None):
    """The sections of nobby show AGENT --json. NotFound when there is no unit of that agent at
    the first read; Unreadable when its unit file cannot be read."""
    text = lines(agent, units)
    c = agent_config.read(agent, units)
    systemd, shown = _systemd(agent, c)
    telemetry = telemetry_cli.status(agent, _units(units))
    sent, set_in = telemetry_read.spans_of(agent, _units(units))          # which spans NOBBY_OTEL in the unit leaves: all, harness or none
    facts, declared = evidence.document(evidence.read(agent, units=units), jd.when, jd.plain)
    return {
        'agent': jd.ok(name=agent, unit=f'agent-{agent}.service', unit_file=unit_file.find(agent, units), other_unit_files=unit_file.others(agent, units),
                       kind=agents.kind_of(agent, _units(units)) or None, **runs(c), timer_not_started=c.timer_not_started,
                       notes=[{'key': key, 'text': text_} for key, text_ in agent_config.notes(c)]),
        'systemd': systemd,
        'identity': _identity(agent, text, units),
        'grants': _grants(agent, text, units),
        'network': _network(agent, shown),
        'telemetry': jd.ok(state={'-': 'none', 'not known': 'unknown'}.get(telemetry, telemetry), spans=sent, spans_set_in=set_in),
        'approvals': jd.ok(state={'not known': 'unknown'}.get(approve_cli.status(agent, _units(units)), approve_cli.status(agent, _units(units))), enforced=False),
        'facts': jd.ok(**facts),
        'declared': jd.ok(**declared),
        'sandbox_view': jd.not_collected('requires_root'),
    }
