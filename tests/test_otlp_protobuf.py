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

PAIRS = [('gen_ai.agent.name', 'mail'), ('nobby.unit', 'agent-mail.service'), ('nobby.network.limited', True), ('nobby.memory.max', 1073741824)]
def records(pairs=PAIRS): return b''.join(ld(1, op.key_value(k, v)) for k, v in pairs)

class Add(unittest.TestCase):
    """add(): resource attributes appended to the bytes of each Resource (docs/design/span-context.md, step 3).
    Here against this file's encoder; AddDecoded compares the result with the reference parser where it is installed."""
    def test_a_key_value_is_a_string_a_bool_or_a_non_negative_integer(self):
        self.assertEqual(op.key_value('k', 'v'), ld(1, b'k') + ld(2, ld(1, b'v')))
        self.assertEqual(op.key_value('k', True), ld(1, b'k') + ld(2, num(2, 1))); self.assertEqual(op.key_value('k', False), ld(1, b'k') + ld(2, num(2, 0)))
        self.assertEqual(op.key_value('k', 300), ld(1, b'k') + ld(2, num(3, 300))); self.assertEqual(op.key_value('k', 0), ld(1, b'k') + ld(2, num(3, 0)))
        self.assertEqual(op.key_value('k', 'é'), ld(1, b'k') + ld(2, ld(1, 'é'.encode())))
        for bad in (-1, 1 << 63):
            with self.assertRaises(ValueError): op.key_value('k', bad)

    def test_the_records_are_appended_to_the_resource_and_every_other_byte_is_copied(self):
        for make in (traces, logs, metrics):
            had = [kv('service.name', text('x'))]
            data = make(resource=had)
            got = op.add(data, PAIRS)
            # the Resource* is: Resource{service.name, then the records}, then what followed the Resource
            inner = next(f for f in op._whole(data, 0, len(data)) if f[0] == 10); a, b = inner[2], inner[3]
            res = next(f for f in op._whole(data, a, b) if f[0] == 10)
            want = ld(1, ld(1, data[res[2]:res[3]] + records()) + data[res[3]:b])
            self.assertEqual(got, want, make.__name__)

    def test_a_resource_star_with_no_resource_gets_one_and_an_empty_resource_gets_the_records(self):
        scope = ld(2, ld(2, ld(5, b'chat')))
        self.assertEqual(op.add(ld(1, scope), PAIRS), ld(1, scope + ld(1, records())))
        self.assertEqual(op.add(ld(1, ld(1, b'') + scope), PAIRS), ld(1, ld(1, records()) + scope))
        self.assertEqual(op.add(ld(1, b''), PAIRS), ld(1, ld(1, records())))

    def test_each_resource_star_is_changed_and_other_top_level_fields_and_unknown_fields_are_copied(self):
        one, two = ld(1, ld(1, ld(1, kv('a', text('b')))) + num(9, 7)), ld(1, ld(2, b'x') + ld(1, b'') + ld(15, b'later'))
        data = num(7, 1) + one + ld(3, b'unknown') + two + b'\x4d\x01\x02\x03\x04' + b'\x51' + b'\x08' * 8      # fixed32 field 9, fixed64 field 10
        got = op.add(data, PAIRS)
        self.assertEqual(got, num(7, 1) + ld(1, ld(1, ld(1, kv('a', text('b'))) + records()) + num(9, 7)) + ld(3, b'unknown')
                         + ld(1, ld(2, b'x') + ld(1, records()) + ld(15, b'later')) + b'\x4d\x01\x02\x03\x04' + b'\x51' + b'\x08' * 8)

    def test_a_key_the_resource_states_is_not_added_whatever_its_case_and_in_whichever_of_several_resource_fields(self):
        data = ld(1, ld(1, ld(1, kv(' NOBBY.Unit ', text('agent-mail.service')))) + ld(2, b'') + ld(1, ld(1, kv('gen_ai.agent.name', text('mail')))))
        rest = [p for p in PAIRS if p[0] not in ('nobby.unit', 'gen_ai.agent.name')]
        self.assertEqual(op.add(data, PAIRS), ld(1, ld(1, ld(1, kv(' NOBBY.Unit ', text('agent-mail.service')))) + ld(2, b'')
                                                 + ld(1, ld(1, kv('gen_ai.agent.name', text('mail'))) + records(rest))))       # the last Resource field gets them
        all_ = ld(1, ld(1, b''.join(ld(1, kv(k, text('x'))) for k, _ in PAIRS)))
        self.assertEqual(op.add(all_, PAIRS), all_)                             # nothing to add: the same bytes

    def test_nothing_to_add_and_an_empty_body_are_returned_as_they_are_and_too_many_resources_gets_none(self):
        data = traces(resource=[kv('a', text('b'))])
        self.assertEqual(op.add(data, []), data); self.assertEqual(op.add(b'', PAIRS), b''); self.assertEqual(op.add(num(3, 1), PAIRS), num(3, 1))
        many = ld(1, b'') * 4
        self.assertIsNone(op.add(many, PAIRS, most=3)); self.assertEqual(op.add(many, PAIRS, most=4), ld(1, ld(1, records())) * 4)
        self.assertEqual(op.RESOURCES, 1024)

    def test_a_length_of_128_bytes_or_more_is_written_as_a_longer_varint(self):
        data = ld(1, ld(1, ld(1, kv('k', text('v' * 100)))) + ld(15, b'y' * 50))           # the Resource is under 128 bytes before
        got = op.add(data, [('long', 'z' * 300)])
        self.assertEqual(got, ld(1, ld(1, ld(1, kv('k', text('v' * 100))) + ld(1, op.key_value('long', 'z' * 300))) + ld(15, b'y' * 50)))
        self.assertEqual(op.attributes(got, 'traces', (b'long',)), {(b'long', 'z' * 300)})

    def test_a_body_that_cannot_be_read_is_malformed(self):
        for bad in (b'\x0a\x05ab', b'\x0a', b'\x0b', b'\x00\x00', ld(1, b'\x0a\x09a'), ld(1, ld(1, b'\x0a\x7f')), b'\x0a' + b'\xff' * 11):
            with self.assertRaises(op.Malformed, msg=bad): op.add(bad, PAIRS)

    def test_the_result_is_read_by_attributes_with_the_added_values(self):
        for make, signal in ((traces, 'traces'), (logs, 'logs'), (metrics, 'metrics')):
            got = op.add(make(), [('nobby.unit', 'agent-mail.service'), ('nobby.memory.max', 5)])
            self.assertEqual(op.attributes(got, signal, (b'nobby.unit', b'nobby.memory.max')), {(b'nobby.unit', 'agent-mail.service'), (b'nobby.memory.max', None)})

    def test_a_malformed_body_after_the_first_resource_is_malformed_and_not_half_changed(self):
        for bad in (ld(1, b'') + b'\x0a\x05ab', ld(1, ld(1, b'')) + ld(1, b'\x0a\x09a'), ld(1, b'') * 3 + b'\x0b'):
            with self.assertRaises(op.Malformed, msg=bad): op.add(bad, PAIRS)

    def test_a_request_of_4_mib_is_changed_in_under_twenty_seconds(self):
        attribute = ld(9, kv('k' * 8, text('v' * 8)))
        for what, data in (('one resource with many spans', ld(1, ld(1, b'') + ld(2, ld(2, attribute * (4 * 1024 * 1024 // len(attribute)))))),
                           ('1,024 resources', ld(1, ld(1, ld(1, kv('a', text('b')))) + ld(2, b'x' * 4000)) * 1024)):
            t = time.monotonic(); got = op.add(data, PAIRS)
            self.assertLess(time.monotonic() - t, 20, what); self.assertGreater(len(got), len(data))

class HasRunSpan(unittest.TestCase):
    """has_run_span(): whether a traces request has a span with the IDs a run span has, its span ID the first 8
    bytes of its trace ID (issue 89, and for every unit and sender from commit c07a86b on)."""
    T = bytes(range(0xa0, 0xb0)); S = T[:8]
    def request(self, *spans): return ld(1, ld(1, ld(1, kv('service.name', text('x')))) + ld(2, ld(1, ld(1, b'scope')) + b''.join(ld(2, s) for s in spans)))
    def one(self, trace, span, more=b''): return ld(1, trace) + ld(2, span) + ld(5, b'name') + more

    def test_it_is_true_for_a_span_whose_span_id_is_the_first_half_of_its_trace_id_whatever_the_trace(self):
        self.assertTrue(op.has_run_span(self.request(self.one(b'\x01' * 16, b'\x02' * 8), self.one(self.T, self.S))))
        self.assertTrue(op.has_run_span(self.request(self.one(self.T, self.S)) + self.request()))
        other = bytes(range(16)); self.assertTrue(op.has_run_span(self.request(self.one(other, other[:8]))))      # the run of any unit
        for trace, span in ((self.T, b'\x02' * 8), (b'\x01' * 16, self.S), (self.T, self.T[8:]), (self.T, self.T[1:9]), (b'', b''), (self.S, self.S), (self.T, self.S[:4]), (self.T, b'')):
            self.assertFalse(op.has_run_span(self.request(self.one(trace, span))), (trace, span))
        self.assertFalse(op.has_run_span(self.request(self.one(self.T, b'\x02' * 8), self.one(b'\x01' * 16, self.S))))     # the IDs of two spans
        self.assertFalse(op.has_run_span(b'')); self.assertFalse(op.has_run_span(self.request()))

    def test_of_an_id_given_twice_in_a_span_the_last_is_compared_as_a_parser_keeps_it(self):
        self.assertTrue(op.has_run_span(self.request(ld(1, b'\x01' * 16) + self.one(self.T, self.S))))
        self.assertFalse(op.has_run_span(self.request(self.one(self.T, self.S) + ld(2, b'\x02' * 8))))

    def test_ids_in_an_event_or_a_link_are_not_a_spans(self):
        link = ld(13, ld(1, self.T) + ld(2, self.S))
        self.assertFalse(op.has_run_span(self.request(self.one(b'\x01' * 16, b'\x02' * 8, link))))

    def test_a_body_that_cannot_be_read_is_malformed_and_4_mib_takes_no_list(self):
        for bad in (b'\x0a\x05ab', b'\x0a', ld(1, b'\x12\x09a')):
            with self.assertRaises(op.Malformed, msg=bad): op.has_run_span(bad)
        import tracemalloc
        data = ld(1, ld(2, ld(2, b'') * (2 * 1024 * 1024 - 16)))                 # 2 million empty spans
        tracemalloc.start()
        try: self.assertFalse(op.has_run_span(data)); peak = tracemalloc.get_traced_memory()[1]
        finally: tracemalloc.stop()
        self.assertLess(peak, 64 * 1024)

class Memory(unittest.TestCase):
    """What add() allocates for a request of the largest size the telemetry proxy accepts (issue 87). The service has
    MemoryMax=256M. Through commit 42e0e4b add() made a list of every field before it compared the number of
    resources with its limit: 453 MB for the first body here."""
    MOST = 4 * 1024 * 1024
    BOUND = 16 * 1024 * 1024                # the output, one copy of one Resource* message, and the pieces before they are joined
    def peak(self, data, pairs=PAIRS):
        import tracemalloc
        tracemalloc.start()
        try: got = op.add(data, pairs); return got, tracemalloc.get_traced_memory()[1]
        finally: tracemalloc.stop()

    def test_more_resources_than_the_limit_is_refused_before_anything_is_built(self):
        got, peak = self.peak(b'\x0a\x00' * (self.MOST // 2))                 # 2.1 million empty Resource* messages
        self.assertIsNone(got); self.assertLess(peak, 64 * 1024)
        got, peak = self.peak(ld(1, ld(1, b'')) * 1025 + b'\x12\x00' * 1000000)
        self.assertIsNone(got); self.assertLess(peak, 64 * 1024)

    def test_no_shape_of_a_4_mib_request_takes_more_than_the_bound(self):
        one = ld(1, kv('k', text('v')))
        shapes = {'1,024 empty resources, then 2 million fields it does not know': b'\x0a\x00' * 1024 + b'\x12\x00' * ((self.MOST - 2048) // 2),
                  'one Resource* with 2 million empty Resource fields': ld(1, b'\x0a\x00' * ((self.MOST - 8) // 2)),
                  'one Resource with 800,000 attributes': ld(1, ld(1, one * ((self.MOST - 16) // len(one)))),
                  'one Resource with 260,000 attributes whose keys differ': ld(1, ld(1, b''.join(ld(1, kv(f'k{n:06d}', text('v'))) for n in range(260000)))),
                  'one Resource* with one field of 4 MiB': ld(1, ld(1, b'') + ld(2, b'x' * (self.MOST - 32))),
                  '1,024 resources of 4 KiB': ld(1, ld(1, one) + ld(15, b'x' * 4000)) * 1024,
                  '2 million top-level fields that are not length-delimited': num(3, 1) * (self.MOST // 2),
                  'every key of the pairs stated, 100,000 times': ld(1, ld(1, b''.join(ld(1, kv(k, text('x'))) for k, _ in PAIRS) * 20000))}
        for what, data in shapes.items():
            self.assertLessEqual(len(data), self.MOST + 4096, what)
            got, peak = self.peak(data)
            self.assertIsNotNone(got, what); self.assertLess(peak, self.BOUND, f'{what}: {peak / 1e6:.1f} MB')

    def test_the_time_for_those_shapes_is_under_twenty_seconds(self):
        for data in (b'\x0a\x00' * 1024 + b'\x12\x00' * ((self.MOST - 2048) // 2), ld(1, b'\x0a\x00' * ((self.MOST - 8) // 2))):
            t = time.monotonic(); op.add(data, PAIRS); self.assertLess(time.monotonic() - t, 20)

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

@unittest.skipIf(trace_service_pb2 is None, 'python3-opentelemetry-proto is not installed')
class AddDecoded(unittest.TestCase):
    """What add() returns, parsed by python3-opentelemetry-proto: the message is the one sent with the attributes on each resource."""
    def added(self, resource):
        return [(a.key, a.value.WhichOneof('value'), getattr(a.value, a.value.WhichOneof('value'))) for a in resource.attributes]
    WANT = [('gen_ai.agent.name', 'string_value', 'mail'), ('nobby.unit', 'string_value', 'agent-mail.service'), ('nobby.network.limited', 'bool_value', True),
            ('nobby.memory.max', 'int_value', 1073741824)]

    def check(self, request, lists):
        sent = request.SerializeToString()
        got = type(request)(); got.ParseFromString(op.add(sent, PAIRS))
        want = type(request)(); want.ParseFromString(sent)
        for rs in getattr(want, lists):
            there = {a.key.strip().lower() for a in rs.resource.attributes}
            for key, value in PAIRS:
                if key in there: continue
                a = rs.resource.attributes.add(); a.key = key
                if isinstance(value, bool): a.value.bool_value = value
                elif isinstance(value, int): a.value.int_value = value
                else: a.value.string_value = value
        self.assertEqual(got, want)
        return got

    def test_traces_with_several_resources_one_without_a_resource_and_one_that_states_a_key(self):
        r = trace_service_pb2.ExportTraceServiceRequest()
        rs = r.resource_spans.add(); a = rs.resource.attributes.add(); a.key = 'service.name'; a.value.string_value = 'agents'; rs.resource.dropped_attributes_count = 2; rs.schema_url = 'https://example.org/1'
        s = rs.scope_spans.add().spans.add(); s.name = 'chat'; s.trace_id = b'\x01' * 16; s.span_id = b'\x02' * 8; s.start_time_unix_nano = 1; s.end_time_unix_nano = 2 ** 63
        e = s.attributes.add(); e.key = 'gen_ai.usage.input_tokens'; e.value.int_value = 412; e = s.events.add(); e.name = 'x'; s.status.code = 2
        r.resource_spans.add().scope_spans.add().spans.add().name = 'no resource'
        rs = r.resource_spans.add(); a = rs.resource.attributes.add(); a.key = 'Nobby.Unit'; a.value.string_value = 'agent-mail.service'
        r.resource_spans.add()
        got = self.check(r, 'resource_spans')
        self.assertEqual(self.added(got.resource_spans[0].resource)[1:], self.WANT); self.assertEqual(self.added(got.resource_spans[1].resource), self.WANT)
        self.assertEqual([a[0] for a in self.added(got.resource_spans[2].resource)], ['Nobby.Unit', 'gen_ai.agent.name', 'nobby.network.limited', 'nobby.memory.max'])
        self.assertEqual(self.added(got.resource_spans[3].resource), self.WANT)

    def test_logs_and_metrics(self):
        r = logs_service_pb2.ExportLogsServiceRequest(); rl = r.resource_logs.add(); rec = rl.scope_logs.add().log_records.add(); rec.body.string_value = 'a line'; rec.severity_number = 9
        self.assertEqual(self.added(self.check(r, 'resource_logs').resource_logs[0].resource), self.WANT)
        r = metrics_service_pb2.ExportMetricsServiceRequest(); rm = r.resource_metrics.add(); a = rm.resource.attributes.add(); a.key = 'service.name'; a.value.string_value = 'x'
        m = rm.scope_metrics.add().metrics.add(); m.name = 'requests'; p = m.sum.data_points.add(); p.as_int = 5; p.time_unix_nano = 7; m.sum.is_monotonic = True
        self.assertEqual(self.added(self.check(r, 'resource_metrics').resource_metrics[0].resource)[1:], self.WANT)

    def test_two_resource_fields_in_one_resource_spans_are_merged_by_the_parser_with_the_records_once(self):
        data = ld(1, ld(1, ld(1, kv('a', text('1')))) + ld(1, ld(1, kv('b', text('2')))))
        got = trace_service_pb2.ExportTraceServiceRequest(); got.ParseFromString(op.add(data, PAIRS))
        self.assertEqual([a.key for a in got.resource_spans[0].resource.attributes], ['a', 'b'] + [k for k, _ in PAIRS])

    def test_requests_made_at_random_parse_to_the_request_with_the_attributes(self):
        rng = random.Random(83)
        for _ in range(200):
            r = trace_service_pb2.ExportTraceServiceRequest()
            for _ in range(rng.randrange(4)):
                rs = r.resource_spans.add()
                for _ in range(rng.randrange(4)):
                    a = rs.resource.attributes.add(); a.key = rng.choice(['service.name', 'gen_ai.agent.name', 'NOBBY.UNIT', 'k' * rng.randrange(1, 200), 'host.name'])
                    which = rng.randrange(4)
                    if which == 0: a.value.string_value = 'v' * rng.randrange(300)
                    elif which == 1: a.value.int_value = rng.randrange(-5, 1 << 40)
                    elif which == 2: a.value.bool_value = bool(rng.randrange(2))
                    else: a.value.array_value.values.add().double_value = rng.random()
                if rng.randrange(2): rs.schema_url = 'u' * rng.randrange(150)
                for _ in range(rng.randrange(3)):
                    ss = rs.scope_spans.add(); ss.scope.name = 's'
                    for _ in range(rng.randrange(4)):
                        s = ss.spans.add(); s.name = 'n' * rng.randrange(140); s.trace_id = rng.randbytes(16); s.span_id = rng.randbytes(8); s.start_time_unix_nano = rng.randrange(1 << 62)
                        for _ in range(rng.randrange(3)): e = s.attributes.add(); e.key = 'x'; e.value.string_value = 'y' * rng.randrange(200)
            self.check(r, 'resource_spans')

if __name__ == '__main__':
    unittest.main()
