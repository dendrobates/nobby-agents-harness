#!/usr/bin/env python3
"""Tests of nobby_harness/peer.py: the systemd unit of a connection's peer
(docs/design/agent-identity.md).

The path rule and the parsing of sock_diag replies are tested on values built here. Three
tests look up this process's own connections, through /proc, /sys/fs/cgroup and
NETLINK_SOCK_DIAG of this machine; each is skipped where the kernel does not offer what it
needs. Nothing leaves this machine. Run: python3 tests/test_peer.py
"""
import os, socket, struct, sys, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
from nobby_harness import peer

def own_cgroup():
    try:
        with open('/proc/self/cgroup') as f:
            for line in f:
                if line.startswith('0::'): return line[3:].strip()
    except OSError: pass
    return None

def reply(family, src, sport, dst, dport, uid, ident=None, kind=peer.SOCK_DIAG_BY_FAMILY):
    """One netlink message that holds an inet_diag_msg, with INET_DIAG_CGROUP_ID when ident is given."""
    body = struct.pack('=BBBB', family, 1, 0, 0) + struct.pack('!HH', sport, dport) + src.ljust(16, b'\0') + dst.ljust(16, b'\0')
    body += struct.pack('=III', 0, 1, 2) + struct.pack('=IIIII', 0, 0, 0, uid, 7)
    body += struct.pack('=HHI', 8, 5, 0)                                    # another attribute first
    if ident is not None: body += struct.pack('=HHQ', 12, peer.INET_DIAG_CGROUP_ID, ident)
    return struct.pack('=IHHII', 16 + len(body), kind, 0, 1, 0) + body

A, B = socket.inet_aton('127.0.0.1'), socket.inet_aton('127.0.0.1')

class UnitOfACgroupPath(unittest.TestCase):
    def test_a_system_unit_is_the_component_that_ends_in_service(self):
        self.assertEqual(peer.unit_of('/system.slice/agent-mail.service'), 'agent-mail.service')
    def test_a_descendant_cgroup_of_a_unit_is_the_unit(self):
        self.assertEqual(peer.unit_of('/system.slice/agent-mail.service/main/worker'), 'agent-mail.service')
    def test_a_unit_in_another_slice_is_found(self):
        self.assertEqual(peer.unit_of('/agents.slice/agents-a.slice/agent-mail.service'), 'agent-mail.service')
    def test_a_unit_under_a_user_manager_is_the_user_manager(self):
        path = '/user.slice/user-1000.slice/user@1000.service/app.slice/agent-mail.service'
        self.assertEqual(peer.unit_of(path), 'user@1000.service')
        self.assertIsNone(peer.agent_of(peer.unit_of(path)))
    def test_a_session_scope_has_no_unit(self):
        self.assertIsNone(peer.unit_of('/user.slice/user-1000.slice/session-3.scope'))
    def test_the_root_and_an_empty_path_have_no_unit(self):
        self.assertIsNone(peer.unit_of('/')); self.assertIsNone(peer.unit_of('')); self.assertIsNone(peer.unit_of(None))

class AgentOfAUnit(unittest.TestCase):
    def test_agent_name_service_is_the_agent_name(self):
        self.assertEqual(peer.agent_of('agent-mail.service'), 'mail')
        self.assertEqual(peer.agent_of('agent-gmail-digest.service'), 'gmail-digest')
    def test_a_unit_written_by_hand_is_an_agent_by_the_names_run_span_accepts(self):
        from nobby_harness import run_span
        for unit in ('agent-Mail.service', 'agent-a.b.service', 'agent-x_y.service', 'agent-web@1.service'):
            self.assertTrue(run_span.UNIT.match(unit), unit)
            self.assertEqual(peer.agent_of(unit), unit[len('agent-'):-len('.service')])
    def test_another_unit_is_no_agent(self):
        for unit in ('nobby-key-proxy.service', 'agent-.service', 'xagent-mail.service', 'agent--.service.d', 'agent-mail.timer',
                     'agent-mail.service.run-0123456789abcdef', 'agent-mail', None, ''):
            self.assertIsNone(peer.agent_of(unit), unit)
    def test_the_transient_unit_of_nobby_run_is_the_agent_and_a_run_of_it(self):
        unit = 'agent-mail.run-0123456789abcdef.service'
        self.assertEqual(peer.agent_of(unit), 'mail'); self.assertEqual(peer.manual(unit), ('agent-mail.service', 'run'))
    def test_the_transient_unit_of_nobby_run_with_another_command_is_the_agent_and_not_a_run_of_it(self):
        unit = 'agent-mail.cmd-0123456789abcdef.service'
        self.assertEqual(peer.agent_of(unit), 'mail'); self.assertEqual(peer.manual(unit), ('agent-mail.service', 'cmd'))
    def test_a_name_that_only_resembles_a_manual_run_is_an_agent_unit_of_that_whole_name(self):
        for unit in ('agent-mail.run-0123.service', 'agent-mail.run-0123456789ABCDEF.service', 'agent-mail.job-0123456789abcdef.service',
                     'agent-mail.run-0123456789abcdef0.service'):
            self.assertIsNone(peer.manual(unit), unit); self.assertEqual(peer.agent_of(unit), unit[len('agent-'):-len('.service')])
    def test_an_agent_unit_is_not_a_manual_run(self):
        self.assertIsNone(peer.manual('agent-mail.service')); self.assertIsNone(peer.manual(None))

class SockDiagReplies(unittest.TestCase):
    def test_the_socket_asked_for_gives_its_uid_and_cgroup_inode_number(self):
        (kind, payload), = peer.messages(reply(socket.AF_INET, A, 40000, B, 4318, 982, 53825))
        self.assertEqual(peer.socket_in(payload, socket.AF_INET, A, 40000, B, 4318), (982, 53825))
    def test_a_socket_with_other_ports_is_not_the_one_asked_for(self):
        (_, payload), = peer.messages(reply(socket.AF_INET, A, 40001, B, 4318, 982, 53825))
        self.assertIsNone(peer.socket_in(payload, socket.AF_INET, A, 40000, B, 4318))
    def test_a_socket_of_another_address_or_family_is_not_the_one_asked_for(self):
        (_, payload), = peer.messages(reply(socket.AF_INET, socket.inet_aton('127.0.1.5'), 40000, B, 4318, 982, 53825))
        self.assertIsNone(peer.socket_in(payload, socket.AF_INET, A, 40000, B, 4318))
        self.assertIsNone(peer.socket_in(payload, socket.AF_INET6, socket.inet_aton('127.0.1.5'), 40000, B, 4318))
    def test_a_reply_with_no_cgroup_attribute_gives_no_cgroup(self):
        (_, payload), = peer.messages(reply(socket.AF_INET, A, 40000, B, 4318, 0))
        self.assertEqual(peer.socket_in(payload, socket.AF_INET, A, 40000, B, 4318), (0, None))
    def test_an_ipv6_socket_is_matched_on_all_16_bytes(self):
        one = socket.inet_pton(socket.AF_INET6, '::1')
        (_, payload), = peer.messages(reply(socket.AF_INET6, one, 40000, one, 4318, 5, 9))
        self.assertEqual(peer.socket_in(payload, socket.AF_INET6, one, 40000, one, 4318), (5, 9))
    def test_a_truncated_message_is_not_parsed(self):
        whole = reply(socket.AF_INET, A, 40000, B, 4318, 982, 53825)
        for n in (0, 8, 15, 16, 40, len(whole) - 1):
            self.assertEqual(peer.messages(whole[:n]), [], n)
        self.assertIsNone(peer.socket_in(whole[16:60], socket.AF_INET, A, 40000, B, 4318))
    def test_an_attribute_whose_length_does_not_fit_ends_the_attributes(self):
        (_, payload), = peer.messages(reply(socket.AF_INET, A, 40000, B, 4318, 982))
        for bad in (struct.pack('=HH', 0, peer.INET_DIAG_CGROUP_ID), struct.pack('=HHQ', 400, peer.INET_DIAG_CGROUP_ID, 1),
                    struct.pack('=HHI', 8, peer.INET_DIAG_CGROUP_ID, 1)):
            self.assertEqual(peer.socket_in(payload + bad, socket.AF_INET, A, 40000, B, 4318), (982, None))
    def test_two_messages_in_one_datagram_are_both_returned(self):
        data = reply(socket.AF_INET, A, 1, B, 2, 3, 4) + reply(socket.AF_INET, A, 5, B, 6, 7, 8, kind=peer.NLMSG_DONE)
        self.assertEqual([k for k, _ in peer.messages(data)], [peer.SOCK_DIAG_BY_FAMILY, peer.NLMSG_DONE])
    def test_a_request_names_the_peers_own_port_first_and_no_cookie(self):
        r = peer.request(socket.AF_INET, A, 40000, B, 4318, peer.NLM_F_REQUEST)
        self.assertEqual(struct.unpack_from('=IHH', r), (72, peer.SOCK_DIAG_BY_FAMILY, peer.NLM_F_REQUEST))
        self.assertEqual(struct.unpack_from('!HH', r, 24), (40000, 4318))
        self.assertEqual(r[-8:], b'\xff' * 8)

class OwnConnections(unittest.TestCase):
    def setUp(self):
        self.cgroup = own_cgroup()
        if not self.cgroup or not os.path.isdir(peer.CGROUP + self.cgroup): self.skipTest('this process has no cgroup v2 directory under /sys/fs/cgroup')

    def test_the_peer_of_a_unix_socket_pair_is_this_process(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM); self.addCleanup(a.close); self.addCleanup(b.close)
        try: got = peer.of(a)
        except peer.Unknown as e:
            if 'SO_PEERPIDFD' in str(e): self.skipTest('this kernel has no SO_PEERPIDFD')
            raise
        self.assertEqual((got.uid, got.cgroup, got.unit), (os.getuid(), self.cgroup, peer.unit_of(self.cgroup)))

    def tcp(self, family, address):
        try:
            listener = socket.socket(family); self.addCleanup(listener.close); listener.bind((address, 0)); listener.listen(1)
        except OSError: self.skipTest(f'{address} cannot be bound here')
        client = socket.socket(family); self.addCleanup(client.close); client.connect(listener.getsockname()[:2])
        conn, _ = listener.accept(); self.addCleanup(conn.close)
        return conn, client

    def lookup(self, conn):
        try: return peer.of(conn)
        except peer.Unknown as e:
            if 'NETLINK_SOCK_DIAG' in str(e): self.skipTest('NETLINK_SOCK_DIAG cannot be opened here')
            raise

    def test_the_peer_of_a_loopback_tcp_connection_is_this_process(self):
        conn, _ = self.tcp(socket.AF_INET, '127.0.0.1')
        got = self.lookup(conn)
        self.assertEqual((got.uid, got.cgroup), (os.getuid(), self.cgroup))

    def test_the_peer_of_a_tcp_connection_on_the_ipv6_loopback_address_is_this_process(self):
        conn, _ = self.tcp(socket.AF_INET6, '::1')
        got = self.lookup(conn)
        self.assertEqual((got.uid, got.cgroup), (os.getuid(), self.cgroup))

    def test_a_tcp_peer_that_has_closed_is_this_process_or_unknown_and_never_another(self):
        conn, client = self.tcp(socket.AF_INET, '127.0.0.1')
        self.lookup(conn)                                   # skips where sock_diag is not available
        client.close()
        try: got = peer.of(conn)
        except peer.Unknown: return
        self.assertEqual((got.uid, got.cgroup), (os.getuid(), self.cgroup))

    def test_a_socket_that_is_neither_unix_nor_tcp_loopback_is_unknown(self):
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.addCleanup(u.close)
        with self.assertRaises(peer.Unknown): peer.of(u)

    def test_the_path_of_this_process_cgroup_is_found_by_its_inode_number(self):
        ident = os.stat(peer.CGROUP + self.cgroup).st_ino
        peer._paths.clear()
        self.assertEqual(peer.path_of(ident), self.cgroup.rstrip('/') or '/')
        self.assertEqual(peer.path_of(ident), self.cgroup.rstrip('/') or '/')      # the second time from the remembered path
        with self.assertRaises(peer.Unknown): peer.path_of(2 ** 63 - 5)

if __name__ == '__main__':
    unittest.main()
