# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What is in force for a running unit (nobby_harness/in_force.py, docs/design/agent-configuration.md).
/proc and the cgroup tree are directories the test writes, systemd's answer is given by the test, and bpftool is a
function that returns answers copied from bpftool 7.7.0 on Ubuntu 26.04.1 for units with these settings (the
instructions, the map entries and the empty answer for a cgroup with no program). So these prove what the module
reads from those files and answers and what it concludes. They do not prove what the kernel writes there or
what bpftool prints for another filter: "Test coverage" of the design note has the runs on both test targets."""
import json, os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import in_force as inf

UNIT = 'agent-mail.service'
HEAD = ['(bf) r6 = r1', '(69) r7 = *(u16 *)(r6 +180)', '(b4) w8 = 0']
TAIL = ['(b7) r0 = 1', '(55) if r8 != 0x2 goto pc+1', '(b7) r0 = 0', '(95) exit']


def lookup(map_id, bit, v6=False):
    return [f'(55) if r7 != {"0xdd86" if v6 else "0x8"} goto pc+14', '(bf) r1 = r6', '(b4) w2 = 16', '(bf) r3 = r10', '(07) r3 += -4', '(b4) w4 = 4',
            '(85) call bpf_skb_load_bytes#14390320', f'(18) r1 = map[id:{map_id}]', '(bf) r2 = r10', '(07) r2 += -8', '(62) *(u32 *)(r2 +0) = 32',
            '(85) call trie_lookup_elem#436000', '(15) if r0 == 0x0 goto pc+1', f'(44) w8 |= {bit}']


def code(*lines): return [{'disasm': l} for l in [*HEAD, *lines, *TAIL]]


def entry(prefix, octets, verdict):
    return {'key': [f'0x{b:02x}' for b in [prefix, 0, 0, 0, *octets]], 'value': [f'0x{verdict:02x}'] + ['0x00'] * 7}


V4 = [entry(8, [127, 0, 0, 0], 1), entry(24, [192, 0, 2, 0], 1)]
V6 = [entry(128, [0] * 15 + [1], 1), entry(32, [0x20, 0x01, 0x0d, 0xb8] + [0] * 12, 1)]
ATTACHED = [{'id': 103, 'attach_type': 'cgroup_inet_ingress', 'attach_flags': 'multi', 'name': 'sd_fw_ingress'},
            {'id': 102, 'attach_type': 'cgroup_inet_egress', 'attach_flags': 'multi', 'name': 'sd_fw_egress'}]


def bpftool(attached=ATTACHED, programs=None, maps=None, asked=None):
    """A tool() that answers as bpftool does. programs: {id: (map_ids, instructions)}; maps: {id: (type, entries)}."""
    allow = code(*lookup(39, 1), *lookup(40, 1, True), '(44) w8 |= 2')
    programs = {102: ([39, 40], allow), 103: ([39, 40], allow)} if programs is None else programs
    maps = {39: ('lpm_trie', V4), 40: ('lpm_trie', V6)} if maps is None else maps
    def tool(*a):
        if asked is not None: asked.append(a)
        if a[:2] == ('cgroup', 'show'): return attached
        if a[:3] == ('prog', 'show', 'id'): return None if int(a[3]) not in programs else {'id': int(a[3]), 'map_ids': programs[int(a[3])][0]} if programs[int(a[3])][0] else {'id': int(a[3])}
        if a[:4] == ('prog', 'dump', 'xlated', 'id'): return None if int(a[4]) not in programs else programs[int(a[4])][1]
        if a[:3] == ('map', 'show', 'id'): return None if int(a[3]) not in maps else {'id': int(a[3]), 'type': maps[int(a[3])][0]}
        if a[:3] == ('map', 'dump', 'id'): return None if int(a[3]) not in maps else maps[int(a[3])][1]
        raise AssertionError(a)
    return tool


def net(**given):
    asked = []
    return inf.network('/sys/fs/cgroup/system.slice/' + UNIT, tool=bpftool(asked=asked, **given), euid=0, installed=True), asked


class TheFilter(unittest.TestCase):
    def test_an_allowlist_with_everything_else_denied(self):
        got, asked = net()
        self.assertEqual(got['status'], 'read'); self.assertEqual([p['direction'] for p in got['programs']], ['ingress', 'egress'])
        for p in got['programs']:
            self.assertEqual(p['allow'], ['127.0.0.0/8', '192.0.2.0/24', '2001:db8::/32', '::1/128']); self.assertEqual(p['deny'], [])
            self.assertEqual((p['allow_any'], p['deny_any'], p['understood']), (False, True, True))
        self.assertEqual(asked[0], ('cgroup', 'show', '/sys/fs/cgroup/system.slice/' + UNIT))
        self.assertIn(('prog', 'dump', 'xlated', 'id', '102'), asked); self.assertIn(('map', 'dump', 'id', '40'), asked)

    def test_every_address_denied_with_no_map(self):
        got, _ = net(programs={102: ([], code('(44) w8 |= 2')), 103: ([], code('(44) w8 |= 2'))}, maps={})
        for p in got['programs']: self.assertEqual((p['allow'], p['deny'], p['allow_any'], p['deny_any'], p['understood']), ([], [], False, True, True))

    def test_a_denylist_with_everything_else_allowed(self):
        deny = code(*lookup(41, 2), *lookup(42, 2, True))
        got, _ = net(programs={102: ([41, 42], deny), 103: ([41, 42], deny)},
                     maps={41: ('lpm_trie', [entry(8, [10, 0, 0, 0], 2)]), 42: ('lpm_trie', [entry(8, [0xfd] + [0] * 15, 2)])})
        for p in got['programs']: self.assertEqual((p['allow'], p['deny'], p['allow_any'], p['deny_any'], p['understood']), ([], ['10.0.0.0/8', 'fd00::/8'], False, False, True))

    def test_a_map_that_counts_packets_is_not_a_list_of_addresses(self):
        counting = code(*lookup(43, 1), '(44) w8 |= 2', '(18) r1 = map[id:45]', '(85) call array_map_lookup_elem#1')
        got, asked = net(programs={102: ([43, 45], counting), 103: ([43, 45], counting)},
                         maps={43: ('lpm_trie', [entry(8, [127, 0, 0, 0], 1)]), 45: ('array', [{'key': ['0x00'] * 4, 'value': ['0x00'] * 8}])})
        self.assertEqual(got['programs'][1]['allow'], ['127.0.0.0/8']); self.assertTrue(got['programs'][1]['understood'])
        self.assertNotIn(('map', 'dump', 'id', '45'), asked)

    def test_a_cgroup_with_no_program(self):
        self.assertEqual(net(attached=[])[0], {'status': 'read', 'programs': []})

    def test_a_program_that_is_not_systemds_address_filter_is_named_and_not_read(self):
        got, asked = net(attached=[{'id': 9, 'attach_type': 'cgroup_device', 'name': 'sd_devices'}, {'id': 10, 'attach_type': 'cgroup_inet_egress', 'name': 'other'}])
        self.assertEqual(got['programs'], [{'attach': 'cgroup_device', 'name': 'sd_devices', 'id': 9}, {'attach': 'cgroup_inet_egress', 'name': 'other', 'id': 10}])
        self.assertEqual(len(asked), 1)

    def test_a_program_of_another_form_is_not_understood_and_nothing_is_concluded(self):
        for lines in (code(*lookup(39, 1))[:-4],                                             # no comparison that decides
                      code(*lookup(39, 1), '(44) w8 |= 4'),                                  # a bit that is neither verdict
                      code(*lookup(39, 1), '(b4) w8 = 2'),                                   # the verdict written another way
                      code(*lookup(39, 1), '(bc) w8 = w1'), code('(4c) w8 |= w2'),
                      [*code('(44) w8 |= 2'), {'disasm': '(55) if r8 != 0x2 goto pc+1'}],    # two comparisons
                      [], 'text', None):
            got, _ = net(programs={102: ([39], lines), 103: ([39], lines)}, maps={39: ('lpm_trie', V4)})
            for p in got['programs']: self.assertEqual((p['allow_any'], p['deny_any'], p['understood']), (None, None, False), lines)

    def test_an_answer_bpftool_did_not_give_or_an_entry_that_is_not_an_address_leaves_the_program_not_understood(self):
        base = dict(programs={102: ([39], code(*lookup(39, 1), '(44) w8 |= 2')), 103: ([39], code(*lookup(39, 1), '(44) w8 |= 2'))})
        for maps in ({}, {39: ('lpm_trie', None)}, {39: ('lpm_trie', [{'key': ['0x08'], 'value': ['0x01']}])}, {39: ('lpm_trie', [entry(8, [10, 0, 0, 0], 3)])}):
            got, _ = net(maps=maps, **base)
            self.assertEqual([p['understood'] for p in got['programs']], [False, False], maps); self.assertIsNone(got['programs'][0]['deny_any'])
        got, _ = net(programs={})                                                              # the program was replaced during the read
        self.assertEqual([p['understood'] for p in got['programs']], [False, False])

    def test_without_bpftool_as_a_user_who_is_not_root_and_when_it_fails(self):
        cg = '/sys/fs/cgroup/system.slice/' + UNIT
        self.assertEqual(inf.network(cg, tool=bpftool(), euid=0, installed=False), {'status': 'absent', 'why': 'bpftool is not installed'})
        self.assertEqual(inf.network(cg, tool=bpftool(), euid=1000, installed=True), {'status': 'absent', 'why': 'only root reads the programs of a cgroup'})
        self.assertEqual(inf.network(cg, tool=bpftool(attached=None), euid=0, installed=True), {'status': 'absent', 'why': 'bpftool did not answer'})

    def test_the_key_of_an_entry(self):
        self.assertEqual(inf.address(['0x18', '0x00', '0x00', '0x00', '0xc0', '0x00', '0x02', '0x00']), '192.0.2.0/24')
        self.assertEqual(inf.address([0, 0, 0, 0, 0, 0, 0, 0]), '0.0.0.0/0')
        self.assertEqual(inf.address(['0x80', '0x00', '0x00', '0x00'] + ['0x00'] * 15 + ['0x01']), '::1/128')
        for bad in ([], ['0x08'] * 5, ['zz'] * 8, None, [300] * 8): self.assertIsNone(inf.address(bad))

    def test_bpftool_is_run_by_its_path_and_an_empty_answer_is_no_program(self):
        with tempfile.TemporaryDirectory() as top:
            script, log = os.path.join(top, 'bpftool'), os.path.join(top, 'argv')
            with open(script, 'w') as f:
                f.write('#!/bin/sh\necho "$*" >> ' + log + '\ncase "$4" in */none) echo;; */fails) exit 255;; */text) echo not json;; *) echo \'[{"id": 7}]\';; esac\n')
            os.chmod(script, 0o755)
            was = inf.BPFTOOL; inf.BPFTOOL = script; self.addCleanup(setattr, inf, 'BPFTOOL', was)
            self.assertEqual(inf._tool('cgroup', 'show', '/x/one'), [{'id': 7}]); self.assertEqual(inf._tool('cgroup', 'show', '/x/none'), [])
            self.assertIsNone(inf._tool('cgroup', 'show', '/x/fails')); self.assertIsNone(inf._tool('cgroup', 'show', '/x/text'))
            with open(log) as f: self.assertEqual(f.read().splitlines()[0], '-j cgroup show /x/one')
        self.assertEqual(was, '/usr/sbin/bpftool')


STATUS = 'Name:\t{name}\nUmask:\t0022\nState:\tS (sleeping)\nPid:\t{pid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nGid:\t{gid}\t{gid}\t{gid}\t{gid}\nNoNewPrivs:\t{nnp}\nSeccomp:\t{seccomp}\nSeccomp_filters:\t0\n'
MOUNTINFO = ('708 600 0:55 / / ro,nosuid,relatime - tmpfs tmpfs rw,mode=755\n'
             '709 708 8:2 /usr /usr ro,nosuid,relatime master:1 - ext4 /dev/vda2 rw\n'
             '710 708 8:2 /var/lib/nobby-agents/mail /var/lib/nobby-agents/mail rw,nosuid,relatime - ext4 /dev/vda2 rw\n'
             '711 708 8:3 / /mnt/two\\040words rw,relatime shared:5 master:2 - ext4 /dev/vda3 ro\n'
             '712 708 0:60 / /proc rw,nosuid - proc proc rw\nnot a line of this file\n')


class Tree(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory(prefix='nobby-in-force-test-'); self.addCleanup(self.top.cleanup)
        self.proc, self.cgroups = os.path.join(self.top.name, 'proc'), os.path.join(self.top.name, 'cgroup')
        self.group = '/system.slice/' + UNIT; self.dir = os.path.join(self.cgroups, self.group.lstrip('/')); os.makedirs(self.dir)
        self.put(1, name='systemd', uid=0, gid=0, nnp=0, seccomp=0, spaces={})

    def put(self, pid, name='agent', uid=972, gid=972, nnp=1, seccomp=0, spaces=None, mountinfo=MOUNTINFO, ns=True):
        d = os.path.join(self.proc, str(pid)); os.makedirs(os.path.join(d, 'ns'))
        with open(os.path.join(d, 'status'), 'w') as f: f.write(STATUS.format(name=name, pid=pid, uid=uid, gid=gid, nnp=nnp, seccomp=seccomp))
        if mountinfo is not None:
            with open(os.path.join(d, 'mountinfo'), 'w') as f: f.write(mountinfo)
        if ns:
            for kind in inf.NAMESPACES: os.symlink(f'{kind}:[{4026531000 + (pid if kind in (spaces or ()) else 0)}]', os.path.join(d, 'ns', kind))

    def cgroup(self, procs, memory='536870912\n', tasks='3504\n', under=''):
        d = os.path.join(self.dir, under); os.makedirs(d, exist_ok=True)
        for name, text in (('cgroup.procs', ''.join(f'{p}\n' for p in procs)), ('memory.max', memory), ('pids.max', tasks)):
            if text is not None:
                with open(os.path.join(d, name), 'w') as f: f.write(text)

    def read(self, state='active', group=None, network=None):
        show = lambda unit, properties: {'ActiveState': state, 'ControlGroup': self.group if group is None else group}
        return inf.read(UNIT, show=show, proc=self.proc, cgroups=self.cgroups, network=network or (lambda d: {'status': 'absent', 'why': 'test'}))

    def test_the_processes_the_limits_and_the_filter_of_a_running_unit(self):
        self.put(1813, name='bwrap'); self.put(1821, name='bwrap', spaces=('mnt', 'pid', 'user', 'ipc', 'cgroup')); self.put(1822, name='sleep', spaces=('mnt', 'pid', 'user', 'ipc', 'cgroup'))
        self.cgroup([1813, 1821, 1822])
        seen = []
        got = self.read(network=lambda d: seen.append(d) or {'status': 'read', 'programs': []})
        self.assertEqual((got['unit'], got['running'], got['cgroup'], got['memory_max'], got['pids_max']), (UNIT, True, self.group, 536870912, 3504))
        self.assertEqual(seen, [self.dir]); self.assertEqual(got['network'], {'status': 'read', 'programs': []}); self.assertNotIn('why', got)
        self.assertEqual([(p['pid'], p['name']) for p in got['processes']], [(1813, 'bwrap'), (1821, 'bwrap'), (1822, 'sleep')])
        first, last = got['processes'][0], got['processes'][2]
        self.assertEqual((last['uid'], last['gid'], last['no_new_privs'], last['seccomp']), ([972] * 4, [972] * 4, True, 0))
        self.assertEqual(set(first['namespaces'].values()), {'machine'})
        self.assertEqual({k for k, v in last['namespaces'].items() if v == 'own'}, {'mnt', 'pid', 'user', 'ipc', 'cgroup'})
        self.assertEqual(last['namespaces']['net'], 'machine'); self.assertEqual(sorted(last['namespaces']), sorted(inf.NAMESPACES))

    def test_the_mounts_a_process_sees_each_writable_or_read_only(self):
        self.put(7); self.cgroup([7])
        self.assertEqual(self.read()['processes'][0]['mounts'], [
            {'path': '/', 'writable': False, 'type': 'tmpfs'}, {'path': '/usr', 'writable': False, 'type': 'ext4'},
            {'path': '/var/lib/nobby-agents/mail', 'writable': True, 'type': 'ext4'},
            {'path': '/mnt/two words', 'writable': False, 'type': 'ext4'},              # the file system is read-only, the mount is not
            {'path': '/proc', 'writable': True, 'type': 'proc'}])

    def test_what_this_user_may_not_read_is_none_and_the_rest_is_given(self):
        self.put(7, mountinfo=None, ns=False); self.cgroup([7], memory=None)
        got = self.read(); p = got['processes'][0]
        self.assertIsNone(p['mounts']); self.assertEqual(set(p['namespaces'].values()), {None}); self.assertEqual(p['uid'], [972] * 4)
        self.assertIsNone(got['memory_max']); self.assertEqual(got['pids_max'], 3504)

    def test_no_limit_and_a_process_with_other_ids_and_no_new_privileges_off(self):
        self.put(7, uid=0, gid=0, nnp=0, seccomp=2); self.cgroup([7], memory='max\n', tasks='max\n')
        got = self.read(); p = got['processes'][0]
        self.assertEqual((got['memory_max'], got['pids_max']), ('max', 'max'))
        self.assertEqual((p['uid'], p['no_new_privs'], p['seccomp']), ([0] * 4, False, 2))

    def test_the_processes_of_the_cgroups_under_the_units_are_read_and_one_that_ended_is_left_out(self):
        self.put(7); self.put(9)
        self.cgroup([7]); self.cgroup([9, 4242], under='payload'); self.cgroup([], under='payload/empty')
        self.assertEqual([p['pid'] for p in self.read()['processes']], [7, 9])

    def test_a_unit_that_is_not_running_has_nothing_in_force(self):
        self.put(7); self.cgroup([7])
        for state in ('inactive', 'failed'):
            got = self.read(state=state); self.assertEqual((got['running'], got['why']), (False, 'not running')); self.assertNotIn('processes', got)
        for group in ('', 'system.slice/x', '/system.slice/agent-absent.service'):
            self.assertEqual(self.read(group=group)['running'], False)
        got = inf.read(UNIT, show=lambda unit, properties: None, proc=self.proc, cgroups=self.cgroups)
        self.assertEqual((got['running'], got['why']), (None, 'systemd did not answer'))

    def test_the_source_reads_no_command_line_and_no_environment_of_a_process(self):
        with open(os.path.join(REPO, 'nobby_harness', 'in_force.py')) as f: code_ = f.read().split('"""', 2)[2]
        for word in ('cmdline', 'environ', "'comm'", '/exe', 'subprocess', 'os.system', 'ptrace', 'nsenter', 'setns'): self.assertNotIn(word, code_)


if __name__ == '__main__':
    unittest.main()
