# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The reader of a response's usage fields (nobby_harness/usage.py) and the two API modules'
parts of it. Nothing here opens a connection. BODIES holds response bodies as three model
services sent them on 2026-12-19, to one request each for a one-word reply: a hosted service in
the anthropic-messages format, a hosted service in the openai-chat format, and a model server
on one machine in the openai-chat format. In each the response ID and the fingerprint are
replaced; in the model server's, the path it reports as its model is replaced by another path,
the reasoning text by "x", and the middle events of a stream are left out. So these test that
the reader reads what those services sent that day, not what they send now, and not that
nobby-key-proxy.service puts the values on a span (tests/test_key_proxy.py)."""
import json, os, random, sys, time, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import usage
from nobby_harness.apis import anthropic_messages as anthropic, openai_chat as openai
ANY = usage.ANY

BODIES = {
    'anthropic_plain': b'{"model":"claude-haiku-4-5-20251001","id":"msg_example0000000000000001","type":"message","role":"assistant","content":[{"type":"text","text":"ready"}],"container":null,"stop_reason":"end_turn","stop_sequence":null,"stop_details":null,"usage":{"input_tokens":14,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"cache_creation":{"ephemeral_5m_input_tokens":0,"ephemeral_1h_input_tokens":0},"output_tokens":4,"service_tier":"standard","inference_geo":"not_available","speed":"standard"},"diagnostics":null}',
    'anthropic_stream': b'event: message_start\ndata: {"type":"message_start","message":{"model":"claude-haiku-4-5-20251001","id":"msg_example0000000000000002","type":"message","role":"assistant","content":[],"container":null,"stop_reason":null,"stop_sequence":null,"stop_details":null,"usage":{"input_tokens":14,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"cache_creation":{"ephemeral_5m_input_tokens":0,"ephemeral_1h_input_tokens":0},"output_tokens":1,"service_tier":"standard","inference_geo":"not_available","speed":"standard"},"diagnostics":null}   }\n\nevent: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}      }\n\nevent: ping\ndata: {"type": "ping"}\n\nevent: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"ready"}        }\n\nevent: content_block_stop\ndata: {"type":"content_block_stop","index":0  }\n\nevent: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn","stop_sequence":null,"stop_details":null,"container":null},"usage":{"input_tokens":14,"cache_creation_input_tokens":0,"cache_read_input_tokens":0,"output_tokens":4}               }\n\nevent: message_stop\ndata: {"type":"message_stop"     }\n\n',
    'deepseek_plain': b'{"id":"00000000-0000-4000-8000-000000000001","object":"chat.completion","created":1797723044,"model":"deepseek-flash","choices":[{"index":0,"message":{"role":"assistant","content":"ready"},"logprobs":null,"finish_reason":"stop"}],"usage":{"prompt_tokens":11,"completion_tokens":1,"total_tokens":12,"prompt_tokens_details":{"cached_tokens":0},"prompt_cache_hit_tokens":0,"prompt_cache_miss_tokens":11},"system_fingerprint":"fp_example"}',
    'deepseek_stream': b'data: {"id":"00000000-0000-4000-8000-000000000002","object":"chat.completion.chunk","created":1797723045,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"role":"assistant","content":""},"logprobs":null,"finish_reason":null}]}\n\ndata: {"id":"00000000-0000-4000-8000-000000000002","object":"chat.completion.chunk","created":1797723045,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"content":"ready"},"logprobs":null,"finish_reason":null}]}\n\ndata: {"id":"00000000-0000-4000-8000-000000000002","object":"chat.completion.chunk","created":1797723045,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"content":""},"logprobs":null,"finish_reason":"stop"}],"usage":{"prompt_tokens":11,"completion_tokens":1,"total_tokens":12,"prompt_tokens_details":{"cached_tokens":0},"prompt_cache_hit_tokens":0,"prompt_cache_miss_tokens":11}}\n\ndata: [DONE]\n\n',
    'deepseek_stream_usage': b'data: {"id":"00000000-0000-4000-8000-000000000003","object":"chat.completion.chunk","created":1797723046,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"role":"assistant","content":""},"logprobs":null,"finish_reason":null}],"usage":null}\n\ndata: {"id":"00000000-0000-4000-8000-000000000003","object":"chat.completion.chunk","created":1797723046,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"content":"ready"},"logprobs":null,"finish_reason":null}],"usage":null}\n\ndata: {"id":"00000000-0000-4000-8000-000000000003","object":"chat.completion.chunk","created":1797723046,"model":"deepseek-flash","system_fingerprint":"fp_example","choices":[{"index":0,"delta":{"content":""},"logprobs":null,"finish_reason":"stop"}],"usage":{"prompt_tokens":11,"completion_tokens":1,"total_tokens":12,"prompt_tokens_details":{"cached_tokens":0},"prompt_cache_hit_tokens":0,"prompt_cache_miss_tokens":11}}\n\ndata: [DONE]\n\n',
    'local_plain': b'{"choices":[{"finish_reason":"length","index":0,"message":{"role":"assistant","content":"","reasoning_content":"x"}}],"created":1797722577,"model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion","usage":{"completion_tokens":48,"prompt_tokens":10,"total_tokens":58,"prompt_tokens_details":{"cached_tokens":0}},"id":"chatcmpl-example-4","timings":{"cache_n":0,"prompt_n":10,"prompt_ms":39.597,"prompt_per_token_ms":3.9597,"prompt_per_second":252.54438467560672,"predicted_n":48,"predicted_ms":1056.808,"predicted_per_token_ms":22.48527659574468,"predicted_per_second":44.47354675589133}}',
    'local_stream': b'data: {"choices":[{"finish_reason":null,"index":0,"delta":{"role":"assistant","content":null}}],"created":1797722577,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722577,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722577,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722578,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722578,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":"length","index":0,"delta":{}}],"created":1797722578,"id":"chatcmpl-example-5","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk","timings":{"cache_n":9,"prompt_n":1,"prompt_ms":24.01,"prompt_per_token_ms":24.01,"prompt_per_second":41.649312786339024,"predicted_n":48,"predicted_ms":1055.205,"predicted_per_token_ms":22.451170212765955,"predicted_per_second":44.54110812590919}}\n\ndata: [DONE]\n\n',
    'local_stream_usage': b'data: {"choices":[{"finish_reason":null,"index":0,"delta":{"role":"assistant","content":null}}],"created":1797722578,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722578,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722578,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":null,"index":0,"delta":{"reasoning_content":"x"}}],"created":1797722579,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[{"finish_reason":"length","index":0,"delta":{}}],"created":1797722579,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk"}\n\ndata: {"choices":[],"created":1797722579,"id":"chatcmpl-example-6","model":"/srv/models/example-8b-q4.gguf","system_fingerprint":"b0000-example","object":"chat.completion.chunk","usage":{"completion_tokens":48,"prompt_tokens":10,"total_tokens":58,"prompt_tokens_details":{"cached_tokens":9}},"timings":{"cache_n":9,"prompt_n":1,"prompt_ms":23.157,"prompt_per_token_ms":23.157,"prompt_per_second":43.18348663471089,"predicted_n":48,"predicted_ms":1050.353,"predicted_per_token_ms":22.34793617021277,"predicted_per_second":44.74686129329854}}\n\ndata: [DONE]\n\n',
}

JSON, EVENTS = 'application/json', 'text/event-stream; charset=utf-8'

def read(module, kind, body, size=None):
    """The attributes a Reader gives for a body fed in chunks of `size` bytes."""
    r = usage.Reader(module, kind)
    for i in range(0, len(body), size or max(len(body), 1)): r.feed(body[i:i + (size or len(body))])
    return r.attributes()

def scan(body, wanted, size=None):
    s = usage.Scan(wanted)
    for i in range(0, len(body), size or max(len(body), 1)): s.feed(body[i:i + (size or len(body))])
    return s

class WhatThreeServicesSent(unittest.TestCase):
    EXPECTED = {
        'anthropic_plain': (anthropic, JSON, {'gen_ai.response.model': 'claude-haiku-4-5-20251001', 'gen_ai.response.id': 'msg_example0000000000000001', 'gen_ai.response.finish_reasons': ['end_turn'],
                                              'gen_ai.usage.input_tokens': 14, 'gen_ai.usage.output_tokens': 4, 'gen_ai.usage.cache_read.input_tokens': 0, 'gen_ai.usage.cache_creation.input_tokens': 0}),
        'anthropic_stream': (anthropic, EVENTS, {'gen_ai.response.model': 'claude-haiku-4-5-20251001', 'gen_ai.response.id': 'msg_example0000000000000002', 'gen_ai.response.finish_reasons': ['end_turn'],
                                                 'gen_ai.usage.input_tokens': 14, 'gen_ai.usage.output_tokens': 4, 'gen_ai.usage.cache_read.input_tokens': 0, 'gen_ai.usage.cache_creation.input_tokens': 0}),
        'deepseek_plain': (openai, JSON, {'gen_ai.response.model': 'deepseek-flash', 'gen_ai.response.id': '00000000-0000-4000-8000-000000000001', 'gen_ai.response.finish_reasons': ['stop'],
                                          'gen_ai.usage.input_tokens': 11, 'gen_ai.usage.output_tokens': 1, 'gen_ai.usage.cache_read.input_tokens': 0}),
        'deepseek_stream': (openai, EVENTS, {'gen_ai.response.model': 'deepseek-flash', 'gen_ai.response.id': '00000000-0000-4000-8000-000000000002', 'gen_ai.response.finish_reasons': ['stop'],
                                             'gen_ai.usage.input_tokens': 11, 'gen_ai.usage.output_tokens': 1, 'gen_ai.usage.cache_read.input_tokens': 0}),
        'deepseek_stream_usage': (openai, EVENTS, {'gen_ai.response.model': 'deepseek-flash', 'gen_ai.response.id': '00000000-0000-4000-8000-000000000003', 'gen_ai.response.finish_reasons': ['stop'],
                                                   'gen_ai.usage.input_tokens': 11, 'gen_ai.usage.output_tokens': 1, 'gen_ai.usage.cache_read.input_tokens': 0}),
        'local_plain': (openai, 'application/json; charset=utf-8', {'gen_ai.response.id': 'chatcmpl-example-4', 'gen_ai.response.finish_reasons': ['length'],
                                                                    'gen_ai.usage.input_tokens': 10, 'gen_ai.usage.output_tokens': 48, 'gen_ai.usage.cache_read.input_tokens': 0}),
        'local_stream': (openai, 'text/event-stream', {'gen_ai.response.id': 'chatcmpl-example-5', 'gen_ai.response.finish_reasons': ['length']}),
        'local_stream_usage': (openai, 'text/event-stream', {'gen_ai.response.id': 'chatcmpl-example-6', 'gen_ai.response.finish_reasons': ['length'],
                                                             'gen_ai.usage.input_tokens': 10, 'gen_ai.usage.output_tokens': 48, 'gen_ai.usage.cache_read.input_tokens': 9}),
    }

    def test_each_body_gives_the_same_attributes_whole_and_in_chunks_of_one_and_of_thirteen_bytes(self):
        self.assertEqual(set(BODIES), set(self.EXPECTED))
        for name, (module, kind, expected) in self.EXPECTED.items():
            for size in (None, 1, 13):
                self.assertEqual(read(module, kind, BODIES[name], size), expected, (name, size))

    def test_a_model_server_that_reports_a_file_path_as_its_model_has_no_model_on_the_span(self):
        self.assertIn(b'"model":"/srv/models/example-8b-q4.gguf"', BODIES['local_plain'])
        for name in ('local_plain', 'local_stream', 'local_stream_usage'):
            self.assertNotIn('gen_ai.response.model', read(*self.EXPECTED[name][:2], BODIES[name]))

    def test_a_stream_with_no_usage_has_no_token_counts_and_is_not_marked_unread_and_timings_is_not_read(self):
        self.assertIn(b'"timings"', BODIES['local_stream']); self.assertNotIn(b'"usage"', BODIES['local_stream'])
        got = read(openai, 'text/event-stream', BODIES['local_stream'])
        self.assertNotIn(usage.UNREAD, got); self.assertNotIn('gen_ai.usage.output_tokens', got)

    def test_the_messages_api_input_count_includes_the_tokens_read_from_and_written_to_the_cache(self):
        body = json.dumps({'id': 'm', 'model': 'x', 'stop_reason': 'end_turn', 'usage': {'input_tokens': 5, 'cache_read_input_tokens': 100, 'cache_creation_input_tokens': 20, 'output_tokens': 7}}).encode()
        got = read(anthropic, JSON, body)
        self.assertEqual((got['gen_ai.usage.input_tokens'], got['gen_ai.usage.cache_read.input_tokens'], got['gen_ai.usage.cache_creation.input_tokens'], got['gen_ai.usage.output_tokens']), (125, 100, 20, 7))

def paths_of(doc, at=()):
    """Every scalar of a parsed document -> [(path, value)], in document order, with ANY for a list's element."""
    if isinstance(doc, dict): return [x for k, v in doc.items() for x in paths_of(v, at + (k,))]
    if isinstance(doc, list): return [x for v in doc for x in paths_of(v, at + (ANY,))]
    return [(at, doc)]

def expected(doc, wanted):
    out = {}
    for path, value in paths_of(doc):
        if path not in wanted: continue
        if ANY in path:
            if len(out.setdefault(path, [])) < usage.MANY: out[path].append(value)
        else: out[path] = value
    return out

def document(rng, depth=0):
    """A random JSON value: keys and strings with quotes, backslashes, braces and non-ASCII text."""
    words = ['usage', 'id', 'model', 'a', 'b', 'choices', 'q"uote', 'back\\slash', 'br{ace', 'sq]uare', 'col:on', 'com,ma', 'né', '\u2028', 'tab\t', '']
    kind = rng.random()
    if depth > 5 or kind < 0.45:
        return rng.choice([rng.randint(-10 ** 6, 10 ** 12), rng.random() * 1e6, True, False, None, rng.choice(words), rng.choice(words) * rng.randint(0, 8), '{"usage":{"input_tokens":9}}'])
    if kind < 0.75: return {rng.choice(words): document(rng, depth + 1) for _ in range(rng.randint(0, 5))}
    return [document(rng, depth + 1) for _ in range(rng.randint(0, 5))]

class ScanAgainstTheStandardParser(unittest.TestCase):
    def test_for_generated_documents_the_scan_finds_what_json_loads_has_at_the_wanted_paths_at_every_chunk_size(self):
        rng = random.Random(20261219)
        for n in range(400):
            doc = document(rng)
            found = paths_of(doc)
            wanted = {p for p, v in found if isinstance(v, (int, float, bool, type(None))) or len(v.encode()) <= 40}
            wanted = set(rng.sample(sorted(wanted, key=repr), min(len(wanted), 6)))
            for dump in (json.dumps(doc), json.dumps(doc, indent=2, ensure_ascii=False)):
                body = dump.encode()
                for size in (None, 1, 3, 17):
                    s = scan(body, wanted, size)
                    self.assertIsNone(s.failed, (n, dump)); self.assertTrue(s.done or not isinstance(doc, (dict, list, str)), (n, dump))
                    if isinstance(doc, (dict, list)): self.assertEqual(s.found, expected(doc, wanted), (n, size, dump))

    def test_a_document_cut_short_at_any_byte_gives_only_values_the_whole_document_has(self):
        rng = random.Random(7)
        for n in range(60):
            doc = {'k': document(rng), 'usage': {'a': rng.randint(0, 99), 'b': [rng.randint(0, 9) for _ in range(3)]}}
            body, wanted = json.dumps(doc).encode(), {('usage', 'a'), ('usage', 'b', ANY)}
            whole = expected(doc, wanted)
            for cut in range(len(body)):
                s = scan(body[:cut], wanted)
                self.assertFalse(s.done, (n, cut))
                for path, value in s.found.items():
                    self.assertEqual(value, whole[path][:len(value)] if ANY in path else whole[path], (n, cut))

    def test_text_in_a_string_that_looks_like_the_usage_fields_is_not_read(self):
        inside = '{"usage":{"input_tokens":999,"output_tokens":999},"id":"forged","model":"forged"}\ndata: {"usage":{"prompt_tokens":999}}\n'
        body = json.dumps({'content': [{'type': 'text', 'text': inside}], 'id': 'real', 'model': 'm', 'usage': {'input_tokens': 2, 'output_tokens': 3}}).encode()
        got = read(anthropic, JSON, body)
        self.assertEqual((got['gen_ai.response.id'], got['gen_ai.usage.input_tokens'], got['gen_ai.usage.output_tokens']), ('real', 2, 3))
        event = b'data: ' + json.dumps({'id': 'real', 'model': 'm', 'choices': [{'delta': {'content': inside}, 'finish_reason': None}]}).encode() + b'\n\n'
        got = read(openai, EVENTS, event + b'data: [DONE]\n\n')
        self.assertEqual(got, {'gen_ai.response.id': 'real', 'gen_ai.response.model': 'm'})

    def test_the_last_of_two_members_with_one_key_is_the_value_as_json_loads_has_it(self):
        body = b'{"usage":{"a":1,"a":2},"usage":{"a":3}}'
        self.assertEqual(scan(body, {('usage', 'a')}).found, {('usage', 'a'): json.loads(body)['usage']['a']})

    def test_a_document_that_is_not_json_fails_and_what_follows_a_complete_document_is_ignored(self):
        for bad in (b'{"a":1,}', b'{"a" 1}', b'[1 2]', b'{"a":}', b'{,}', b']', b'}', b'[1,]', b'{"a":1 "b":2}', b'{a:1}', b'{"a":tru}', b'{"a":1e}', b'{"a":"\\q"}', b'<html>', b'[' * 40):
            s = scan(bad, {('a',)})
            self.assertTrue(s.failed, bad); self.assertFalse(s.done, bad)
        s = scan(b'{"a":1} {"a":2} garbage', {('a',)})
        self.assertEqual((s.failed, s.done, s.found), (None, True, {('a',): 1}))

    def test_nesting_past_the_limit_fails_and_nesting_at_the_limit_does_not(self):
        deep = lambda n: b'[' * n + b'1' + b']' * n
        self.assertIsNone(scan(deep(usage.DEPTH), set()).failed); self.assertTrue(scan(deep(usage.DEPTH), set()).done)
        self.assertEqual(scan(deep(usage.DEPTH + 1), set()).failed, 'ValueError')

class Limits(unittest.TestCase):
    def test_a_string_a_key_or_a_number_past_its_limit_is_not_kept_and_the_scan_goes_on(self):
        body = json.dumps({'id': 'i' * (usage.TEXT + 1), 'k' * (usage.KEY + 1): 5, 'n': int('9' * (usage.SCALAR + 1)), 'model': 'm' * usage.TEXT, 'last': 1}).encode()
        s = scan(body, {('id',), ('k' * (usage.KEY + 1),), ('n',), ('model',), ('last',)}, 5)
        self.assertEqual((s.failed, s.done, s.found), (None, True, {('model',): 'm' * usage.TEXT, ('last',): 1}))

    def test_at_most_sixteen_values_are_kept_for_a_path_through_an_array(self):
        s = scan(json.dumps({'choices': [{'finish_reason': str(i)} for i in range(40)]}).encode(), {('choices', ANY, 'finish_reason')})
        self.assertEqual(s.found, {('choices', ANY, 'finish_reason'): [str(i) for i in range(usage.MANY)]})

    def test_a_string_that_is_not_wanted_is_not_stored_whatever_its_length(self):
        s = usage.Scan({('id',)})
        s.feed(b'{"content":"'); self.assertIsNone(s.buf)
        for _ in range(64): s.feed(b'y' * 65536); self.assertIsNone(s.buf)
        s.feed(b'","id":"'); s.feed(b'z' * 100000)
        self.assertEqual((len(s.buf), s.long), (0, True))                 # a wanted string past TEXT bytes: what was kept is dropped
        s.feed(b'","id":"ok"}')
        self.assertEqual((s.done, s.found), (True, {('id',): 'ok'}))

    def test_four_mebibytes_of_text_are_scanned_in_under_a_second(self):
        body = json.dumps({'choices': [{'message': {'content': 'word ' * 838861}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 3, 'completion_tokens': 9}}).encode()
        self.assertGreater(len(body), 4 * 1024 * 1024)
        began = time.monotonic(); got = read(openai, JSON, body, 65536); took = time.monotonic() - began
        self.assertEqual((got['gen_ai.usage.input_tokens'], got['gen_ai.usage.output_tokens']), (3, 9)); self.assertLess(took, 1.0)

class EventStreamLines(unittest.TestCase):
    def test_lines_end_at_a_line_feed_with_or_without_a_carriage_return_across_chunks(self):
        lines = usage.Lines()
        self.assertEqual(lines.feed(b'data: a\r\nda'), [b'data: a']); self.assertEqual(lines.feed(b'ta: b\n\ndata'), [b'data: b', b''])
        self.assertEqual(lines.feed(b': c'), []); self.assertEqual(lines.feed(b'\n'), [b'data: c']); self.assertEqual(lines.skipped, 0)

    def test_a_line_longer_than_the_limit_is_passed_over_and_counted_and_the_next_line_is_read(self):
        lines = usage.Lines(most=10)
        self.assertEqual(lines.feed(b'x' * 8), []); self.assertEqual(lines.feed(b'x' * 8), []); self.assertEqual(len(lines.buf), 0)
        self.assertEqual(lines.feed(b'xxxx\nshort\n' + b'y' * 11 + b'\nend\n'), [b'short', b'end']); self.assertEqual(lines.skipped, 2)

class ReaderRules(unittest.TestCase):
    def test_only_json_and_event_stream_responses_are_read(self):
        for kind, reads in (('application/json', True), ('Application/JSON; charset=utf-8', True), ('application/problem+json', True), ('text/event-stream', True),
                            ('text/html', False), ('application/octet-stream', False), ('', False), (None, False)):
            r = usage.Reader(anthropic, kind); self.assertEqual(r.reads, reads, kind)
            r.feed(b'{"usage":{"input_tokens":1}}')
            if not reads: self.assertEqual(r.attributes(), {})

    def test_values_of_the_wrong_type_or_range_are_not_put_on_the_span(self):
        for value in ('12', -1, 1.5, True, None, 2 ** 53, [1], {'n': 1}):
            body = json.dumps({'id': 'i', 'model': 'm', 'usage': {'input_tokens': value, 'output_tokens': value}}).encode()
            got = read(anthropic, JSON, body)
            self.assertNotIn('gen_ai.usage.input_tokens', got, value); self.assertNotIn('gen_ai.usage.output_tokens', got, value); self.assertNotIn(usage.UNREAD, got, value)
        for bad in ('has space', 'new\nline', '', 'x' * 257, 7, None):
            self.assertNotIn('gen_ai.response.id', read(anthropic, JSON, json.dumps({'id': bad, 'model': 'm'}).encode()), bad)
        for bad in ('/srv/m.gguf', '~/m', './m', 'C:/m', 'a\\b', 'has space', 'x' * 129):
            self.assertNotIn('gen_ai.response.model', read(openai, JSON, json.dumps({'id': 'i', 'model': bad}).encode()), bad)
        self.assertEqual(read(openai, JSON, json.dumps({'model': 'vendor/model-1'}).encode()), {'gen_ai.response.model': 'vendor/model-1'})
        many = json.dumps({'choices': [{'finish_reason': f'r{i}'} for i in range(12)]}).encode()
        self.assertEqual(read(openai, JSON, many)['gen_ai.response.finish_reasons'], [f'r{i}' for i in range(8)])

    def test_a_body_that_cannot_be_read_gives_the_unread_attribute(self):
        self.assertEqual(read(anthropic, JSON, b'<html>upstream error</html>'), {usage.UNREAD: True})
        self.assertEqual(read(anthropic, JSON, b'{"id":"i","usage":{"input_tokens":3,,}}'), {'gen_ai.response.id': 'i', 'gen_ai.usage.input_tokens': 3, usage.UNREAD: True})
        self.assertEqual(read(anthropic, JSON, b'{"id":"i","content":[{"text":"cut sho'), {'gen_ai.response.id': 'i', usage.UNREAD: True})     # cut short before a count
        cut = read(anthropic, JSON, b'{"usage":{"input_tokens":3,"output_tokens":4},"content":[{"text":"cut sho')
        self.assertEqual(cut, {'gen_ai.usage.input_tokens': 3, 'gen_ai.usage.output_tokens': 4})                                           # cut short after the counts

    def test_an_event_stream_line_that_is_not_read_marks_the_span_only_when_no_count_was_found(self):
        long_line = b'data: {"choices":[{"delta":{"content":"' + b'x' * usage.LINE + b'"}}]}\n\n'
        counts = b'data: {"id":"i","choices":[],"usage":{"prompt_tokens":2,"completion_tokens":3}}\n\n'
        self.assertEqual(read(openai, EVENTS, long_line + b'data: [DONE]\n\n', 65536), {usage.UNREAD: True})
        self.assertEqual(read(openai, EVENTS, long_line + counts, 65536), {'gen_ai.response.id': 'i', 'gen_ai.usage.input_tokens': 2, 'gen_ai.usage.output_tokens': 3})
        self.assertEqual(read(openai, EVENTS, b'data: {not json}\n\n' + counts), {'gen_ai.response.id': 'i', 'gen_ai.usage.input_tokens': 2, 'gen_ai.usage.output_tokens': 3})
        self.assertEqual(read(openai, EVENTS, b'data: {not json}\n\n'), {usage.UNREAD: True})
        self.assertEqual(read(openai, EVENTS, b': comment\nevent: x\ndata: [1, 2]\ndata:\n\n'), {})

    def test_events_of_the_wrong_shape_do_not_raise(self):
        for event in ({'type': 'message_start', 'message': 'text'}, {'type': 'message_start', 'message': {'usage': [1]}}, {'type': 'message_delta', 'delta': 5, 'usage': 'x'},
                      {'choices': 'text', 'usage': 7}, {'choices': [1, None, {'finish_reason': {'a': 1}}], 'usage': {'prompt_tokens_details': 3}}):
            for module in (anthropic, openai):
                got = read(module, EVENTS, b'data: ' + json.dumps(event).encode() + b'\n\n')
                self.assertNotIn(usage.UNREAD, got, event)

    def test_feed_and_attributes_do_not_raise_when_the_api_module_does(self):
        class Broken:
            USAGE_PATHS = (('id',),)
            def usage_event(doc, found): raise RuntimeError('x')
            def usage_fields(found): raise RuntimeError('x')
        self.assertEqual(read(Broken, EVENTS, b'data: {"id":"i"}\n\n'), {usage.UNREAD: True})
        self.assertEqual(read(Broken, JSON, b'{"id":"i"}'), {usage.UNREAD: True})

if __name__ == '__main__': unittest.main()
