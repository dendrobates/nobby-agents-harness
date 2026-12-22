#!/usr/bin/env python3
"""Tests of nobby_harness/agent_state.py, of nobby list --json and of nobby show AGENT --json
(docs/design/desktop.md): what is known of an agent from its unit file, systemd's properties and
its settings files, with no process started as the agent.

The units and the allowlist files are files in a directory made here, and systemctl is a mock.
Nothing leaves this machine. Run: python3 tests/test_agent_state.py
"""
import io, json, os, sys, tempfile, unittest

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, REPO)
TOP = tempfile.mkdtemp(prefix='nobby-agent-state-test-')
os.environ['NOBBY_AGENTS_ETC'] = os.path.join(TOP, 'etc')
from nobby_harness import agent_cli, agent_state, cli, host_proxy, hosts_cli

SECRET = 'SECRET-MARKER-7f3a'       # a value that no output may contain
UNIT = '''[Unit]
Description=Agent: mail

[Service]
Type=oneshot
User=_nobby-agent-mail
Group=_nobby-agent-mail
Environment=NOBBY_AGENT=mail
Environment=API_TOKEN={secret}
ExecStart=/usr/libexec/nobby-agents-harness/sandbox \\
    --ro /etc/nobby-agents/mail \\
    --rw /var/lib/nobby-agents/mail \\
    --model local \\
    -- /usr/bin/python3 agent.py
LoadCredential=mail-key:/etc/nobby-agents/private/{secret}
#LoadCredential=NAME:/etc/nobby-agents/private/NAME
MemoryMax=512M
'''
SHOWN = {'ActiveState': 'failed', 'SubState': 'failed', 'Result': 'exit-code', 'ExecMainStatus': '2', 'InvocationID': 'e7cf6a4da8f447b5bc1ce016e42db9af',
         'ExecMainStartTimestamp': '@1797000000', 'ExecMainExitTimestamp': '@1797000004', 'NRestarts': '0', 'MemoryMax': '536870912', 'IPAddressDeny': ''}


class Base(unittest.TestCase):
    def setUp(self):
        self.units = tempfile.mkdtemp(dir=TOP)
        os.makedirs(host_proxy.directory(), exist_ok=True)
        for f in os.listdir(host_proxy.directory()): os.remove(os.path.join(host_proxy.directory(), f))
        self.shown, self.timer = dict(SHOWN), {'ActiveState': 'active', 'LastTriggerUSec': '@1797000000', 'NextElapseUSecRealtime': '@1797003600'}
        def show(unit, properties):
            if self.shown is None: return None
            return dict(self.timer) if unit.endswith('.timer') else dict(self.shown)
        for part, name, to in ((agent_state, 'show', show), (agent_cli, 'UNITS', self.units), (hosts_cli, 'DROPINS', self.units), (hosts_cli, '_now', lambda: 1797000000)):
            self.addCleanup(setattr, part, name, getattr(part, name)); setattr(part, name, to)
        self.unit('mail', UNIT.format(secret=SECRET))
        self.out, self.err = io.StringIO(), io.StringIO()
    def unit(self, name, text):
        with open(os.path.join(self.units, f'agent-{name}.service'), 'w') as f: f.write(text)
    def allowlist(self, name, text='[hosts]\naddress = 127.0.1.2\nnames = example.com api.example.com\n', mode=0o644):
        path = host_proxy.file_of(name)
        with open(path, 'w') as f: f.write(text)
        os.chmod(path, mode)
    def nobby(self, *argv):
        self.out, self.err = io.StringIO(), io.StringIO()
        status = cli.main(list(argv), self.out, self.err)
        text = self.out.getvalue()
        try: return status, json.loads(text)
        except ValueError: return status, None            # a command without --json, or one that printed no document


class Show(Base):
    def test_show_and_list_state_which_spans_the_unit_leaves_and_the_file_that_sets_it(self):
        d = self.nobby('show', 'mail', '--json')[1]
        self.assertEqual((d['telemetry']['spans'], d['telemetry']['spans_set_in'], d['schema']), ('all', None, 1))
        self.assertNotIn('spans ', '\n'.join(agent_cli.about('mail')))
        self.nobby('list'); self.assertNotIn('NOBBY_OTEL', self.out.getvalue())
        file = os.path.join(self.units, 'agent-mail.service')
        for value, state in (('harness', 'harness'), ('off', 'none')):
            self.unit('mail', UNIT.format(secret=SECRET) + f'Environment=NOBBY_OTEL={value}\n')
            d = self.nobby('show', 'mail', '--json')[1]
            self.assertEqual((d['telemetry']['spans'], d['telemetry']['spans_set_in']), (state, file))
            self.assertEqual(self.nobby('list', '--json')[1]['agents']['agents'][-1]['spans'], state)
            line = [l for l in agent_cli.about('mail') if l.split()[:1] == ['spans']]
            self.assertEqual(len(line), 1); self.assertIn(f'{file} sets NOBBY_OTEL={value}: ', line[0]); self.assertEqual(line[0].split()[1], state)
            self.nobby('list'); self.assertIn(f'NOBBY_OTEL={value} in the unit of mail: ', self.out.getvalue())
        os.makedirs(file + '.d'); self.addCleanup(__import__('shutil').rmtree, file + '.d')
        with open(os.path.join(file + '.d', '10-own.conf'), 'w') as f: f.write('[Service]\nEnvironment=NOBBY_OTEL=harness\n')
        d = self.nobby('show', 'mail', '--json')[1]
        self.assertEqual((d['telemetry']['spans'], d['telemetry']['spans_set_in']), ('harness', os.path.join(file + '.d', '10-own.conf')))

    def test_show_json_is_one_document_with_the_unit_systemds_properties_and_the_settings_and_no_process_is_started(self):
        started = []
        self.addCleanup(setattr, agent_cli, '_run_agent', agent_cli._run_agent); agent_cli._run_agent = lambda *a, **k: started.append(a) or (0, '')
        status, d = self.nobby('show', 'mail', '--json')
        self.assertEqual((status, d['status'], d['schema'], d['command'], started), (0, 'ok', 1, 'show', []))
        self.assertEqual(self.out.getvalue().count('\n'), 1); self.assertEqual(self.err.getvalue(), '')
        self.assertEqual(d['agent'], {'status': 'ok', 'name': 'mail', 'unit': 'agent-mail.service', 'unit_file': os.path.join(agent_cli.UNITS, 'agent-mail.service'), 'other_unit_files': [],
                                      'kind': None, 'mode': 'scheduled'})
        self.assertEqual(d['systemd'], {'status': 'ok', 'active_state': 'failed', 'sub_state': 'failed', 'result': 'exit-code', 'exit_status': 2,
                                        'invocation_id': 'e7cf6a4da8f447b5bc1ce016e42db9af', 'started': '2026-12-11T14:40:00Z', 'exited': '2026-12-11T14:40:04Z',
                                        'restarts': 0, 'memory_max': 536870912,
                                        'timer': {'unit': 'agent-mail.timer', 'active_state': 'active', 'last': '2026-12-11T14:40:00Z', 'next': '2026-12-11T15:40:00Z'}})
        self.assertEqual(d['grants'], {'status': 'ok', 'evidence': 'configured', 'recognized': True,
                                       'paths': [{'option': '--ro', 'path': '/etc/nobby-agents/mail'}, {'option': '--rw', 'path': '/var/lib/nobby-agents/mail'}],
                                       'models': ['local'], 'credentials': ['mail-key']})
        self.assertEqual((d['identity']['user'], d['identity']['group'], d['identity']['shared_with']), ('_nobby-agent-mail', '_nobby-agent-mail', []))
        self.assertEqual(d['network'], {'status': 'ok', 'policy': 'open', 'dns': None, 'watch_until': None, 'hosts': None})
        self.assertEqual(d['approvals'], {'status': 'ok', 'state': 'off', 'enforced': False})
        self.assertEqual(d['sandbox_view'], {'status': 'not_collected', 'reason': 'requires_root'})

    def test_no_value_of_an_environment_line_and_no_path_of_a_credential_is_in_the_output_or_on_standard_error(self):
        self.allowlist('mail')
        for argv in (('show', 'mail', '--json'), ('list', '--json'), ('show', 'gone', '--json'), ('list',)):
            self.nobby(*argv)
            self.assertNotIn(SECRET, self.out.getvalue(), argv); self.assertNotIn(SECRET, self.err.getvalue(), argv)
        self.shown = None
        self.nobby('show', 'mail', '--json')
        self.assertNotIn(SECRET, self.out.getvalue() + self.err.getvalue())

    def test_a_daemon_agent_has_no_timer_and_one_that_never_ran_has_no_result(self):
        self.unit('gateway', UNIT.format(secret='x').replace('    --ro /etc', '    --daemon \\\n    --ro /etc'))
        self.shown.update(ActiveState='inactive', SubState='dead', Result='success', ExecMainStatus='0', InvocationID='', ExecMainStartTimestamp='', ExecMainExitTimestamp='')
        status, d = self.nobby('show', 'gateway', '--json')
        self.assertEqual((d['agent']['mode'], d['systemd']['timer']), ('daemon', None))
        self.assertEqual([d['systemd'][k] for k in ('result', 'exit_status', 'invocation_id', 'started', 'exited')], [None] * 5)
        self.assertIsNone(self.nobby('list', '--json')[1]['agents']['agents'][0]['last_result'])

    def test_a_unit_an_earlier_release_wrote_with_long_running_or_stays_up_is_a_daemon_agent(self):
        for old in ('--long-running', '--stays-up'):
            self.unit('gateway', UNIT.format(secret='x').replace('    --ro /etc', f'    {old} \\\n    --ro /etc'))
            self.assertEqual(self.nobby('show', 'gateway', '--json')[1]['agent']['mode'], 'daemon', old)

    def test_a_result_of_success_is_reported_only_with_the_time_the_main_process_exited_and_a_failure_always(self):
        self.shown.update(Result='success', ExecMainStatus='0')
        self.assertEqual(self.nobby('show', 'mail', '--json')[1]['systemd']['result'], 'success')
        self.shown.update(ActiveState='active', ExecMainExitTimestamp='')                    # running: systemd prints Result=success
        self.assertIsNone(self.nobby('show', 'mail', '--json')[1]['systemd']['result'])
        self.shown.update(ActiveState='failed', Result='resources', ExecMainStartTimestamp='')   # it failed before a process was started
        self.assertEqual(self.nobby('show', 'mail', '--json')[1]['systemd']['result'], 'resources')

    def test_the_network_is_limited_only_when_the_unit_has_ipaddressdeny_and_limited_not_loaded_when_it_has_only_the_file(self):
        self.allowlist('mail')
        status, d = self.nobby('show', 'mail', '--json')
        self.assertEqual(d['network'], {'status': 'ok', 'policy': 'limited_not_loaded', 'dns': False, 'watch_until': None, 'hosts': 2})
        self.shown['IPAddressDeny'] = '0.0.0.0/0 ::/0'
        self.assertEqual(self.nobby('show', 'mail', '--json')[1]['network']['policy'], 'limited')
        self.shown = None
        d = self.nobby('show', 'mail', '--json')[1]
        self.assertEqual((d['network']['policy'], d['systemd']['status'], d['systemd']['reason'], d['status']), ('unknown', 'unavailable', 'command_failed', 'partial'))

    @unittest.skipIf(os.geteuid() == 0, 'root reads a file of mode 0000')
    def test_an_allowlist_file_this_user_cannot_read_is_a_section_unavailable_with_permission_denied_and_the_document_is_partial(self):
        self.allowlist('mail', mode=0)
        status, d = self.nobby('show', 'mail', '--json')
        self.assertEqual((status, d['status']), (0, 'partial'))
        self.assertEqual(d['network'], {'status': 'unavailable', 'reason': 'permission_denied', 'policy': None, 'dns': None, 'watch_until': None, 'hosts': None})
        self.assertEqual(d['grants']['status'], 'ok')

    def test_an_allowlist_file_that_cannot_be_parsed_is_a_section_unavailable_with_parse_error(self):
        self.allowlist('mail', text='[hosts]\nnames = example.com\n')
        self.assertEqual(self.nobby('show', 'mail', '--json')[1]['network']['reason'], 'parse_error')

    def test_a_unit_that_is_not_in_the_form_the_harness_writes_has_its_credential_names_and_null_paths(self):
        self.unit('byhand', '[Service]\nExecStart=/usr/bin/true\nLoadCredential=a:/x\nLoadCredentialEncrypted=b:/y\n')
        d = self.nobby('show', 'byhand', '--json')[1]
        self.assertEqual(d['grants'], {'status': 'ok', 'evidence': 'configured', 'recognized': False, 'paths': None, 'models': None, 'credentials': ['a', 'b']})
        self.assertEqual(d['identity']['user'], 'root')

    def test_the_identity_is_the_user_systemd_reports_with_its_source_and_the_unit_files_user_where_it_differs(self):
        # Through release 0.8.5 the section had the User= of the unit file, whatever a drop-in set (issue 95).
        from nobby_harness import users
        self.unit('mail', '[Service]\nUser=_nobby-agent-mail\nGroup=_nobby-agent-mail\nExecStart=/usr/bin/true\n')
        self.unit('other', '[Service]\nUser=shared\nGroup=shared\nExecStart=/usr/bin/true\n')
        d = self.nobby('show', 'mail', '--json')[1]['identity']
        self.assertEqual((d['user'], d['source'], d['unit_file_user'], d['set_in'], d['needs_reload'], d['shared_with']), ('_nobby-agent-mail', 'unit_files', None, [], False, []))
        shown = {n: {'Id': f'agent-{n}.service', 'LoadState': 'loaded', 'User': 'shared', 'Group': 'shared', 'DropInPaths': '/etc/systemd/system/service.d/50-all.conf' if n == 'mail' else '',
                     'NeedDaemonReload': 'no'} for n in ('mail', 'other')}
        for name, value in (('_asks_systemd', lambda units: True), ('_shown', lambda names: {n: shown[n] for n in names if n in shown})):
            self.addCleanup(setattr, users, name, getattr(users, name)); setattr(users, name, value)
        d = self.nobby('show', 'mail', '--json')[1]['identity']
        self.assertEqual((d['user'], d['group'], d['source'], d['unit_file_user'], d['shared_with']), ('shared', 'shared', 'systemd', '_nobby-agent-mail', ['other']))
        d = self.nobby('show', 'other', '--json')[1]['identity']
        self.assertEqual((d['user'], d['unit_file_user'], d['shared_with']), ('shared', None, ['mail']))
        self.assertIn('its unit file names _nobby-agent-mail', '\n'.join(agent_cli.about('mail')))
        self.assertNotIn('its unit file names', '\n'.join(agent_cli.about('other')))

    def test_an_agent_with_no_unit_is_an_error_document_agent_not_found_and_status_1(self):
        status, d = self.nobby('show', 'gone', '--json')
        self.assertEqual((status, d['status'], d['error']['code']), (1, 'error', 'agent_not_found'))
        self.assertIn('there is no agent "gone"', self.err.getvalue())

    def test_a_unit_removed_while_it_is_read_is_an_error_document_agent_removed(self):
        real = agent_state.sections
        def removed(name, units=None):
            got = real(name, units); os.remove(os.path.join(self.units, f'agent-{name}.service')); return got
        self.addCleanup(setattr, agent_state, 'sections', real); agent_state.sections = removed
        status, d = self.nobby('show', 'mail', '--json')
        self.assertEqual((status, d['error']['code']), (1, 'agent_removed'))

    def test_json_with_all_and_json_on_a_command_that_has_none_are_status_2_and_print_no_document(self):
        for argv in (('show', 'mail', '--json', '--all'), ('new', 'x', '--json'), ('user', 'list', '--json'), ('list', '--json', 'mail')):
            status, d = self.nobby(*argv)
            self.assertEqual((status, d), (2, None), argv)

    def test_show_without_root_prints_what_needs_no_root_and_says_that_the_probe_requires_root_with_status_1(self):
        started = []
        for part, name, to in ((agent_cli, '_run_agent', lambda *a, **k: started.append(a) or (0, '')), (agent_cli, '_root', lambda: False)):
            self.addCleanup(setattr, part, name, getattr(part, name)); setattr(part, name, to)
        status = cli.main(['show', 'mail'], self.out, self.err)
        self.assertEqual((status, started), (1, []))
        self.assertIn('agent      mail', self.out.getvalue())
        self.assertIn('requires root. Run: sudo nobby show mail', self.err.getvalue()); self.assertNotIn('no unit', self.err.getvalue())
        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(['show', 'gone'], self.out, self.err), 1); self.assertIn('there is no agent "gone"', self.err.getvalue())


class Listing(Base):
    def test_list_json_has_one_object_for_each_agent_in_order_with_the_state_and_the_result_of_the_last_invocation(self):
        self.unit('alpha', UNIT.format(secret='x').replace('    --ro /etc', '    --daemon \\\n    --ro /etc'))
        self.unit('Not-An-Agent', '[Service]\n')
        self.allowlist('mail')
        status, d = self.nobby('list', '--json')
        self.assertEqual((status, d['status'], d['command'], [a['name'] for a in d['agents']['agents']]), (0, 'ok', 'list', ['alpha', 'mail']))
        self.assertEqual(d['agents']['agents'][1], {'name': 'mail', 'unit': 'agent-mail.service', 'kind': None, 'mode': 'scheduled', 'active_state': 'failed',
                                                    'last_result': 'exit-code', 'last_exit': '2026-12-11T14:40:04Z', 'network': 'limited_not_loaded', 'telemetry': 'none', 'spans': 'all'})
        self.assertEqual(d['agents']['agents'][0]['mode'], 'daemon')

    def test_a_machine_with_no_agent_is_an_empty_array_and_status_0(self):
        os.remove(os.path.join(self.units, 'agent-mail.service'))
        status, d = self.nobby('list', '--json')
        self.assertEqual((status, d['status'], d['agents']), (0, 'ok', {'status': 'ok', 'agents': []}))

    def test_a_directory_of_units_that_cannot_be_listed_is_an_error_and_not_a_machine_with_no_agent(self):
        agent_cli.UNITS = os.path.join(self.units, 'absent')
        status, d = self.nobby('list', '--json')
        self.assertEqual((status, d['status'], d['error']['code']), (1, 'error', 'units_unreadable'))
        self.out, self.err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(['list'], self.out, self.err), 1)
        self.assertEqual(self.out.getvalue(), ''); self.assertIn('cannot be listed by this user', self.err.getvalue()); self.assertNotIn('There is no agent', self.err.getvalue())

    def test_the_text_list_prints_limited_not_loaded_for_an_agent_whose_unit_has_no_ipaddressdeny_and_says_what_that_is(self):
        self.allowlist('mail')
        self.assertEqual(cli.main(['list'], self.out, self.err), 0)
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines[1].split(None, 4)[4].rsplit(None, 1)[0], 'limited, not loaded')
        self.assertIn('its unit has no IPAddressDeny=', lines[-1])
        self.shown['IPAddressDeny'] = '0.0.0.0/0 ::/0'; self.out = io.StringIO()
        cli.main(['list'], self.out, self.err)
        self.assertEqual(self.out.getvalue().splitlines()[1].split(), ['mail', '-', 'scheduled', 'failed', 'limited', '-']); self.assertEqual(len(self.out.getvalue().splitlines()), 3)


class Properties(unittest.TestCase):
    def test_systemctl_show_is_asked_for_times_as_seconds_and_a_failure_is_none_not_an_empty_answer(self):
        import subprocess
        asked = []
        class Done:
            def __init__(self, code, out): self.returncode, self.stdout = code, out
        answers = [Done(0, 'ActiveState=active\nExecMainExitTimestamp=@1797000004\nOther=1\n'), Done(1, '')]
        self.addCleanup(setattr, subprocess, 'run', subprocess.run)
        subprocess.run = lambda argv, **k: (asked.append(argv), answers.pop(0))[1]
        self.assertEqual(agent_state.show('agent-mail.service', ('ActiveState', 'ExecMainExitTimestamp')), {'ActiveState': 'active', 'ExecMainExitTimestamp': '@1797000004'})
        self.assertEqual(asked[0][:4], ['systemctl', 'show', 'agent-mail.service', '--timestamp=unix'])
        self.assertIsNone(agent_state.show('agent-mail.service', ('ActiveState',)))
        self.assertEqual([agent_state._time(v) for v in ('@1797000004', '@0', '', 'n/a', None)], [1797000004, None, None, None, None])


if __name__ == '__main__':
    unittest.main()
