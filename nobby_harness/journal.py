# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""One journald entry with fields, sent to journald's native socket.

    journal.send({'MESSAGE': 'text', 'PRIORITY': '5', 'NOBBY_EXEC_AGENT': 'mail'})

A field name is upper-case letters, digits and "_", does not start with "_", and is at most 64
characters. An entry with any other name is not sent. A value is text or bytes; one that
contains a newline is sent in the length-prefixed form of the native protocol. send() returns
whether the datagram was handed to journald, and raises nothing: an entry that cannot be
written does not stop the command that wanted it.

Python standard library only.
"""
import re, socket, struct

SOCKET = '/run/systemd/journal/socket'
FIELD = re.compile(r'[A-Z0-9][A-Z0-9_]{0,63}\Z')
MOST = 65536                      # the bytes of one entry; a longer one is not sent

def packed(fields):
    """The fields in journald's native protocol -> bytes, or None when a name is not a field name."""
    out = b''
    for key, value in fields.items():
        if not isinstance(key, str) or not FIELD.match(key): return None
        value = value if isinstance(value, bytes) else str(value).encode('utf-8', 'replace')
        if b'\n' in value: out += key.encode() + b'\n' + struct.pack('<Q', len(value)) + value + b'\n'
        else: out += key.encode() + b'=' + value + b'\n'
    return out

def send(fields, path=None):
    """Send one entry -> True when it was handed to journald."""
    data = packed(fields)
    if not data or len(data) > MOST: return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(data, path or SOCKET)
        return True
    except OSError: return False
