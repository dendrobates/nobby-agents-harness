#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""Tests of nobby_harness/journal.py: one journald entry in the native protocol. The socket is a
mock in a temporary directory; nothing is written to the machine's journal."""
import os, socket, struct, sys, tempfile, unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')))
from nobby_harness import journal

class Packed(unittest.TestCase):
    def test_a_field_is_its_name_an_equals_sign_its_value_and_a_newline(self):
        self.assertEqual(journal.packed({'MESSAGE': 'text', 'PRIORITY': 5}), b'MESSAGE=text\nPRIORITY=5\n')

    def test_a_value_with_a_newline_is_sent_with_its_length_as_64_bits_little_endian(self):
        self.assertEqual(journal.packed({'MESSAGE': 'a\nb'}), b'MESSAGE\n' + struct.pack('<Q', 3) + b'a\nb\n')

    def test_a_value_of_bytes_is_sent_as_it_is_and_text_that_is_not_utf8_is_replaced(self):
        self.assertEqual(journal.packed({'A': b'\xff'}), b'A=\xff\n')
        self.assertEqual(journal.packed({'A': '\udcff'}), b'A=?\n')

    def test_a_name_that_is_no_field_name_gives_none(self):
        for name in ('message', '_PID', 'A B', 'A=B', '', 'A' * 65, 'A\n', 5):
            self.assertIsNone(journal.packed({'MESSAGE': 'kept', name: 'x'}), name)
        self.assertIsNotNone(journal.packed({'A' * 64: 'x', '9A_': 'x'}))

class Send(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'socket')
        self.there = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); self.addCleanup(self.there.close)
        self.there.bind(self.path); self.there.settimeout(5)

    def test_one_entry_is_one_datagram(self):
        self.assertTrue(journal.send({'MESSAGE': 'text', 'NOBBY_EXEC_AGENT': 'mail'}, self.path))
        self.assertEqual(self.there.recv(1 << 17), b'MESSAGE=text\nNOBBY_EXEC_AGENT=mail\n')

    def test_the_path_is_journal_socket_when_none_is_given(self):
        was, journal.SOCKET = journal.SOCKET, self.path; self.addCleanup(setattr, journal, 'SOCKET', was)
        self.assertEqual(was, '/run/systemd/journal/socket')
        self.assertTrue(journal.send({'MESSAGE': 'text'})); self.assertEqual(self.there.recv(1 << 17), b'MESSAGE=text\n')

    def test_no_socket_gives_false_and_raises_nothing(self):
        self.assertFalse(journal.send({'MESSAGE': 'text'}, os.path.join(self.tmp.name, 'none')))

    def test_a_name_that_is_no_field_name_no_field_and_an_entry_longer_than_most_send_nothing(self):
        self.assertFalse(journal.send({'message': 'text'}, self.path))
        self.assertFalse(journal.send({}, self.path))
        self.assertFalse(journal.send({'MESSAGE': 'x' * journal.MOST}, self.path))
        self.there.settimeout(0.2)
        with self.assertRaises(OSError): self.there.recv(1 << 17)

if __name__ == '__main__': unittest.main()
