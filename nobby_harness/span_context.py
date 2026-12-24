# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""What the harness knows about an agent unit, as the resource attributes the telemetry proxy
adds to a request from that unit, and the rule for a request that states one of them
(docs/design/span-context.md).

Context.of(sender) -> (values, unknown) for a sender in an agent unit.
    values    {attribute key: value} in the order of ORDER. A value is a str, a bool or an int.
    unknown   the keys of KEYS whose value could not be determined: the kernel gave no
              invocation ID, or `systemctl show` failed. A key that is in neither is one the
              rules leave out for this unit (no kind set, no memory limit, an open network).

    gen_ai.agent.name               NAME of agent-NAME.service
    nobby.unit                      agent-NAME.service
    nobby.run_id                    the invocation ID of the sender's unit (peer.invocation())
    nobby.version                   the harness's version
    nobby.agent.kind                NOBBY_AGENT_KIND of the unit's Environment= property
    nobby.agent.mode                `daemon`, `scheduled`, `triggered` or `manual`, as on the run span
    nobby.model.service             the --model names given to libexec/sandbox, joined with commas
    nobby.network.limited           whether the unit's IPAddressDeny property is not empty
    nobby.memory.max                the unit's MemoryMax in bytes
    nobby.network.allowed_hosts     the number of entries in the agent's egress allowlist

The rules for each value are those of the run span (run_span.about()), so a span and its run
span agree. The properties are read with one `systemctl show` for each (unit, invocation ID)
and kept for the last RUNS pairs; a failed read is not kept and is retried at the next
request. With no invocation ID nothing is kept. The allowlist is read again when the file's
modification time or size changes, and its `watch` time is compared at each request.

differs(values, unknown, stated) -> the first key in stated that the sender may not state, or
None. stated: (key, value) for each attribute in a request whose key is in KEYS. A value equal
to the telemetry proxy's, of the same type, is accepted. A key in unknown is not checked. In
OTLP/protobuf the reader gives a string or None, so a stated value that is not a string is
never equal.

add_json(doc, values) appends the values to each resource of an OTLP/JSON export request
(implementation step 2). The telemetry proxy stores and forwards the request so changed.

Python standard library only. Never raises from of() or differs().
"""
import collections
import os
import shlex
import threading
import time

from . import __version__

AGENT = 'gen_ai.agent.name'
KEYS = ('nobby.unit', 'nobby.run_id', 'nobby.version', 'nobby.agent.kind', 'nobby.agent.mode', 'nobby.model.service',
        'nobby.network.limited', 'nobby.memory.max', 'nobby.network.allowed_hosts')     # the keys only the harness states
ORDER = (AGENT,) + KEYS
READ = ('nobby.agent.kind', 'nobby.agent.mode', 'nobby.model.service', 'nobby.network.limited', 'nobby.memory.max',
        'nobby.network.allowed_hosts')                                                   # those that need `systemctl show`
PROPERTIES = ('TriggeredBy', 'Restart', 'Environment', 'MemoryMax', 'IPAddressDeny')
RUNS = 256                     # the (unit, invocation ID) pairs whose properties are kept


def described(got, found):
    """The values `systemctl show` gives for PROPERTIES, and the commands of ExecStart= (agent_config.commands())
    -> {key: value}, without the allowlist count. None when the read failed: Restart is absent, or the commands are."""
    from . import agent_config, run_span                         # not at import: run_span imports telemetry_proxy, which imports this module
    if found is None or not got.get('Restart'): return None
    out = {}
    try: words = shlex.split(got.get('Environment') or '')
    except ValueError: words = []
    kind = None
    for w in words:
        k, _, v = w.partition('=')
        if k == 'NOBBY_AGENT_KIND': kind = v
    if run_span.KIND.match(kind or ''): out['nobby.agent.kind'] = kind
    mode, options = agent_config.how(got, found)
    if mode is not None: out['nobby.agent.mode'] = mode
    if options is not None:
        models = [options[i + 1] for i, word in enumerate(options[:-1]) if word == '--model' and run_span.MODEL.match(options[i + 1])]
        if models: out['nobby.model.service'] = ','.join(models)[:run_span.TEXT]
    if 'IPAddressDeny' in got: out['nobby.network.limited'] = bool(got['IPAddressDeny'].strip())
    most = got.get('MemoryMax', '')
    if most.isdigit() and int(most) != run_span.UNSET: out['nobby.memory.max'] = int(most)
    return out


class Context:
    """The attributes for a sender, with what is kept between requests."""
    def __init__(self, show=None, hosts=None, read=None, most=RUNS, clock=time.time, commands=None):
        from . import agent_config, run_span
        self.show = show or run_span._show                       # (unit, *properties) -> {property: value}, {} on failure
        self.commands = commands or (lambda unit: agent_config.commands(unit, run_span.SEND))    # (unit) -> the commands of ExecStart=, None on failure
        self.hosts = run_span.HOSTS if hosts is None else hosts  # the directory of the egress allowlists
        self.read, self.most, self.clock = read or self._read, most, clock
        self.known, self.lists, self.lock = collections.OrderedDict(), {}, threading.Lock()

    @staticmethod
    def _read(agent, path):
        """-> (the time until which `watch` allows every host, the number of entries)."""
        from . import host_proxy
        got = host_proxy.read(agent, path)
        return got['watch'], len(got['rules'].lines)

    def allowed(self, agent):
        """The number of entries in the agent's egress allowlist. None when it has no file, the file
        cannot be parsed, or its `watch` allows every host now (run_span.allowed_hosts())."""
        path = os.path.join(self.hosts, f'{agent}.conf')
        try: st = os.stat(path); stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError: self.lists.pop(agent, None); return None
        kept = self.lists.get(agent)
        if not kept or kept[0] != stamp:
            try: kept = (stamp,) + tuple(self.read(agent, path))
            except Exception: kept = (stamp, None, None)
            self.lists[agent] = kept
        _, watch, n = kept
        if n is None or watch > self.clock(): return None
        return n

    def of(self, sender):
        """-> (values, unknown) for a sender whose unit is an agent's. ({}, frozenset()) for any other."""
        agent = getattr(sender, 'agent', None)
        if agent is None: return {}, frozenset()
        unit, run = f'agent-{agent}.service', getattr(sender, 'invocation_id', None)
        found, unknown = {AGENT: agent, 'nobby.unit': unit}, set()
        if run: found['nobby.run_id'] = run
        else: unknown.add('nobby.run_id')
        found['nobby.version'] = __version__
        with self.lock:                                           # one child process at a time
            got = self.known.get((unit, run)) if run else None
            if got is None:
                try: got = described(self.show(unit, *PROPERTIES), self.commands(unit))
                except Exception: got = None
                if got is not None and run:
                    self.known[(unit, run)] = got
                    while len(self.known) > self.most: self.known.popitem(last=False)
            elif run: self.known.move_to_end((unit, run))
            if got is None: unknown.update(READ)
            else:
                found.update(got)
                if got.get('nobby.network.limited'):
                    try: n = self.allowed(agent)
                    except Exception: n = None
                    if n is not None: found['nobby.network.allowed_hosts'] = n
        return {k: found[k] for k in ORDER if k in found}, frozenset(unknown)


LISTS = ('resourceSpans', 'resourceLogs', 'resourceMetrics')    # the member of an OTLP/JSON export request that holds its resources
RESOURCES = 1024               # a request with more resources than this gets nothing added


def value(v):
    """A value of of() as an OTLP/JSON AnyValue. An integer is a string of decimal digits, as OTLP/JSON writes a 64-bit integer."""
    if isinstance(v, bool): return {'boolValue': v}
    if isinstance(v, int): return {'intValue': str(v)}
    return {'stringValue': str(v)}


def add_json(doc, values, most=RESOURCES):
    """Appends each of values to resource.attributes of every resource of an OTLP/JSON export
    request, in place -> the number of attributes added, or None when the request has more than
    `most` resources and nothing was added. A key the resource states already, compared without
    case and surrounding whitespace, is not added a second time. A resource that is absent is
    created. An element, a resource or an attribute list that is not of the type OTLP/JSON gives it
    is left as it is, and nothing is added to that resource."""
    if not values or not isinstance(doc, dict): return 0
    found = [rs for name in LISTS if isinstance(doc.get(name), list) for rs in doc[name] if isinstance(rs, dict)]
    if len(found) > most: return None
    added = 0
    for rs in found:
        if rs.get('resource') is None: rs['resource'] = {}
        resource = rs['resource']
        if not isinstance(resource, dict): continue
        if resource.get('attributes') is None: resource['attributes'] = []
        attributes = resource['attributes']
        if not isinstance(attributes, list): continue
        there = {a['key'].strip().lower() for a in attributes if isinstance(a, dict) and isinstance(a.get('key'), str)}
        for k, v in values.items():
            if k not in there: attributes.append({'key': k, 'value': value(v)}); added += 1
    return added


def differs(values, unknown, stated):
    """The first key of stated that the sender may not state, or None (the module's text)."""
    for key, value in stated:
        if key in unknown or key not in KEYS: continue
        if key not in values: return key
        want = values[key]
        if type(want) is not type(value) or want != value: return key
    return None
