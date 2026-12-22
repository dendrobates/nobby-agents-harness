# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""nobby_harness/otlp_protobuf.py: the attributes it reads from an OTLP/protobuf export request, and
what it refuses. The requests are encoded here, by the functions below, from the field numbers of
opentelemetry-proto. So these test the reader against this file's encoder; the comparison of TREES
with the descriptors of python3-opentelemetry-proto runs only where that package is installed, and
requests from an OpenTelemetry SDK are in the runs of docs/trials/agent-identity.md."""
import os, random, sys, time, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nobby_harness import otlp_protobuf as op

def varint(n):
    out = b''
    while True:
        b = n & 0x7f; n >>= 7
        if n: out += bytes([b | 0x80])
        else: return out + bytes([b])
def ld(number, data): return varint(number << 3 | 2) + varint(len(data)) + data          # a length-delimited field
def num(number, n): return varint(number << 3) + varint(n)                               # a varint field
def text(value): return ld(1, value if isinstance(value, bytes) else value.encode())      # AnyValue.string_value
def kv(key, value=None): return ld(1, key if isinstance(key, bytes) else key.encode()) + (b'' if value is None else ld(2, value))
def name(value='mail', key='gen_ai.agent.name'): return kv(key, text(value))

def traces(resource=(), scope=(), span=(), event=(), link=(), spans=1):
    s = ld(1, b'\x01' * 16) + ld(2, b'\x02' * 8) + ld(5, b'chat') + b''.join(ld(9, a) for a in span)
    s += ld(11, ld(2, b'e') + b''.join(ld(3, a) for a in event)) if event else b''
    s += ld(13, ld(1, b'\x03' * 16) + b''.join(ld(4, a) for a in link)) if link else b''
    return ld(1, ld(1, b''.join(ld(1, a) for a in resource)) + ld(2, ld(1, ld(1, b'scope') + b''.join(ld(3, a) for a in scope)) + ld(2, s) * spans))

def logs(resource=(), scope=(), record=()):
    r = ld(5, text('a log line')) + b''.join(ld(6, a) for a in record)
    return ld(1, ld(1, b''.join(ld(1, a) for a in resource)) + ld(2, ld(1, b''.join(ld(3, a) for a in scope)) + ld(2, r)))

POINTS = {'gauge': (5, 7, 5), 'sum': (7, 7, 5), 'histogram': (9, 9, 8), 'exponential_histogram': (10, 1, 11), 'summary': (11, 7, None)}   # field of Metric, of attributes, of exemplars
def metrics(resource=(), scope=(), metadata=(), kind='gauge', point=(), exemplar=()):
    data, attrs, exemplars = POINTS[kind]
    p = b''.join(ld(attrs, a) for a in point) + (ld(exemplars, b''.join(ld(7, a) for a in exemplar)) if exemplar else b'')
    m = ld(1, b'requests') + ld(data, ld(1, p)) + b''.join(ld(12, a) for a in metadata)
    return ld(1, ld(1, b''.join(ld(1, a) for a in resource)) + ld(2, ld(1, b''.join(ld(3, a) for a in scope)) + ld(2, m)))

MAIL = {(op.AGENT, 'mail')}

class Read(unittest.TestCase):
    def test_the_name_is_read_from_every_attribute_list_of_a_traces_request(self):
        for where in ('resource', 'scope', 'span', 'event', 'link'):
            self.assertEqual(op.attributes(traces(**{where: [kv('service.name', text('x')), name()]}), 'traces'), MAIL, where)
        self.assertEqual(op.attributes(traces(resource=[name('a')], span=[name('b')], link=[kv('nobby.source', text('harness'))]), 'traces'),
                         {(op.AGENT, 'a'), (op.AGENT, 'b'), (op.SOURCE, 'harness')})
        self.assertEqual(op.attributes(traces(span=[kv('a', text('b'))]), 'traces'), set()); self.assertEqual(op.attributes(b'', 'traces'), set())

    def test_other_keys_can_be_given_and_a_value_that_is_not_a_string_is_none(self):
        keys = op.KEYS + (b'nobby.unit', b'nobby.memory.max')
        data = traces(resource=[kv(' Nobby.Unit ', text('agent-mail.service'))], span=[kv('nobby.memory.max', b'\x18\x05'), name()], link=[kv('nobby.other', text('x'))])   # int_value 5
        self.assertEqual(op.attributes(data, 'traces', keys), {(b'nobby.unit', 'agent-mail.service'), (b'nobby.memory.max', None), (op.AGENT, 'mail')})
        self.assertEqual(op.attributes(data, 'traces'), MAIL)                  # by default only KEYS

    def test_the_name_is_read_from_every_attribute_list_of_a_logs_request(self):
        for where in ('resource', 'scope', 'record'):
            self.assertEqual(op.attributes(logs(**{where: [name()]}), 'logs'), MAIL, where)

    def test_the_name_is_read_from_every_attribute_list_of_a_metrics_request(self):
        for where in ('resource', 'scope', 'metadata'):
            self.assertEqual(op.attributes(metrics(**{where: [name()]}), 'metrics'), MAIL, where)
        for kind, (_, _, exemplars) in POINTS.items():
            self.assertEqual(op.attributes(metrics(kind=kind, point=[name()]), 'metrics'), MAIL, kind)
            if exemplars: self.assertEqual(op.attributes(metrics(kind=kind, exemplar=[name()]), 'metrics'), MAIL, kind + ' exemplar')

    def test_a_request_is_read_by_the_tree_of_its_own_signal(self):
        # a span's attributes are field 9 and a log record's are field 6: one read as the other has no attribute there
        self.assertEqual(op.attributes(traces(span=[name()]), 'logs'), set()); self.assertEqual(op.attributes(logs(record=[name()]), 'traces'), set())

    def test_a_key_is_compared_without_case_and_surrounding_whitespace_and_no_other_key_is_read(self):
        for key in ('GEN_AI.AGENT.NAME', ' gen_ai.agent.name\n', 'Gen_AI.Agent.Name'):
            self.assertEqual(op.attributes(traces(span=[name(key=key)]), 'traces'), MAIL, key)
        self.assertEqual(op.attributes(traces(span=[name('x', ' NOBBY.Source ')]), 'traces'), {(op.SOURCE, 'x')})
        for key in ('gen_ai.agent.id', 'gen_ai_agent_name', 'x.gen_ai.agent.name', 'gen_ai.agent.name.x', ''):
            self.assertEqual(op.attributes(traces(span=[name(key=key)]), 'traces'), set(), key)

    def test_a_value_that_is_no_string_is_none_and_a_key_inside_a_value_is_not_an_attribute(self):
        for value in (num(3, 7), num(2, 1), b'\x21' + b'\x00' * 8, ld(7, b'mail'), ld(5, ld(1, text('mail'))), b'', text(b'\xff\xfe')):
            self.assertEqual(op.attributes(traces(span=[kv('gen_ai.agent.name', value)]), 'traces'), {(op.AGENT, None)}, value)
        self.assertEqual(op.attributes(traces(span=[kv('gen_ai.agent.name')]), 'traces'), {(op.AGENT, None)})          # no value field
        nested = ld(6, ld(1, name('news')))                                     # AnyValue.kvlist_value with one KeyValue
        self.assertEqual(op.attributes(traces(span=[kv('tool.arguments', nested)]), 'traces'), set())
        self.assertEqual(op.attributes(logs(), 'logs'), set())                  # the body of a log record is an AnyValue too

    def test_the_same_attribute_many_times_is_one(self):
        self.assertEqual(op.attributes(traces(span=[name()] * 5000, spans=3), 'traces'), MAIL)

    def test_a_field_it_does_not_know_is_skipped_at_every_level_whatever_its_wire_type(self):
        extra = num(99, 300) + b'\xb9\x06' + b'\x00' * 8 + b'\xbd\x06' + b'\x00' * 4 + ld(100, b'anything, also \x0a\x0b not a message')
        whole = traces(span=[name()])
        inner = ld(1, b''.join(ld(1, a) for a in [name()]) + extra)             # a resource with fields after its attributes
        for body in (extra + whole + extra, ld(1, extra + inner + ld(2, extra + ld(2, extra + ld(9, name() + extra))))):
            self.assertEqual(op.attributes(body, 'traces'), MAIL)
        self.assertEqual(op.attributes(ld(1, num(1, 5) + num(2, 5)), 'traces'), set())      # a message field sent as a varint is not entered

    def test_a_message_field_that_occurs_twice_is_read_both_times(self):
        # a parser merges two occurrences of one message field: both resources' attributes are the resource's
        body = ld(1, ld(1, ld(1, kv('a', text('b')))) + ld(1, ld(1, name())))
        self.assertEqual(op.attributes(body, 'traces'), MAIL)

class Refused(unittest.TestCase):
    def bad(self, body, signal='traces'):
        with self.assertRaises(op.Malformed, msg=body[:40]): op.attributes(body, signal)

    def test_an_attribute_a_last_wins_parser_would_read_differently_is_refused(self):
        key, other = ld(1, b'gen_ai.agent.name'), ld(1, b'x')
        self.bad(traces(span=[key + other + ld(2, text('mail'))]))              # two keys, the checked one first
        self.bad(traces(span=[other + key + ld(2, text('mail'))]))              # and last
        self.bad(traces(span=[key + ld(2, text('news')) + ld(2, text('mail'))]))                # two values
        self.bad(traces(span=[kv('gen_ai.agent.name', text('news') + text('mail'))]))           # one value with two strings
        self.bad(traces(span=[kv('gen_ai.agent.name', ld(7, b'x') + text('mail'))]))            # bytes, then a string
        self.bad(logs(record=[kv('nobby.source', text('a') + text('harness'))]), 'logs')
        # the same shapes under a key that is not checked are not this module's to judge
        self.assertEqual(op.attributes(traces(span=[other + other + ld(2, text('a')) + ld(2, text('b'))]), 'traces'), set())

    def test_a_body_that_is_not_a_readable_message_is_refused(self):
        whole = traces(resource=[name()], span=[name()], event=[name()])
        for body in (b'\x0b', b'\x0c', b'\x0e', b'\x0f',                        # wire types 3, 4, 6 and 7
                     b'\x02\x00', b'\x00',                                      # field number 0
                     b'\x0a\x05abc', b'\x0a', b'\x08', b'\x09\x00', b'\x0d\x00',            # a length, a varint and a fixed value past the end
                     b'\x0a' + b'\xff' * 11 + b'\x01', b'\xff' * 12,            # a varint longer than 10 bytes
                     ld(1, ld(1, b'\x0a\x7f')), ld(1, ld(2, ld(2, b'\x4a\x05ab')))):         # a field longer than the message it is in
            self.bad(body)
        for body in (whole + b'\x0a', whole[:-1]): self.bad(body)

    def test_every_prefix_of_a_request_is_read_or_refused_and_nothing_else_is_raised(self):
        for signal, whole in (('traces', traces(resource=[name()], scope=[name()], span=[name()], event=[name()], link=[name()])),
                              ('logs', logs(resource=[name()], record=[name()])), ('metrics', metrics(metadata=[name()], kind='histogram', point=[name()], exemplar=[name()]))):
            read = 0
            for n in range(len(whole) + 1):
                try: op.attributes(whole[:n], signal); read += 1
                except op.Malformed: pass
            self.assertGreater(read, 1); self.assertLess(read, len(whole) // 2, signal)

    def test_three_thousand_altered_requests_are_each_read_or_refused(self):
        rnd = random.Random(46)
        seeds = [traces(resource=[name()], scope=[name()], span=[name(), kv('n', num(3, 5))], event=[name()], link=[name()]), logs(record=[name()]),
                 metrics(kind='exponential_histogram', point=[name()], exemplar=[name()])]
        read = refused = 0
        for i in range(3000):
            b = bytearray(seeds[i % 3]); signal = ('traces', 'logs', 'metrics')[i % 3]
            for _ in range(rnd.randint(1, 4)):
                how, at = rnd.randrange(4), rnd.randrange(len(b))
                if how == 0: b[at] = rnd.randrange(256)
                elif how == 1: del b[at]
                elif how == 2: b.insert(at, rnd.randrange(256))
                else: b[at] ^= 1 << rnd.randrange(8)
            try:
                got = op.attributes(bytes(b), signal); read += 1
                self.assertTrue(all(k in op.KEYS and (v is None or isinstance(v, str)) for k, v in got))
            except op.Malformed: refused += 1
        self.assertGreater(read, 100); self.assertGreater(refused, 100)

class Cost(unittest.TestCase):
    MOST = 4 * 1024 * 1024
    def test_a_request_of_four_mebibytes_in_its_most_expensive_forms_is_read_in_seconds(self):
        attribute, hit = ld(9, kv('a', text('b'))), ld(9, name('m'))
        for what, spans in (('one span with 419,000 attributes', ld(2, attribute * (self.MOST // len(attribute)))), ('2.1 million empty spans', ld(2, b'') * (self.MOST // 2)),
                            ('1 million spans of one field', ld(2, num(7, 1)) * (self.MOST // 4)), ('161,000 attributes with the checked key', ld(2, hit * (self.MOST // len(hit))))):
            body = ld(1, ld(2, spans)); t = time.monotonic()
            got = op.attributes(body, 'traces')
            self.assertLess(time.monotonic() - t, 20, what); self.assertLessEqual(len(got), 1, what)

try:
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
    from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
    from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2
except ImportError: trace_service_pb2 = None

@unittest.skipIf(trace_service_pb2 is None, 'python3-opentelemetry-proto is not installed')
class Schema(unittest.TestCase):
    def tree(self, d, seen=()):
        out = {}
        for f in d.fields:
            if f.message_type is None: continue
            full = f.message_type.full_name
            if full == 'opentelemetry.proto.common.v1.KeyValue': out[f.number] = op.A
            elif full != 'opentelemetry.proto.common.v1.AnyValue' and full not in seen:
                sub = self.tree(f.message_type, seen + (d.full_name,))
                if sub: out[f.number] = sub
        return out

    def test_the_trees_are_every_path_to_a_key_value_in_the_installed_opentelemetry_proto(self):
        self.assertEqual(op.TREES['traces'], self.tree(trace_service_pb2.ExportTraceServiceRequest.DESCRIPTOR))
        self.assertEqual(op.TREES['logs'], self.tree(logs_service_pb2.ExportLogsServiceRequest.DESCRIPTOR))
        self.assertEqual(op.TREES['metrics'], self.tree(metrics_service_pb2.ExportMetricsServiceRequest.DESCRIPTOR))

    def test_what_the_library_encodes_is_read(self):
        r = trace_service_pb2.ExportTraceServiceRequest(); rs = r.resource_spans.add()
        a = rs.resource.attributes.add(); a.key = 'gen_ai.agent.name'; a.value.string_value = 'mail'
        s = rs.scope_spans.add().spans.add(); s.name = 'chat'; e = s.events.add().attributes.add(); e.key = 'nobby.source'; e.value.int_value = 3
        self.assertEqual(op.attributes(r.SerializeToString(), 'traces'), {(op.AGENT, 'mail'), (op.SOURCE, None)})

if __name__ == '__main__':
    unittest.main()
