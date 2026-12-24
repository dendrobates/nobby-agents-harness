# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The attributes the harness has for an agent unit, and the rule for a request that states one
(nobby_harness/span_context.py, docs/design/span-context.md). `systemctl show` is a function of the
test and the allowlists are files in a temporary directory: these test what is derived from a
unit's properties, not that systemd reports them."""
import os, sys, tempfile, unittest
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import __version__, agent_config, peer, run_span, span_context as sc
import systemd_mock

RUN = '5c1d0c0e2a9b4b6f8f0d3a1b2c4d5e6f'
SANDBOX = '{ path=/usr/libexec/nobby-agents-harness/sandbox ; argv[]=/usr/libexec/nobby-agents-harness/sandbox %s-- /usr/bin/true ; ignore_errors=no }'
def sender(agent='mail', run=RUN, unit=None):
    unit = unit or f'agent-{agent}.service'
    return peer.Peer(unit, agent, 980, f'/system.slice/{unit}', run)

class Values(unittest.TestCase):
    def setUp(self):
        self.hosts = tempfile.mkdtemp(prefix='nobby-span-context-test-'); self.addCleanup(__import__('shutil').rmtree, self.hosts)
        self.shown, self.reads, self.now, self.lists = {'ExecStart': SANDBOX % '', 'TriggeredBy': 'agent-mail.timer', 'Restart': 'no', 'Environment': '', 'MemoryMax': 'infinity', 'IPAddressDeny': ''}, [], 1000.0, {}
        # ExecStart of self.shown, in the form `systemctl show` prints, is what busctl gives for every unit
        self.addCleanup(setattr, agent_config, 'commands', agent_config.commands); agent_config.commands = lambda unit, timeout=None: systemd_mock.commands_of(self.shown.get('ExecStart'))
        def show(unit, *properties): self.reads.append((unit, properties)); return dict(self.shown)
        def read(agent, path): return self.lists[agent]
        self.context = sc.Context(show=show, hosts=self.hosts, read=read, clock=lambda: self.now)
    def of(self, *a, **k): return self.context.of(sender(*a, **k))
    def allowlist(self, agent, watch=0, n=3, text='x'):
        with open(os.path.join(self.hosts, f'{agent}.conf'), 'w') as f: f.write(text)
        self.lists[agent] = (watch, n)

    def test_a_scheduled_agent_with_nothing_set_has_the_name_the_unit_the_run_id_the_version_the_mode_and_an_open_network(self):
        values, unknown = self.of()
        self.assertEqual(list(values.items()), [('gen_ai.agent.name', 'mail'), ('nobby.unit', 'agent-mail.service'), ('nobby.run_id', RUN), ('nobby.version', __version__),
                                                ('nobby.agent.mode', 'scheduled'), ('nobby.network.limited', False)])
        self.assertEqual(unknown, frozenset())
        self.assertEqual(self.reads, [('agent-mail.service', sc.PROPERTIES)])

    def test_each_property_gives_its_attribute_by_the_rules_of_the_run_span(self):
        self.shown = {'ExecStart': SANDBOX % '--daemon --model claude --model local --ro /srv ', 'TriggeredBy': '', 'Restart': 'always', 'Environment': 'NOBBY_AGENT=mail "NOBBY_AGENT_KIND=hermes" X=1',
                      'MemoryMax': '2147483648', 'IPAddressDeny': '0.0.0.0/0 ::/0'}
        self.allowlist('mail', n=4)
        values, unknown = self.of()
        self.assertEqual({k: values[k] for k in sc.READ}, {'nobby.agent.kind': 'hermes', 'nobby.agent.mode': 'daemon', 'nobby.model.service': 'claude,local',
                                                           'nobby.network.limited': True, 'nobby.memory.max': 2147483648, 'nobby.network.allowed_hosts': 4})
        self.assertEqual(list(values), [k for k in sc.ORDER]); self.assertEqual(unknown, frozenset())
        for value in ('Bad Kind', '', '-x'):                                # a kind that is not one is left out, as on the run span
            self.shown['Environment'] = f'"NOBBY_AGENT_KIND={value}"'
            self.assertNotIn('nobby.agent.kind', self.of(run='a' * 32)[0]); self.context.known.clear()
        self.shown.update(ExecStart='{ path=/usr/bin/true ; argv[]=/usr/bin/true ; ignore_errors=no }', MemoryMax=str(run_span.UNSET))
        values = self.of(run='b' * 32)[0]
        for key in ('nobby.model.service', 'nobby.memory.max'): self.assertNotIn(key, values, key)
        self.assertEqual(values['nobby.agent.mode'], 'daemon')                 # no sandbox, nothing starts it and it restarts (issue 119)
        for started, restart, mode in (('agent-mail.timer agent-mail.path', 'no', 'scheduled'), ('agent-mail.path', 'no', 'triggered'), ('', 'no', 'manual')):
            self.shown.update(TriggeredBy=started, Restart=restart); self.context.known.clear()
            self.assertEqual(self.of(run='c' * 32)[0]['nobby.agent.mode'], mode)

    def test_a_failed_read_leaves_the_first_four_names_the_rest_unknown_and_is_retried(self):
        self.shown = {}
        values, unknown = self.of()
        self.assertEqual(list(values), ['gen_ai.agent.name', 'nobby.unit', 'nobby.run_id', 'nobby.version']); self.assertEqual(unknown, frozenset(sc.READ))
        self.context.show = lambda unit, *p: 1 / 0                          # and one that raises
        self.assertEqual(self.of()[1], frozenset(sc.READ))
        self.context.show = lambda unit, *p: {'TriggeredBy': '', 'Restart': 'no', 'IPAddressDeny': ''}
        self.assertEqual(self.of()[1], frozenset(sc.READ))                  # the properties, and busctl gave no commands: self.shown has no ExecStart
        self.shown = {'ExecStart': SANDBOX % ''}
        self.assertEqual(self.of()[1], frozenset())

    def test_the_properties_are_read_once_for_a_unit_and_invocation_id_and_not_kept_without_one(self):
        for _ in range(3): self.of()
        self.of(run='a' * 32); self.of('news'); self.of('news')
        self.assertEqual([u for u, _ in self.reads], ['agent-mail.service', 'agent-mail.service', 'agent-news.service'])
        values, unknown = self.of(run=None)
        self.assertNotIn('nobby.run_id', values); self.assertEqual(unknown, frozenset({'nobby.run_id'}))
        self.of(run=None); self.assertEqual(len(self.reads), 5)
        small = sc.Context(show=lambda unit, *p: dict(self.shown), hosts=self.hosts, most=2)
        for n in range(5): small.of(sender(run=f'{n:032x}'))
        self.assertEqual(len(small.known), 2)

    def test_the_transient_unit_of_a_manual_run_is_described_by_the_agents_unit(self):
        unit = 'agent-mail.run-0123456789abcdef.service'
        values, _ = self.context.of(sender(unit=unit))
        self.assertEqual(values['nobby.unit'], 'agent-mail.service'); self.assertEqual(self.reads[0][0], 'agent-mail.service')

    def test_a_sender_in_no_agents_unit_has_no_values_and_nothing_is_read(self):
        self.assertEqual(self.context.of(peer.Peer('user@1000.service', None, 1000, '/user.slice/x', None)), ({}, frozenset()))
        self.assertEqual(self.reads, [])

    def test_the_allowlist_count_is_read_again_when_the_file_changes_and_is_left_out_while_watch_allows_every_host(self):
        self.shown['IPAddressDeny'] = 'any'
        count = lambda: self.of()[0].get('nobby.network.allowed_hosts')
        self.assertIsNone(count())                                          # limited, and no file
        calls = []
        self.context.read = lambda agent, path: calls.append(path) or self.lists[agent]
        self.allowlist('mail', n=2); self.assertEqual(count(), 2); self.assertEqual(count(), 2); self.assertEqual(len(calls), 1)
        self.allowlist('mail', n=5, text='xx'); self.assertEqual(count(), 5); self.assertEqual(len(calls), 2)
        self.allowlist('mail', watch=2000.0, n=5, text='xxx'); self.assertIsNone(count())      # watch until 2000, and it is 1000
        self.now = 2001.0; self.assertEqual(count(), 5); self.assertEqual(len(calls), 3)       # the same file, read once
        def bad(agent, path): raise ValueError('cannot be parsed')
        self.context.read = bad; self.allowlist('mail', text='xxxx'); self.assertIsNone(count())
        os.remove(os.path.join(self.hosts, 'mail.conf')); self.assertIsNone(count())
        self.shown['IPAddressDeny'] = ''; self.allowlist('mail'); self.context.known.clear()
        self.assertNotIn('nobby.network.allowed_hosts', self.of()[0])       # an open network: the file is not read

    def test_the_default_reader_counts_the_entries_of_a_real_allowlist_file(self):
        from nobby_harness import host_proxy
        with open(os.path.join(self.hosts, 'mail.conf'), 'w') as f: f.write('[hosts]\naddress = 127.0.1.2\nnames = example.com api.example.com\n')
        try: want = len(host_proxy.read('mail', os.path.join(self.hosts, 'mail.conf'))['rules'].lines)
        except Exception as e: self.skipTest(f'host_proxy.read: {e}')
        self.shown['IPAddressDeny'] = 'any'
        real = sc.Context(show=lambda unit, *p: dict(self.shown), hosts=self.hosts)
        self.assertEqual(real.of(sender())[0].get('nobby.network.allowed_hosts'), want); self.assertEqual(want, 2)

class Json(unittest.TestCase):
    VALUES = {'gen_ai.agent.name': 'mail', 'nobby.unit': 'agent-mail.service', 'nobby.network.limited': True, 'nobby.memory.max': 5}
    WANT = [{'key': 'gen_ai.agent.name', 'value': {'stringValue': 'mail'}}, {'key': 'nobby.unit', 'value': {'stringValue': 'agent-mail.service'}},
            {'key': 'nobby.network.limited', 'value': {'boolValue': True}}, {'key': 'nobby.memory.max', 'value': {'intValue': '5'}}]

    def test_each_value_is_appended_to_every_resource_of_each_signal_and_a_resource_that_is_absent_is_created(self):
        for name in sc.LISTS:
            doc = {name: [{'resource': {'attributes': [{'key': 'service.name', 'value': {'stringValue': 'x'}}], 'droppedAttributesCount': 1}}, {}, {'resource': None}, {'resource': {}}]}
            self.assertEqual(sc.add_json(doc, self.VALUES), 16, name)
            self.assertEqual(doc[name][0]['resource'], {'attributes': [{'key': 'service.name', 'value': {'stringValue': 'x'}}] + self.WANT, 'droppedAttributesCount': 1})
            for rs in doc[name][1:]: self.assertEqual(rs['resource'], {'attributes': self.WANT})

    def test_a_key_the_resource_states_is_not_added_whatever_its_case_and_the_rest_are(self):
        doc = {'resourceSpans': [{'resource': {'attributes': [{'key': ' NOBBY.Unit', 'value': {'stringValue': 'agent-mail.service'}}, {'key': 5}, 'x', {'value': 1}]}}]}
        self.assertEqual(sc.add_json(doc, self.VALUES), 3)
        self.assertEqual([a['key'] for a in doc['resourceSpans'][0]['resource']['attributes'][4:]], ['gen_ai.agent.name', 'nobby.network.limited', 'nobby.memory.max'])

    def test_what_is_not_of_the_type_otlp_gives_it_is_left_as_it_is(self):
        for doc in ([], 'x', None, {}, {'resourceSpans': 'x'}, {'resourceSpans': ['x', 5, None]}, {'resourceSpans': [{'resource': 'x'}]}, {'resourceSpans': [{'resource': {'attributes': 'x'}}]}):
            was = repr(doc); self.assertEqual(sc.add_json(doc, self.VALUES), 0, was); self.assertEqual(repr(doc), was)
        doc = {'resourceSpans': [{}]}; self.assertEqual(sc.add_json(doc, {}), 0); self.assertEqual(doc, {'resourceSpans': [{}]})

    def test_a_request_with_more_resources_than_the_limit_gets_nothing(self):
        doc = {'resourceSpans': [{} for _ in range(3)], 'resourceLogs': [{}]}
        self.assertIsNone(sc.add_json(doc, self.VALUES, most=3)); self.assertEqual(doc, {'resourceSpans': [{}, {}, {}], 'resourceLogs': [{}]})
        self.assertEqual(sc.add_json(doc, self.VALUES, most=4), 16)

class Rule(unittest.TestCase):
    VALUES = {'gen_ai.agent.name': 'mail', 'nobby.unit': 'agent-mail.service', 'nobby.run_id': RUN, 'nobby.version': '1', 'nobby.network.limited': True, 'nobby.memory.max': 5}
    def differs(self, *stated, unknown=()): return sc.differs(self.VALUES, frozenset(unknown), stated)

    def test_the_same_value_of_the_same_type_is_accepted_and_any_other_is_the_key_returned(self):
        self.assertIsNone(self.differs()); self.assertIsNone(self.differs(('nobby.unit', 'agent-mail.service'), ('nobby.network.limited', True), ('nobby.memory.max', 5)))
        for key, value in (('nobby.unit', 'x'), ('nobby.network.limited', False), ('nobby.network.limited', 1), ('nobby.network.limited', 'true'), ('nobby.memory.max', '5'),
                           ('nobby.memory.max', 5.0), ('nobby.memory.max', True), ('nobby.run_id', None), ('nobby.unit', ['agent-mail.service'])):
            self.assertEqual(self.differs(('nobby.unit', 'agent-mail.service'), (key, value)), key, (key, value))

    def test_a_key_the_rules_leave_out_for_the_unit_may_not_be_stated_and_one_that_is_unknown_is_not_checked(self):
        self.assertEqual(self.differs(('nobby.agent.kind', 'hermes')), 'nobby.agent.kind')
        self.assertIsNone(self.differs(('nobby.agent.kind', 'hermes'), unknown=['nobby.agent.kind']))
        self.assertIsNone(self.differs(('nobby.run_id', 'x'), unknown=['nobby.run_id']))

    def test_a_key_that_is_not_one_of_the_harnesss_is_not_checked(self):
        self.assertIsNone(self.differs(('gen_ai.agent.name', 'news'), ('nobby.agent', 'x'), ('service.name', 'y')))     # the agent's name has its own rule
        self.assertNotIn('gen_ai.agent.name', sc.KEYS); self.assertEqual(len(sc.KEYS), 9); self.assertEqual(sc.ORDER, ('gen_ai.agent.name',) + sc.KEYS)

if __name__ == '__main__':
    unittest.main()
