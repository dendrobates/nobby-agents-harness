# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The systemd unit of the peer of an accepted connection (docs/design/agent-identity.md).

A harness service calls of(connection) when it accepts a connection, before it reads a
request. The answer comes from the kernel: the peer's cgroup, and from it the unit.

    AF_UNIX         SO_PEERPIDFD, then /proc/PID/cgroup, read while the pidfd is held
    loopback TCP    NETLINK_SOCK_DIAG: the peer's socket, by the connection's two addresses and
                    ports, and its attribute INET_DIAG_CGROUP_ID, which is the inode number of
                    the cgroup's directory under /sys/fs/cgroup

The peer's unit is the first component of the cgroup path that ends in ".service". The peer is
the agent NAME when that component is agent-NAME.service, or the transient unit of a manual
run of that agent: agent-NAME.run-ID.service for `nobby run NAME`, agent-NAME.cmd-ID.service for
`nobby run NAME -- COMMAND` (libexec/run-agent), with ID 16 hexadecimal digits. NAME is what
nobby_harness/run_span.py accepts of a unit name, so that a unit written by hand is an agent to
both. A unit under user@UID.service is never an agent: its first such component is
user@UID.service.

A lookup that cannot be completed raises Unknown, and the caller refuses the connection.
Nothing here returns a default. check() makes one lookup of a connection of the caller's own, for
a service to find at its start whether it can identify a peer at all. A service that calls of() for a TCP connection needs AF_NETLINK
in its unit's RestrictAddressFamilies=.

Python standard library only.
"""
import collections, ipaddress, os, re, select, socket, struct

CGROUP = '/sys/fs/cgroup'
PROC = '/proc'
SO_PEERPIDFD = 77                       # Linux 6.5
NETLINK_SOCK_DIAG, SOCK_DIAG_BY_FAMILY = 4, 20
NLM_F_REQUEST, NLM_F_DUMP = 0x1, 0x300
NLMSG_ERROR, NLMSG_DONE = 2, 3
INET_DIAG_CGROUP_ID = 21
NOCOOKIE = 0xffffffff                   # INET_DIAG_NOCOOKIE: the request names no socket cookie
WAIT = 2                                # seconds for the kernel's reply to one sock_diag request
DIRECTORIES = 65536                     # the most cgroup directories read to find one by its inode number
KEPT = 4096                             # the most cgroup paths remembered by inode number
NAME = r'[A-Za-z0-9][A-Za-z0-9_.@:-]{0,200}'
AGENT = re.compile(rf'agent-({NAME})\.service\Z')
MANUAL = re.compile(rf'(agent-{NAME})\.(run|cmd)-[0-9a-f]{{16}}\.service\Z')
INVOCATION = re.compile(r'[0-9a-f]{32}\Z')

Peer = collections.namedtuple('Peer', 'unit agent uid cgroup invocation_id')

class Unknown(Exception):
    """The peer's unit could not be determined. The caller refuses the connection."""

def unit_of(cgroup):
    """A cgroup path -> the first component that ends in ".service", or None."""
    for part in (cgroup or '').split('/'):
        if part.endswith('.service'): return part
    return None

def manual(unit):
    """The transient unit of a manual run -> (the agent's unit name, 'run' or 'cmd'), or None for
    any other unit name. 'run': `nobby run NAME`. 'cmd': `nobby run NAME -- COMMAND`."""
    m = MANUAL.match(unit or '')
    return (m.group(1) + '.service', m.group(2)) if m else None

def agent_of(unit):
    """A unit name -> NAME when it is agent-NAME.service or the transient unit of a manual run
    of that agent, or None."""
    m = AGENT.match((manual(unit) or (unit or '',))[0])
    return m.group(1) if m else None

def invocation(cgroup, unit):
    """The invocation ID of a unit, from the extended attribute user.invocation_id of the unit's
    cgroup directory -> 32 hexadecimal digits, or None when it cannot be read."""
    if not unit: return None
    parts = cgroup.split('/')
    try: value = os.getxattr(CGROUP + '/'.join(parts[:parts.index(unit) + 1]), 'user.invocation_id').decode('ascii', 'replace').strip()
    except (OSError, ValueError): return None
    return value if INVOCATION.match(value) else None

def _unix(conn):
    """The peer of an AF_UNIX connection -> (UID, cgroup path)."""
    try:
        _, uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        fd = struct.unpack('i', conn.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD, 4))[0]
    except OSError as e: raise Unknown(f'SO_PEERPIDFD: {e.strerror}') from None
    try:
        pid = 0
        with open(f'{PROC}/self/fdinfo/{fd}') as f:
            for line in f:
                if line.startswith('Pid:'): pid = int(line.split()[1])
        if pid < 1: raise Unknown('the peer has exited')
        with open(f'{PROC}/{pid}/cgroup') as f: text = f.read()
        # A pidfd is readable once its process has exited. Not readable here: the PID named this
        # process for the whole of the read above.
        if select.select([fd], [], [], 0)[0]: raise Unknown('the peer exited during the lookup')
    except (OSError, ValueError) as e: raise Unknown(f'/proc/PID/cgroup: {getattr(e, "strerror", None) or "cannot be parsed"}') from None
    finally: os.close(fd)
    for line in text.splitlines():
        if line.startswith('0::'): return uid, line[3:]
    raise Unknown('the peer has no cgroup v2 path')

def request(family, src, sport, dst, dport, flags):
    """One SOCK_DIAG_BY_FAMILY request for the TCP socket whose own address is src:sport and
    whose remote address is dst:dport. src and dst are packed addresses."""
    sockid = struct.pack('!HH', sport, dport) + src.ljust(16, b'\0') + dst.ljust(16, b'\0') + struct.pack('=III', 0, NOCOOKIE, NOCOOKIE)
    body = struct.pack('=BBBxI', family, socket.IPPROTO_TCP, 0, 0xffffffff) + sockid
    return struct.pack('=IHHII', 16 + len(body), SOCK_DIAG_BY_FAMILY, flags, 1, 0) + body

def messages(data):
    """The netlink messages in one datagram -> [(type, payload)]. A length that does not fit ends the list."""
    out, at = [], 0
    while at + 16 <= len(data):
        n, kind = struct.unpack_from('=IH', data, at)
        if n < 16 or at + n > len(data): break
        out.append((kind, data[at + 16:at + n])); at += (n + 3) & ~3
    return out

def socket_in(payload, family, src, sport, dst, dport):
    """One inet_diag_msg -> (UID, cgroup inode number or None) when it is the socket asked for, else None."""
    if len(payload) < 72 or payload[0] != family: return None
    sp, dp = struct.unpack_from('!HH', payload, 4)
    if (sp, dp) != (sport, dport) or payload[8:8 + len(src)] != src or payload[24:24 + len(dst)] != dst: return None
    uid, ident, at = struct.unpack_from('=I', payload, 64)[0], None, 72
    while at + 4 <= len(payload):
        n, kind = struct.unpack_from('=HH', payload, at)
        if n < 4 or at + n > len(payload): break
        if kind & 0x3fff == INET_DIAG_CGROUP_ID and n >= 12: ident = struct.unpack_from('=Q', payload, at + 4)[0]
        at += (n + 3) & ~3
    return uid, ident

def tcp_lookup(family, src, sport, dst, dport):
    """The TCP socket with own address src:sport and remote address dst:dport ->
    (UID, cgroup inode number, 'exact' or 'dump'). An exact request is sent first; when its reply
    has no INET_DIAG_CGROUP_ID, a dump restricted to the two ports."""
    try: s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_SOCK_DIAG)
    except OSError as e: raise Unknown(f'NETLINK_SOCK_DIAG: {e.strerror}. A unit needs AF_NETLINK in RestrictAddressFamilies=') from None
    with s:
        s.settimeout(WAIT)
        for how, flags in (('exact', NLM_F_REQUEST), ('dump', NLM_F_REQUEST | NLM_F_DUMP)):
            try:
                s.send(request(family, src, sport, dst, dport, flags))
                done = False
                for _ in range(64):
                    for kind, payload in messages(s.recv(65536)):
                        if kind == SOCK_DIAG_BY_FAMILY:
                            got = socket_in(payload, family, src, sport, dst, dport)
                            if got and got[1] is not None: return got[0], got[1], how
                        if kind in (NLMSG_ERROR, NLMSG_DONE) or how == 'exact': done = True
                    if done: break
            except OSError as e: raise Unknown(f'sock_diag: {e.strerror or type(e).__name__}') from None
    raise Unknown('the peer\'s socket was not found, or the kernel reported no cgroup for it')

_paths = {}
def path_of(ident):
    """The inode number of a cgroup directory -> its path below CGROUP, such as
    /system.slice/agent-mail.service. A path found before is used again while its directory
    still has that inode number."""
    known = _paths.get(ident)
    if known is not None:
        try:
            if os.stat(CGROUP + known).st_ino == ident: return known
        except OSError: pass
        _paths.pop(ident, None)
    try:
        if os.stat(CGROUP).st_ino == ident: return '/'
    except OSError as e: raise Unknown(f'{CGROUP}: {e.strerror}') from None
    seen, stack = 0, ['']
    while stack:
        rel = stack.pop()
        try: entries = list(os.scandir(CGROUP + rel))
        except OSError: continue                         # a cgroup removed during the walk
        for e in entries:
            try:
                if not e.is_dir(follow_symlinks=False): continue
            except OSError: continue
            seen += 1
            if seen > DIRECTORIES: raise Unknown(f'more than {DIRECTORIES} cgroup directories')
            child = f'{rel}/{e.name}'
            if e.inode() == ident:
                if len(_paths) >= KEPT: _paths.clear()
                _paths[ident] = child
                return child
            stack.append(child)
    raise Unknown('no cgroup directory has the inode number the kernel reported')

def of(conn):
    """The peer of an accepted AF_UNIX or loopback TCP connection -> Peer(unit, agent, uid,
    cgroup, invocation_id). unit is None for a peer in no service unit; agent is None unless the
    unit is agent-NAME.service. Unknown when the lookup cannot be completed."""
    if conn.family == socket.AF_UNIX: uid, cgroup = _unix(conn)
    elif conn.family in (socket.AF_INET, socket.AF_INET6):
        try: theirs, ours = conn.getpeername(), conn.getsockname()
        except OSError: raise Unknown('the peer has disconnected') from None
        try: src, dst = ipaddress.ip_address(theirs[0]), ipaddress.ip_address(ours[0])
        except ValueError: raise Unknown('the connection\'s addresses cannot be parsed') from None
        src, dst = (getattr(a, 'ipv4_mapped', None) or a for a in (src, dst))
        if not (src.is_loopback and dst.is_loopback): raise Unknown('not a loopback connection')
        family = socket.AF_INET if src.version == 4 else socket.AF_INET6
        uid, ident, _ = tcp_lookup(family, src.packed, theirs[1], dst.packed, ours[1])
        cgroup = path_of(ident)
    else: raise Unknown('neither AF_UNIX nor TCP')
    unit = unit_of(cgroup)
    return Peer(unit, agent_of(unit), uid, cgroup, invocation(cgroup, unit))

def check(of_=None):
    """None when this process can determine the unit of the peer of a loopback TCP connection, else
    the reason it cannot. One connection to a listener of its own is looked up. A service calls it
    once before it serves: a service that can identify no peer refuses every connection."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as l:
            l.settimeout(WAIT); l.bind(('127.0.0.1', 0)); l.listen(1)
            with socket.create_connection(l.getsockname(), timeout=WAIT):
                a, _ = l.accept()
                with a: (of_ or of)(a)
    except Unknown as e: return str(e)
    except OSError as e: return e.strerror or type(e).__name__
    return None
