# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What is known of an agent, by kind of evidence (docs/design/agent-configuration.md, decisions 8
and 15).

    evidence.read(agent) -> dict

Three kinds observe a fact, and each is read by its own module:

    loaded     what systemd holds for the unit now       start_record.properties(), over D-Bus
    started    what the running invocation was given     the start record (start_record.py)
    in_force   what the kernel holds for its processes   in_force.read()

The fourth kind, declared, has no value for a fact: it is the unit's files and whether systemd
has read them.

The result:

    agent, unit, at
    running         whether the unit is running; None when systemd did not answer
    invocation      the running invocation's ID, or None
    started_by      what systemd states started that invocation (ActivationDetails): {"unit", ...}, {} when
                    it names none, None when the unit is not running
    declared        {"unit", "drop_ins", "files": [{"path", "changed"}], "packaged", "read_by_systemd"}
                    read_by_systemd is systemd's NeedDaemonReload, negated. systemd also reports that a
                    reload is needed when the file of another unit changed
    facts           {name: {"loaded", "started", "in_force", "agree", "differ", ...}}, the names of FACTS

Each of loaded, started and in_force is {"value", "source", "at"}, or {"status": "not_observable"}
for a kind that cannot observe the fact, or {"status": "absent", "why"} for one that can and has
no observation. Nothing is left out and nothing is guessed.

`differ` lists the pairs of kinds that both observed the fact and do not agree, each a pair of
names. `agree` is True when at least two kinds observed it and none differs, False when a pair
differs, and None when fewer than two observed it or no comparison could be made, then
with `why`. `in_force_not_compared` is the reason on a fact that two kinds agree on and whose
value in force could not be compared. `applied` is True on a fact whose loaded value differs from the started one and is
the one in force: systemd applied the change to the running unit. A fact that differs between
loaded and in force and not between started and in force is in force as it was started.
`other_writable` and `not_as_granted` are on the fact paths.

When a fact agrees (decision 15):

    command          loaded and started: the argument lists are equal. Not in force: a process can
                     change its command line
    how              loaded and started: the mode, the triggering units and Restart= are equal
    user             loaded and started: equal. In force: each process of the unit has that user's
                     and that group's ID as all four of its IDs
    no_new_privileges   equal, and set for every process
    memory_max       equal, and the cgroup's limit is that number, as the kernel rounds it to a page
    network          the address lists are equal. In force: for each direction the filter allows
                     the loaded allow list and denies the loaded deny list, "every address"
                     included. A filter that is not understood agrees with nothing
    paths            the sandbox's path options and the bind paths are equal. In force: in the
                     processes inside the sandbox each --rw path is a writable mount, each --ro path
                     a read-only mount and each --tmp path a writable tmpfs. Other writable
                     mounts are listed as `other_writable` and not judged
    namespaces       the sandbox's options are equal. In force: the processes inside the sandbox
                     have their own namespaces of the kinds the sandbox makes
    environment, credentials   the names are equal. Not in force
    settings         the two digests of the start record are equal. Not in force

The processes inside the sandbox are those whose mount table is not PID 1's.

A user who is not root reads loaded, and in force except the namespaces and the filter. The
start record is readable by root alone: started is then absent, with that reason.

Python standard library only.
"""
import grp, ipaddress, json, os, pwd, re, time
from . import agent_config, in_force as kernel, start_record, unit_file

FACTS = ('command', 'how', 'user', 'no_new_privileges', 'memory_max', 'network', 'paths', 'namespaces', 'environment', 'credentials', 'settings')
PATH_OPTIONS = ('--ro', '--ro-try', '--rw', '--tmp', '--hide')
WITH_ARGUMENT = PATH_OPTIONS + ('--model',)
OWN = ('cgroup', 'ipc', 'mnt', 'pid', 'user', 'uts')          # the namespaces of a process inside libexec/sandbox
HOST_PIDS = ('--host-pids', '--systemd')
RUNNING = ('active', 'activating', 'reloading', 'deactivating')
RECORD = re.compile(r'\d{20}\.json\Z')
PAGE = os.sysconf('SC_PAGE_SIZE') if hasattr(os, 'sysconf') else 4096
NOT_OBSERVABLE = {'status': 'not_observable'}


def absent(why): return {'status': 'absent', 'why': why}


def observed(o): return isinstance(o, dict) and 'value' in o


def ids(user, group):
    """The numeric IDs of User= and Group= as systemd applies them -> (uid, gid). An empty User= is root; an
    empty Group= is the user's own group. None for a name this machine does not have."""
    try:
        if not user: uid, own = 0, 0
        elif user.isdigit(): uid = int(user); own = pwd.getpwuid(uid).pw_gid
        else: entry = pwd.getpwnam(user); uid, own = entry.pw_uid, entry.pw_gid
        gid = own if not group else int(group) if group.isdigit() else grp.getgrnam(group).gr_gid
    except (KeyError, ValueError): return None
    return uid, gid


def path_options(options):
    """The sandbox's options -> ([[option, path], ...] for PATH_OPTIONS, [the other options])."""
    paths, others, n = [], [], 0
    while n < len(options or ()):
        word = options[n]
        if word in WITH_ARGUMENT and n + 1 < len(options):
            (paths if word in PATH_OPTIONS else others).append([word, options[n + 1]]); n += 2
        else: others.append(word); n += 1
    return paths, others


def view(rec):
    """A record of start_record.record(), of the loaded unit or of a start -> {fact: value}."""
    paths, others = path_options(rec.get('options'))
    sandboxed = rec.get('sandboxed')
    return {
        'command': rec.get('command'),
        'how': {'mode': rec.get('mode'), 'triggered_by': sorted(rec.get('triggered_by') or ()), 'restart': rec.get('restart')},
        'user': {'user': rec.get('user'), 'group': rec.get('group')},
        'no_new_privileges': rec.get('no_new_privileges'),
        'memory_max': rec.get('memory_max'),
        'network': {'allow': sorted(rec.get('ip_address_allow') or ()), 'deny': sorted(rec.get('ip_address_deny') or ())},
        'paths': {'sandbox': paths if sandboxed else None, 'bind_paths': rec.get('bind_paths'), 'bind_read_only_paths': rec.get('bind_read_only_paths')},
        'namespaces': {'sandbox': [o for o in others if isinstance(o, str)] if sandboxed else None},
        'environment': rec.get('environment'),
        'credentials': rec.get('credentials'),
        'settings': {k: (rec.get('digests') or {}).get(k, {}).get('sha256') for k in ('settings', 'resource_control')},
    }


def start_of(unit, began, runs=start_record.RUNS):
    """The start record of the invocation that began at `began` (InactiveExitTimestampMonotonic) -> (record, path),
    or (None, why)."""
    directory = os.path.join(runs, unit)
    try: names = sorted(n for n in os.listdir(directory) if RECORD.match(n))
    except PermissionError: return None, ROOT_READS
    except OSError: return None, 'no start record was written for this unit'
    earlier = [n for n in names if int(n[:20]) <= began]
    if not earlier: return None, 'no start record was written before this invocation began'
    path = os.path.join(directory, earlier[-1])
    try:
        with open(path) as f: rec = json.load(f)
    except PermissionError: return None, ROOT_READS
    except (OSError, ValueError): return None, 'the start record could not be read'
    if not isinstance(rec, dict) or rec.get('unit') != unit: return None, 'the start record is not of this unit'
    return rec, path


def _networks(addresses, every=False):
    nets = {4: [], 6: []}
    for a in list(addresses or ()) + (['0.0.0.0/0', '::/0'] if every else []):
        n = ipaddress.ip_network(a, strict=False); nets[n.version].append(n)
    return {str(n) for v in nets.values() for n in ipaddress.collapse_addresses(v)}


def _inside(processes, machine):
    """The processes inside the sandbox: those whose mount table is not PID 1's. None when a table was not read."""
    if machine is None or any(p.get('mounts') is None for p in processes): return None
    return [p for p in processes if p['mounts'] != machine]


def _paths(granted, inside):
    """Whether the mounts of the processes inside the sandbox are as the sandbox's path options state
    -> (agree, why, detail)."""
    if granted is None: return None, 'the unit runs no sandbox, so no option states a path', {}
    if not inside: return None, 'no process inside the sandbox was read', {}
    tables = [{m['path']: m for m in p['mounts']} for p in inside]
    wrong, named = [], set()
    for option, path in granted:
        real = os.path.realpath(path); named.update((path, real))
        if option == '--hide': continue
        for table in tables:
            mount = table.get(path) or table.get(real)
            if mount is None:
                if option != '--ro-try': wrong.append([option, path, 'no mount'])
            elif option == '--rw' and not mount['writable']: wrong.append([option, path, 'read-only'])
            elif option in ('--ro', '--ro-try') and mount['writable']: wrong.append([option, path, 'writable'])
            elif option == '--tmp' and not (mount['writable'] and mount['type'] == 'tmpfs'): wrong.append([option, path, 'not a writable tmpfs'])
    writable = sorted({m['path'] for p in inside for m in p['mounts'] if m['writable']})
    detail = {'other_writable': [w for w in writable if w not in named]}
    if wrong: detail['not_as_granted'] = wrong
    return not wrong, None, detail


def judge(name, want, seen, ids=ids, inside=None):
    """Whether what a unit states (loaded, or started with) and what is in force agree for one fact
    -> (True, False or None, why when None, detail)."""
    if name == 'user':
        expected = ids(want['user'], want['group'])
        if expected is None: return None, 'this machine has no such user or group', {}
        return all(set(p['uid']) == {expected[0]} and set(p['gid']) == {expected[1]} for p in seen), None, {}
    if name == 'no_new_privileges': return all(p['no_new_privs'] is want for p in seen), None, {}
    if name == 'memory_max':
        if want == 'infinity' or seen == 'max': return want == 'infinity' and seen == 'max', None, {}
        return isinstance(want, int) and seen == want // PAGE * PAGE, None, {}
    if name == 'network':
        if not seen['understood']: return None, 'the filter is not in the form this release reads', {}
        stated = (_networks(want['allow']), _networks(want['deny']))
        if not seen['directions']: return stated == (set(), set()), None, {}
        same = set(seen['directions']) == {'egress', 'ingress'} and all(
            (_networks(d['allow'], d['allow_any']), _networks(d['deny'], d['deny_any'])) == stated for d in seen['directions'].values())
        return same, None, {}
    if name == 'paths': return _paths(want['sandbox'], inside)
    if name == 'namespaces':
        if want['sandbox'] is None: return None, 'the unit runs no sandbox, so no option states a namespace', {}
        if not seen: return None, 'no process inside the sandbox was read', {}
        own = sorted(o for o in OWN if o != 'pid' or not any(h in want['sandbox'] for h in HOST_PIDS))
        return all(p['own'] == own for p in seen), None, {}
    raise KeyError(name)


def read(agent, kinds=('loaded', 'started', 'in_force'), units=None, ask=None, runs=start_record.RUNS, in_force=None, ids=ids, machine=None, now=None):
    """What is known of an agent. kinds: which of loaded, started and in_force to read; a kind left out is
    absent with the reason "not read". ask, runs, in_force, ids and machine are a test's: systemd's answers, the
    directory of the start records, in_force.read, the IDs of a user, and PID 1's mounts."""
    unit, at = agent_config.unit_of(agent), (now or time.time)()
    asking = ask or start_record.ask
    if ask is None and not agent_config.asks_systemd(units): found = None
    else: found = start_record.properties(unit, asking)
    file = unit_file.find(agent, units)
    files = [f for f in [file, *unit_file.dropins(agent, units)] if f]
    def changed(path):
        try: return os.stat(path).st_mtime
        except OSError: return None
    result = {'agent': agent, 'unit': unit, 'at': at, 'running': None, 'invocation': None, 'started_by': None,
              'declared': {'unit': file, 'drop_ins': files[1:], 'files': [{'path': f, 'changed': changed(f)} for f in files],
                           'packaged': unit_file.packaged(agent, units), 'read_by_systemd': None}}
    value = lambda name, default=None: start_record._value(found or {}, name, default)
    loaded_view, why_loaded = None, 'not read'
    if found is None: why_loaded = 'systemd did not answer'
    elif value('LoadState') != 'loaded': why_loaded = f'systemd has no such unit loaded ({value("LoadState")})'
    else:
        result['running'] = value('ActiveState') in RUNNING
        reload = value('NeedDaemonReload')
        result['declared']['read_by_systemd'] = None if reload is None else not reload
        if result['running']:
            result['invocation'] = bytes(value('InvocationID', ())).hex() or None
            details = value('ActivationDetails')
            result['started_by'] = {('unit' if k == 'trigger_unit' else k): v for k, v in details} if isinstance(details, list) else {}
        if 'loaded' in kinds:
            marked = start_record.constant(unit, asking)
            if marked is None: why_loaded = 'systemd did not state which properties are constant'
            else: loaded_view = view(start_record.record(unit, found, marked, 0, at))
    started_view, started_at, started_source, why_started = None, None, None, 'not read'
    if 'started' in kinds:
        if found is None: why_started = 'systemd did not answer'
        elif not result['running']: why_started = 'not running'
        else:
            rec, path = start_of(unit, value('InactiveExitTimestampMonotonic', 0), runs)
            if rec is None:
                why_started = path
                if path.startswith('no start record') and not any(str(w).startswith('nobby-start-record@') for w in value('Wants', ())):
                    why_started = 'the unit does not name nobby-start-record@.service: no start record is written for it'
            else: started_view, started_at, started_source = view(rec), (rec.get('at') or {}).get('realtime'), path
    force, why_force = None, 'not read'
    if 'in_force' in kinds:
        if found is None: why_force = 'systemd did not answer'
        elif not result['running']: why_force = 'not running'
        else:
            force = (in_force or kernel.read)(unit)
            if not force.get('running'): force, why_force = None, force.get('why') or 'not running'
    if force is not None and machine is None:
        first = kernel.process(1)
        machine = first['mounts'] if first else None
    processes = force['processes'] if force else None
    inside = _inside(processes, machine) if force else None

    facts = {}
    for name in FACTS:
        fact = {'loaded': {'value': loaded_view[name], 'source': 'systemd', 'at': at} if loaded_view else absent(why_loaded),
                'started': {'value': started_view[name], 'source': started_source, 'at': started_at} if started_view else absent(why_started),
                'in_force': NOT_OBSERVABLE if name in ('command', 'how', 'environment', 'credentials', 'settings') else absent(why_force)}
        if force is not None and fact['in_force'] is not NOT_OBSERVABLE:
            seen, why_not, source = None, 'no process of the unit was read', 'kernel: /proc and the cgroup of the unit'
            if name == 'user': seen = [{'pid': p['pid'], 'uid': p['uid'], 'gid': p['gid']} for p in processes if p['uid'] and p['gid']] or None
            elif name == 'no_new_privileges': seen = [{'pid': p['pid'], 'no_new_privs': p['no_new_privs']} for p in processes if p['no_new_privs'] is not None] or None
            elif name == 'memory_max': seen, why_not = force.get('memory_max'), 'the limit of the cgroup was not read'
            elif name == 'network':
                net = force.get('network') or absent('not read')
                if net.get('status') != 'read': why_not = net.get('why') or 'not read'
                else:
                    filters = [p for p in net['programs'] if 'direction' in p]
                    seen = {'directions': {p['direction']: {k: p[k] for k in ('allow', 'deny', 'allow_any', 'deny_any')} for p in filters},
                            'understood': all(p['understood'] for p in filters), 'other_programs': [p['name'] for p in net['programs'] if 'direction' not in p]}
                    source = 'kernel: the programs attached to the cgroup of the unit, read with bpftool'
            elif name == 'paths':
                if inside is None: why_not = 'the mounts of a process were not read'
                else: seen = {'processes_inside_the_sandbox': len(inside), 'writable': sorted({m['path'] for p in (inside or processes) for m in p['mounts'] if m['writable']})}
            elif name == 'namespaces':
                if inside is None: why_not = 'the mounts of a process were not read'
                elif any(None in p['namespaces'].values() for p in (inside or processes)): why_not = 'only root reads the namespaces of a process'
                else: seen = [{'pid': p['pid'], 'own': sorted(k for k, v in p['namespaces'].items() if v == 'own')} for p in inside]
            fact['in_force'] = absent(why_not) if seen is None else {'value': seen, 'source': source, 'at': force['at']}
        differ, compared, why = [], 0, None
        if observed(fact['loaded']) and observed(fact['started']):
            compared += 1
            if fact['loaded']['value'] != fact['started']['value']: differ.append(['loaded', 'started'])
        for kind in ('loaded', 'started'):
            if not (observed(fact[kind]) and observed(fact['in_force'])): continue
            same, reason, detail = judge(name, fact[kind]['value'], fact['in_force']['value'], ids, inside)
            if kind == 'loaded': fact.update(detail)
            if same is None: why = why or reason
            else: compared += 1
            if same is False: differ.append([kind, 'in_force'])
        fact['differ'] = differ
        fact['agree'] = False if differ else True if compared else None
        if fact['agree'] is None: fact['why'] = why or 'fewer than two kinds observed it'
        elif why: fact['in_force_not_compared'] = why
        if differ == [['loaded', 'started'], ['started', 'in_force']]: fact['applied'] = True
        facts[name] = fact
    result['facts'] = facts
    return result


def differing(result):
    """The names of the facts of a result that do not agree."""
    return [name for name in FACTS if result['facts'][name]['agree'] is False]


# What the commands print (nobby show, nobby list, nobby check). Each sentence states what was compared and, where
# a command resolves it, that command. None is a refusal (decision 3).

LABELS = {'command': 'command', 'how': 'how it runs', 'user': 'user', 'no_new_privileges': 'privileges', 'memory_max': 'memory', 'network': 'network',
          'paths': 'paths', 'namespaces': 'namespaces', 'environment': 'variables', 'credentials': 'secrets', 'settings': 'settings'}
ROOT_READS = 'only root reads the start record'
NOT_READ_BY_SYSTEMD = ('systemd reports unit files it has not read, so what it has loaded may be of earlier files. '
                       'To read them:  sudo systemctl daemon-reload')
SHOWN = 100                        # the characters printed of one value


def _size(n):
    if n in ('infinity', 'max'): return 'no limit'
    if not isinstance(n, int): return str(n)
    for unit, by in (('G', 2**30), ('M', 2**20), ('K', 2**10)):
        if n >= by and n % by == 0: return f'{n // by}{unit}'
    return f'{n} bytes'


def _short(text):
    text = ''.join(c if c.isprintable() else '?' for c in str(text))
    return text if len(text) <= SHOWN else text[:SHOWN - 3] + '...'


def stated(name, value):
    """A value of loaded or started with, as one phrase."""
    if value is None: return 'not set'
    if name == 'command':                                      # the agent's own command: what follows `--` of the sandbox. Its options are the facts paths and namespaces
        own = [argv[argv.index('--') + 1:] if argv and os.path.basename(argv[0]) == 'sandbox' and '--' in argv else argv for argv in value]
        return _short('; '.join(' '.join(argv) for argv in own) or 'no command')
    if name == 'how': return _short(f'{value["mode"]}, started by {", ".join(value["triggered_by"]) or "no unit"}, Restart={value["restart"]}')
    if name == 'user': return _short(f'{value["user"] or "root"}' + (f', group {value["group"]}' if value['group'] else ''))
    if name == 'no_new_privileges': return 'set' if value else 'not set'
    if name == 'memory_max': return _size(value)
    if name == 'network':
        if not value['allow'] and not value['deny']: return 'no filter'
        every = {'0.0.0.0/0', '::/0'} <= set(value['deny'])
        denied = 'every other address' if every else ', '.join(value['deny']) or 'none'
        return _short(f'allows {", ".join(value["allow"]) or "none"}; denies {denied}')
    if name == 'paths': return _short(' '.join(f'{o} {p}' for o, p in value['sandbox']) if value['sandbox'] is not None else 'no sandbox')
    if name == 'namespaces': return _short(' '.join(value['sandbox']) or 'the sandbox, with no option') if value['sandbox'] is not None else 'no sandbox'
    if name == 'environment': return _short(', '.join([*value['names'], *value['files'], *value['passed']]) or 'none')
    if name == 'credentials': return _short(', '.join(value) or 'none')
    if name == 'settings': return 'not listed here'
    return _short(value)


def in_force_stated(name, value, fact=None):
    """A value in force, as one phrase."""
    if name == 'user':
        return _short('user ID ' + ', '.join(sorted({str(u) for p in value for u in p['uid']})) + ', group ID ' + ', '.join(sorted({str(g) for p in value for g in p['gid']})))
    if name == 'no_new_privileges': return 'set for every process' if all(p['no_new_privs'] for p in value) else 'not set for ' + ', '.join(f'process {p["pid"]}' for p in value if not p['no_new_privs'])
    if name == 'memory_max': return _size(value)
    if name == 'network':
        if not value['understood']: return 'a filter that is not in the form this release reads'
        if not value['directions']: return 'no filter'
        one = lambda v: f'allows {", ".join(v["allow"]) or ("every address" if v["allow_any"] else "none")}; denies {"every other address" if v["deny_any"] else ", ".join(v["deny"]) or "none"}'
        each = {d: one(v) for d, v in sorted(value['directions'].items())}
        return _short(next(iter(each.values())) if len(set(each.values())) == 1 and len(each) == 2 else '; '.join(f'{d}: {said_}' for d, said_ in each.items()))
    if name == 'paths':
        wrong = (fact or {}).get('not_as_granted')
        return _short('; '.join(f'{o} {p}: {how}' for o, p, how in wrong)) if wrong else f'{len(value["writable"])} writable mounts'
    if name == 'namespaces': return _short('; '.join(f'process {p["pid"]} has its own {", ".join(p["own"]) or "none"}' for p in value) or 'no process inside a sandbox')
    return _short(value)


def _names(value):
    return set(value) if isinstance(value, list) else {*value['names'], *value['files'], *value['passed']}


def sentence(name, fact):
    """What is stated of one fact that does not agree. The command that makes a running agent use what is loaded is
    in the summary, once."""
    differ = [tuple(pair) for pair in fact['differ']]
    earlier = 'the running agent has the earlier one'
    loaded = stated(name, fact['loaded']['value']) if observed(fact['loaded']) else None
    started = stated(name, fact['started']['value']) if observed(fact['started']) else None
    force = in_force_stated(name, fact['in_force']['value'], fact) if observed(fact['in_force']) else None
    if ('loaded', 'started') in differ:
        if name == 'settings':
            if fact['loaded']['value']['settings'] == fact['started']['value']['settings']:
                return 'a resource control setting that is not listed here differs from this start. systemd applies such a setting to the running unit'
            return f'a setting that is not listed here, the value of a variable or the source of a credential differs from this start: {earlier}'
        if name in ('environment', 'credentials'):
            now, then = _names(fact['loaded']['value']), _names(fact['started']['value'])
            changed = '; '.join(f'{what} {", ".join(sorted(those))}' for what, those in (('added', now - then), ('removed', then - now)) if those)
            return _short(f'differs from this start: {changed}') + f': {earlier}'
        was = f'was {started}' if started != loaded else 'in a part that is not printed here: nobby show AGENT --json'
        if fact.get('applied'): return f'changed since this start ({was}) and in force'
        if differ == [('loaded', 'started')]: return f'differs from this start ({was}): {earlier}'
        if differ == [('loaded', 'started'), ('loaded', 'in_force')]: return f'differs from this start ({was}) and from what is in force ({force}): {earlier}'
        return f'loaded, started with ({started}) and in force ({force}) differ'
    return f'what is in force is not what the unit states: {force}'


def said(result):
    """What is stated of the evidence of one agent -> [(key, label, value, sentence or None)]: one entry for each
    fact that does not agree, one for unit files systemd has not read, and the last one a summary with the key
    `summary`. Empty when systemd gave no answer about the unit."""
    facts, unit = result['facts'], result['unit']
    if not any(observed(f['loaded']) for f in facts.values()): return []
    out = []
    for name in FACTS:
        fact = facts[name]
        if fact['agree'] is False: out.append((name, LABELS[name], stated(name, fact['loaded']['value']) if observed(fact['loaded']) else '', sentence(name, fact)))
    if result['declared']['read_by_systemd'] is False: out.append(('unit_files', 'unit files', NOT_READ_BY_SYSTEMD, None))
    agree = [n for n in FACTS if facts[n]['agree'] is True]
    names = {'loaded': 'loaded', 'started': 'started with', 'in_force': 'in force'}
    kinds = [names[k] for k in names if any(observed(f[k]) for f in facts.values())]
    if not result['running']: text = 'the agent is not running, so there is nothing it started with and nothing in force'
    elif len(agree) == len(FACTS): text = f'{len(FACTS)} facts: {", ".join(kinds[:-1])} and {kinds[-1]} agree'
    else:
        differ, rest = differing(result), [n for n in FACTS if facts[n]['agree'] is None]
        parts = [f'{len(agree)} of {len(FACTS)} facts agree']
        if differ: parts.append(f'{len(differ)} {"do" if len(differ) > 1 else "does"} not')
        text = ', '.join(parts)
        if any(['loaded', 'started'] in facts[n]['differ'] and not facts[n].get('applied') for n in differ if n != 'settings' or facts[n]['loaded']['value']['settings'] != facts[n]['started']['value']['settings']):
            text += f'. To make the running agent use what is loaded:  sudo systemctl restart {unit}'
        if rest:
            why = sorted({f[k]['why'] for f in facts.values() for k in ('started', 'in_force') if f[k].get('status') == 'absent'})
            text += f'. {len(rest)} could not be compared' + (': ' + '; '.join(why) if why else '')
    out.append(('summary', 'evidence', text, None))
    return out


def lines(result):
    """What nobby show AGENT prints of the evidence -> text lines: the value on one line and the sentence under it."""
    out = []
    for _, label, value, text in said(result):
        out.append(f'{label:<11}{value}'.rstrip())
        if text: out.append(f'{"":<11}{text}')
    return out


def summary(result):
    """The keys of one agent in nobby list --json: the names of the facts that differ, how many were compared,
    why none was when the agent runs and none was, and whether systemd has read the unit's files."""
    compared = len([n for n in FACTS if result['facts'][n]['agree'] is not None])
    why = result['facts'][FACTS[0]]['started'].get('why') if result['running'] and not compared else None
    return {'differ': differing(result), 'compared': compared, 'not_compared': why, 'files_read_by_systemd': result['declared']['read_by_systemd']}


def check(out, names, units=None):
    """nobby check: for each agent, the notes of agent_config.notes(), an agent of which systemd gave no answer, and
    each fact that does not agree, with every kind read -> 0. Every line is a note or ok; none counts in the exit
    status (decision 3)."""
    def say(kind, text): print(f'{kind:<6} {text}', file=out)
    noted, absent_kinds = False, set()
    for n in names:
        c = agent_config.read(n, units)
        if c.loaded is None: say('note', f'{n}: systemd gave no answer about {c.unit}, so how the agent runs is not known'); noted = True; continue
        if c.loaded is False: say('note', f'{n}: systemd has not loaded {c.unit} ({c.state}), so how the agent runs is not known'); noted = True; continue
        if c.mode is None: say('note', f'{n}: systemd did not give the commands of {c.unit}, so how the agent runs is not known'); noted = True
        for _, text in agent_config.notes(c): say('note', f'{n}: {text}'); noted = True
        found = globals()['read'](n, units=units)             # as it is when check() is called
        for key, label, value, text in said(found)[:-1]: say('note', f'{n}: {label}: ' + (f'{value}: {text}' if text else value)); noted = True
        if found['running']:
            absent_kinds.update(f[k]['why'] for f in found['facts'].values() for k in ('started', 'in_force') if f[k].get('status') == 'absent')
    for why in sorted(absent_kinds): say('note', f'not compared for at least one running agent: {why}'); noted = True
    if not noted: say('ok', 'for every agent what systemd has loaded, what it started with and what is in force agree, and each runs the sandbox')
    return 0


def document(result, when, plain):
    """The sections `facts` and `declared` of nobby show AGENT --json -> (facts, declared), as keys for
    json_document.ok(). `said` of facts is what nobby show AGENT prints of the evidence, [{key, text}]. when: json_document.when. plain: json_document.plain, applied to the path of a mount,
    which a process of the agent can make."""
    def kind(o):
        if not observed(o): return dict(o)
        return {'value': o['value'], 'source': o['source'], 'at': when(o['at'])}
    facts = {}
    for name in FACTS:
        fact = dict(result['facts'][name])
        for k in ('loaded', 'started', 'in_force'): fact[k] = kind(fact[k])
        if name == 'paths':
            if observed(fact['in_force']): fact['in_force']['value'] = dict(fact['in_force']['value'], writable=[plain(p) for p in fact['in_force']['value']['writable']])
            if 'other_writable' in fact: fact['other_writable'] = [plain(p) for p in fact['other_writable']]
        facts[name] = fact
    declared = dict(result['declared'], files=[{'path': f['path'], 'changed': when(f['changed'])} for f in result['declared']['files']])
    stated_ = [{'key': key, 'text': f'{label}: {value}' + (f'. {text}' if text else '')} for key, label, value, text in said(result)]
    return dict(running=result['running'], invocation=result['invocation'], started_by=result['started_by'], facts=facts, said=stated_), declared
