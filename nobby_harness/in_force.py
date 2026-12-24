# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What is in force for a running agent unit: what the kernel holds for the unit's processes
and its cgroup, read from outside the agent (docs/design/agent-configuration.md, decisions 7
and 11).

    in_force.read(unit) -> dict

Sources:
    systemctl show UNIT                 ActiveState and ControlGroup: whether the unit runs, and where its cgroup is
    CGROUP/cgroup.procs                 the unit's processes, those of the cgroups under it included
    /proc/PID/status                    the name, the user and group IDs, NoNewPrivs and Seccomp of each process
    /proc/PID/ns/*                      whether each namespace of a process is that of PID 1
    /proc/PID/mountinfo                 the mounts a process sees, each writable or read-only
    CGROUP/memory.max, pids.max         the limits of the unit's cgroup
    /usr/sbin/bpftool -j                the programs attached to the unit's cgroup, and for an address filter of
                                        systemd (sd_fw_egress, sd_fw_ingress) the addresses in its maps and the
                                        verdict of each. Root only

Nothing here asks the agent, and nothing is read that a process of the agent can set: not its
command line and not its environment. No probe is started inside the agent.

The result:

    unit, at            the unit and the time of day of the read
    running             True, False, or None when systemd did not answer; with `why` when not True
    cgroup              the cgroup's path under /sys/fs/cgroup
    processes           one for each process: pid, name, uid and gid ([real, effective, saved, filesystem]),
                        no_new_privs, seccomp (0, 1 or 2), namespaces ({kind: "own" | "machine" | None}), and
                        mounts ([{"path", "writable", "type"}] or None). None: this user may not read it
    memory_max, pids_max   a number, "max", or None when the file was not read
    network             {"status": "read", "programs": [...]}, or {"status": "absent", "why"}

A program of network.programs has `attach`, `name` and `id`. For an address filter of systemd
it also has:

    direction           "egress" or "ingress"
    allow, deny         the addresses of its maps with that verdict, "ADDRESS/N"
    allow_any, deny_any whether the program allows or denies every address, without a map
    understood          True when the program has the form this module reads: its name, and the
                        one comparison that drops a packet that is denied and not allowed

systemd keeps the verdict of an address in the value of its map entry: 1 allowed, 2 denied
(src/core/bpf-firewall.c). `IPAddressDeny=any` is not a map: the program sets the denied bit
for every packet, an instruction `w8 |= 2` that no lookup precedes. A packet is dropped when
it is denied and not allowed. When a program does not have that form, `understood` is False,
allow_any and deny_any are None, and nothing is concluded from it.

A process that ends during the read is left out. Python standard library only.
"""
import ipaddress, json, os, re, time
from . import agent_config

BPFTOOL = '/usr/sbin/bpftool'
TIMEOUT = 5
CGROUPS, PROC = '/sys/fs/cgroup', '/proc'
NAMESPACES = ('cgroup', 'ipc', 'mnt', 'net', 'pid', 'time', 'user', 'uts')
FILTERS = {'cgroup_inet_egress': 'egress', 'cgroup_inet_ingress': 'ingress'}
FILTER_NAMES = ('sd_fw_egress', 'sd_fw_ingress')
ALLOWED, DENIED = 1, 2
SETS_VERDICT = re.compile(r'\(44\) w8 \|= (\d+)\Z')
AFTER_LOOKUP = re.compile(r'\(15\) if r0 == 0x0 goto pc\+1\Z')
DECIDES = re.compile(r'\(55\) if r8 != 0x2 goto pc\+1\Z')
WRITES_VERDICT = re.compile(r'\b[rw]8 (?:[-+|&^*/%]|<<|>>|s>>)?= ')


def _text(path):
    try:
        with open(path, errors='replace') as f: return f.read()
    except OSError: return None


def _limit(path):
    text = (_text(path) or '').strip()
    return 'max' if text == 'max' else int(text) if text.isdigit() else None


def pids(cgroup):
    """The PIDs in cgroup.procs of a cgroup directory and of every cgroup under it, in order, each once."""
    found = []
    for directory, names, files in os.walk(cgroup):
        names.sort()
        for word in (_text(os.path.join(directory, 'cgroup.procs')) or '').split():
            if word.isdigit() and int(word) not in found: found.append(int(word))
    return sorted(found)


def _unescape(word):
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), word)


def mounts(text):
    """/proc/PID/mountinfo -> [{"path", "writable", "type"}], in the file's order. A mount is writable when neither
    the mount nor its file system is read-only."""
    out = []
    for line in text.splitlines():
        before, sep, after = line.partition(' - ')
        words, rest = before.split(), after.split()
        if not sep or len(words) < 6 or len(rest) < 3: continue
        read_only = 'ro' in words[5].split(',') or 'ro' in rest[2].split(',')
        out.append({'path': _unescape(words[4]), 'writable': not read_only, 'type': rest[0]})
    return out


def process(pid, proc=PROC):
    """One process -> dict, or None when it has ended."""
    status = _text(os.path.join(proc, str(pid), 'status'))
    if status is None: return None
    fields = dict(line.split(':', 1) for line in status.splitlines() if ':' in line)
    def numbers(key):
        words = fields.get(key, '').split()
        return [int(w) for w in words] if words and all(w.isdigit() for w in words) else None
    def number(key):
        word = fields.get(key, '').strip()
        return int(word) if word.isdigit() else None
    spaces = {}
    for kind in NAMESPACES:
        try: own, machine = os.readlink(os.path.join(proc, str(pid), 'ns', kind)), os.readlink(os.path.join(proc, '1', 'ns', kind))
        except OSError: spaces[kind] = None
        else: spaces[kind] = 'machine' if own == machine else 'own'
    table = _text(os.path.join(proc, str(pid), 'mountinfo'))
    new = number('NoNewPrivs')
    return {'pid': pid, 'name': fields.get('Name', '').strip() or None, 'uid': numbers('Uid'), 'gid': numbers('Gid'),
            'no_new_privs': None if new is None else new == 1, 'seccomp': number('Seccomp'),
            'namespaces': spaces, 'mounts': None if table is None else mounts(table)}


def _tool(*arguments):
    """One call of bpftool -j -> the parsed answer; [] for an answer with no text; None when it failed."""
    out = agent_config._run([BPFTOOL, '-j', *arguments], TIMEOUT)
    if out is None: return None
    if not out.strip(): return []
    try: return json.loads(out)
    except ValueError: return None


def address(key):
    """The key of an entry of a filter's map, bytes as bpftool prints them -> "ADDRESS/N". None when it is not one."""
    try:
        raw = bytes(int(b, 16) if isinstance(b, str) else int(b) for b in key)
        if len(raw) not in (8, 20): return None
        return f'{ipaddress.ip_address(raw[4:])}/{int.from_bytes(raw[:4], "little")}'
    except (ValueError, TypeError): return None


def verdicts(instructions):
    """The instructions of a filter of systemd, as `bpftool prog dump xlated` gives them -> (allow_any, deny_any,
    understood). understood: the program decides by the one comparison this module knows, and every instruction
    that writes the verdict is the setting of one bit."""
    lines = [str(i.get('disasm', '')).strip() for i in instructions if isinstance(i, dict)] if isinstance(instructions, list) else []
    any_bits, decides, known = set(), 0, True
    for n, line in enumerate(lines):
        sets = SETS_VERDICT.match(line)
        if sets:
            if int(sets.group(1)) not in (ALLOWED, DENIED): known = False
            elif not (n and AFTER_LOOKUP.match(lines[n - 1])): any_bits.add(int(sets.group(1)))
        elif DECIDES.match(line): decides += 1
        elif WRITES_VERDICT.search(line) and line != '(b4) w8 = 0': known = False
    if decides != 1 or not known: return None, None, False
    return ALLOWED in any_bits, DENIED in any_bits, True


def network(cgroup, tool=_tool, euid=None, installed=None):
    """The programs attached to a cgroup directory."""
    if not (os.path.exists(BPFTOOL) if installed is None else installed): return {'status': 'absent', 'why': 'bpftool is not installed'}
    if (os.geteuid() if euid is None else euid) != 0: return {'status': 'absent', 'why': 'only root reads the programs of a cgroup'}
    attached = tool('cgroup', 'show', cgroup)
    if not isinstance(attached, list): return {'status': 'absent', 'why': 'bpftool did not answer'}
    programs = []
    for entry in attached:
        if not isinstance(entry, dict): continue
        program = {'attach': entry.get('attach_type'), 'name': entry.get('name'), 'id': entry.get('id')}
        if program['attach'] in FILTERS and program['name'] in FILTER_NAMES:
            program.update(direction=FILTERS[program['attach']], allow=[], deny=[], allow_any=None, deny_any=None, understood=False)
            shown = tool('prog', 'show', 'id', str(program['id']))
            code = tool('prog', 'dump', 'xlated', 'id', str(program['id']))
            if isinstance(shown, dict) and code is not None:
                complete = True
                for map_id in shown.get('map_ids', ()):
                    about = tool('map', 'show', 'id', str(map_id))
                    if not isinstance(about, dict): complete = False; continue
                    if about.get('type') != 'lpm_trie': continue
                    entries = tool('map', 'dump', 'id', str(map_id))
                    if not isinstance(entries, list): complete = False; continue
                    for item in entries:
                        where, value = address(item.get('key', ())), item.get('value') or [None]
                        try: verdict = int(value[0], 16) if isinstance(value[0], str) else int(value[0])
                        except (ValueError, TypeError): verdict = None
                        if where is None or verdict not in (ALLOWED, DENIED): complete = False
                        else: program['allow' if verdict == ALLOWED else 'deny'].append(where)
                allow_any, deny_any, understood = verdicts(code)
                if understood and complete: program.update(allow_any=allow_any, deny_any=deny_any, understood=True)
                program['allow'].sort(); program['deny'].sort()
        programs.append(program)
    return {'status': 'read', 'programs': programs}


def read(unit, show=None, proc=PROC, cgroups=CGROUPS, network=network):
    """What is in force for a unit. show: agent_config.show, or a test's."""
    shown = (show or agent_config.show)(unit, ('ActiveState', 'ControlGroup'))
    result = {'unit': unit, 'at': time.time()}
    if shown is None: return dict(result, running=None, why='systemd did not answer')
    group = shown.get('ControlGroup', '')
    if shown.get('ActiveState') not in ('active', 'activating', 'reloading', 'deactivating') or not group.startswith('/'):
        return dict(result, running=False, why='not running')
    directory = os.path.join(cgroups, group.lstrip('/'))
    if not os.path.isdir(directory): return dict(result, running=False, why='not running')
    found = [p for p in (process(pid, proc) for pid in pids(directory)) if p is not None]
    return dict(result, running=True, cgroup=group, processes=found,
                memory_max=_limit(os.path.join(directory, 'memory.max')), pids_max=_limit(os.path.join(directory, 'pids.max')),
                network=network(directory))
