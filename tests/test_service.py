#!/usr/bin/env python3
"""Tests of nobby_harness/service.py and libexec/run-service: declarations, the owner's file,
calls between an agent and a service, and starting a service's program (docs/design/services.md).

A service here is serve() running in a thread of this process, on sockets in a temporary directory.
So these test the library and the launcher. They test nothing about a service's unit or the
sandbox. The test process is in no agent's unit, so the lookup of the caller's unit is replaced:
a caller is taken for the agent whose socket it connected to, unless a test names another unit.
The lookup itself is tested in tests/test_peer.py and, with real units, in docs/trials. Who may
connect is tested with three temporary users, and only when run as root; as anyone else that
group of tests is skipped and prints that. Nothing leaves this machine.
Run: python3 tests/test_service.py
"""
import contextlib, io, json, os, shutil, socket, stat, subprocess, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
from nobby_harness import config, paths, service

SECRET = 'hunter2'
DECLARATION = '[service]\nsummary = Echoes what it is sent\nexec = /usr/lib/example/serve\n[ops]\necho = leaves-machine\nquiet =\n'

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='svc'); self.addCleanup(self.tmp.cleanup)
        for var, folder in (('NOBBY_HARNESS_SERVICES', 'declared'), ('NOBBY_HARNESS_SERVICES_ADDED', 'added'),
                            ('NOBBY_HARNESS_SERVICES_RUN', 'run'), ('NOBBY_HARNESS_SERVICES_STATE', 'state')):
            self.env(var, self.make(folder))
        self.cred = self.make('cred'); self.env('CREDENTIALS_DIRECTORY', self.cred)
        self.env('NOBBY_SERVICE', None); self.env('NOBBY_SERVICE_CALLERS', None)
        old = paths.ETC; paths.ETC = self.make('etc'); self.addCleanup(setattr, paths, 'ETC', old)

    def env(self, var, value):
        old = os.environ.get(var)
        self.addCleanup(lambda: os.environ.pop(var, None) if old is None else os.environ.__setitem__(var, old))
        if value is None: os.environ.pop(var, None)
        else: os.environ[var] = value

    def make(self, *p):
        d = os.path.join(self.tmp.name, *p); os.makedirs(d, exist_ok=True); return d

    def put(self, folder, name, text):
        with open(os.path.join(self.tmp.name, folder, name), 'w') as f: f.write(text)

    def declare(self, text=DECLARATION, name='echo', where='declared'):
        self.put(where, name + '.conf', text)

    def owner(self, text):
        self.put('etc', 'services.conf', text)

class Declarations(Base):
    def test_a_declaration_reads_with_its_operations_and_their_effects(self):
        self.declare()
        d = service.declaration('echo')
        self.assertEqual((d['name'], d['summary'], d['exec'], d['private'], d['settings']), ('echo', 'Echoes what it is sent', '/usr/lib/example/serve', None, None))
        self.assertEqual(d['ops'], {'echo': ['leaves-machine'], 'quiet': []})

    def test_a_service_nobody_declared_is_missing(self):
        with self.assertRaises(config.Missing): service.declaration('echo')

    def test_a_packages_declaration_takes_precedence_over_an_added_one_of_the_same_name(self):
        self.declare(DECLARATION.replace('Echoes', 'Added'), where='added')
        self.assertEqual(service.declaration('echo')['summary'], 'Added what it is sent')
        self.declare()
        self.assertEqual(service.declaration('echo')['summary'], 'Echoes what it is sent')

    def test_every_declared_service_is_listed_once(self):
        self.declare(); self.declare(where='added'); self.declare(name='other', where='added')
        self.assertEqual(service.declared(), ['echo', 'other'])

    def test_what_is_wrong_with_a_declaration_is_reported_with_the_file_and_the_place(self):
        path = os.path.join(self.tmp.name, 'declared', 'echo.conf')
        for text, says in ((DECLARATION.replace('exec = /usr/lib/example/serve\n', ''), f'{path} [service]: "exec" is required'),
                           (DECLARATION.replace('summary = Echoes what it is sent\n', ''), f'{path} [service]: "summary" is required'),
                           (DECLARATION.replace('/usr/lib/example/serve', 'serve'), f'{path} [service]: "exec" is the absolute path of a program'),
                           (DECLARATION.replace('leaves-machine', 'leaves-machine explodes'), f'{path} [ops]: "echo" names "explodes", which is not an effect'),
                           (DECLARATION + 'a.b = deletes\n', f'{path} [ops]: "a.b" is a name of a-z, 0-9, - and _'),
                           (DECLARATION.split('[ops]')[0], f'{path}: a service must declare at least one operation in [ops]'),
                           (DECLARATION + '[extra]\n', f'{path}: [extra] is not a section here'),
                           (DECLARATION.replace('[ops]', 'user = root\n[ops]'), f'{path} [service]: "user" is not a setting here'),
                           (DECLARATION.replace('[ops]', 'private = Not A Name\n[ops]'), f'{path} [service]: "private" is a settings name')):
            self.declare(text)
            with self.assertRaises(config.ConfigError) as e: service.declaration('echo')
            self.assertEqual(str(e.exception), says)

    def test_a_name_that_is_not_a_name_is_refused(self):
        for name in ('Echo', 'a.b', '../echo', ''):
            with self.assertRaises(config.ConfigError): service.declaration(name)

class Owner(Base):
    def test_the_agents_the_owner_lists_in_the_order_written_each_once(self):
        self.owner('[echo]\nagents = scheduler gmail scheduler\n[other]\nagents = watcher\n')
        self.assertEqual((service.served('echo'), service.served('other')), (['scheduler', 'gmail'], ['watcher']))

    def test_no_file_or_no_section_serves_nobody(self):
        self.assertEqual(service.served('echo'), [])
        self.owner('[other]\nagents = watcher\n')
        self.assertEqual(service.served('echo'), [])

    def test_a_mistake_in_the_owners_file_is_an_error_and_never_read_as_a_grant(self):
        for text in ('[echo]\nagents =\n', '[echo]\nagent = scheduler\n', '[echo]\nagents = a.b\n', '[echo]\nagents = Scheduler\n'):
            self.owner(text)
            with self.assertRaises(config.ConfigError): service.served('echo')

class Running(Base):
    """A service in a thread. start() returns once every socket listens. What the service writes
    for the journal is stored in self.log."""
    def setUp(self):
        super().setUp()
        self.log = io.StringIO()
        quiet = contextlib.redirect_stderr(self.log); quiet.__enter__(); self.addCleanup(quiet.__exit__, None, None, None)
        # caller: (the agent, the unit) the service is told the peer is in. None: the agent whose socket it connected to.
        self.caller = None
        def stand_in(conn):
            if self.caller is not None: return self.caller
            agent = os.path.basename(os.path.dirname(conn.getsockname()))
            return agent, f'agent-{agent}.service'
        self.addCleanup(setattr, service, '_caller', service._caller); service._caller = stand_in

    def start(self, functions, agents='scheduler', **more):
        self.declare(more.pop('declaration', DECLARATION))
        if agents is not None: self.owner(f'[echo]\nagents = {agents}\n')
        stop, ready, self.crashed = threading.Event(), threading.Event(), []
        def run():
            try: service.serve(functions, name='echo', stop=stop, ready=ready, **more)
            except Exception as e: self.crashed.append(e); ready.set()
        t = threading.Thread(target=run, daemon=True); t.start()
        self.addCleanup(lambda: (stop.set(), t.join(5)))
        self.assertTrue(ready.wait(5)); self.assertEqual(self.crashed, [])
        self.stop, self.thread = stop, t

    def sock(self, agent='scheduler'):
        return os.path.join(self.tmp.name, 'run', 'echo', agent, 'socket')

    def raw(self, data, agent='scheduler'):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(5); s.connect(self.sock(agent))
        with s:
            # A service that refuses the caller answers and closes without reading the request, so
            # the write may fail. The reply is then already here to be read, as in service.call().
            try: s.sendall(data)
            except (BrokenPipeError, ConnectionResetError): pass
            out = b''
            while not out.endswith(b'\n'):
                chunk = s.recv(65536)
                if not chunk: break
                out += chunk
        return json.loads(out)

ECHO = {'echo': lambda agent, args, settings: {'agent': agent, 'args': args}, 'quiet': lambda agent, args, settings: None}

class WhoIsAnswered(Running):
    """A call is answered only when the caller's unit is the agent the socket was created for."""
    def ask(self, agent='scheduler'):
        return self.raw(b'{"op": "echo", "args": {}}\n', agent)

    def test_the_agent_a_function_receives_is_the_one_whose_unit_the_caller_is_in(self):
        self.start(ECHO, agents='scheduler gmail')
        for unit in ('agent-scheduler.service', 'agent-scheduler.run-0123456789abcdef.service', 'agent-scheduler.cmd-0123456789abcdef.service'):
            self.caller = ('scheduler', unit)
            self.assertEqual(self.ask(), {'ok': True, 'result': {'agent': 'scheduler', 'args': {}}}, unit)

    def test_an_agent_on_another_agents_socket_is_denied_and_no_function_runs(self):
        ran = []
        self.start({'echo': lambda agent, args, settings: ran.append(agent), 'quiet': lambda *a: None}, agents='scheduler gmail')
        self.caller = ('gmail', 'agent-gmail.service')
        self.assertEqual(self.ask('scheduler'), {'ok': False, 'error': 'denied'})
        self.assertEqual(ran, [])
        self.assertIn('service echo: agent-gmail.service on the socket of scheduler: denied\n', self.log.getvalue())
        self.assertEqual(self.ask('gmail'), {'ok': True, 'result': None}); self.assertEqual(ran, ['gmail'])

    def test_a_process_in_a_unit_that_is_no_agents_and_one_in_no_unit_are_denied(self):
        self.start(ECHO)
        self.caller = (None, 'nobby-service@other.service')
        self.assertEqual(self.ask(), {'ok': False, 'error': 'denied'})
        self.assertIn('service echo: nobby-service@other.service on the socket of scheduler: denied\n', self.log.getvalue())
        self.caller = (None, None)
        self.assertEqual(self.ask(), {'ok': False, 'error': 'denied'})
        self.assertIn('service echo: a process in no unit on the socket of scheduler: denied\n', self.log.getvalue())

    def test_a_caller_that_is_denied_is_answered_before_its_request_is_read(self):
        self.start(ECHO)
        self.caller = (None, None)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(3); s.connect(self.sock())
        with s:
            began = time.monotonic()
            self.assertEqual(json.loads(s.recv(65536)), {'ok': False, 'error': 'denied'})        # nothing was sent
            self.assertLess(time.monotonic() - began, 2)
        self.caller = None
        self.assertTrue(self.ask()['ok'])                         # and the next caller is answered at once

    def test_a_caller_whose_request_could_not_be_written_still_reads_denied(self):
        # The service closes without reading. A request too long for the socket's buffer then
        # fails to be written, every time, and the reply was sent before the close.
        self.start(ECHO)
        self.caller = (None, None)
        for _ in range(5):
            r = service.call('echo', 'echo', {'text': 'x' * 900000}, agent='scheduler')
            self.assertEqual((r.ok, r.error), (False, 'denied'))
        r = service.call('echo', 'echo', agent='scheduler')
        self.assertEqual((r.ok, r.error), (False, 'denied'))

    def test_a_service_that_closes_with_no_reply_is_unavailable(self):
        self.declare(); root = self.make('run', 'echo', 'scheduler')
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); srv.bind(os.path.join(root, 'socket')); srv.listen(4)
        def close_each():
            for _ in range(2):
                c, _a = srv.accept(); c.close()
        t = threading.Thread(target=close_each, daemon=True); t.start()
        self.addCleanup(srv.close)
        for args in ({'text': 'x' * 900000}, {}):
            r = service.call('echo', 'echo', args, agent='scheduler')
            self.assertFalse(r.ok); self.assertIn(r.error, ('unavailable', 'bad_reply'))

    def test_an_agent_the_owner_no_longer_lists_has_no_socket_whatever_its_unit(self):
        self.start(ECHO, agents='scheduler')
        self.assertFalse(os.path.exists(self.sock('gmail')))

class TheLookup(unittest.TestCase):
    """service._caller as it is, not replaced: what peer.of() reports for a connection, or nobody."""
    def test_it_is_the_agent_and_the_unit_peer_py_reports_for_the_connection(self):
        from nobby_harness import peer
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with a, b:
            try: p = peer.of(a); want = (p.agent, p.unit)
            except peer.Unknown: want = (None, None)
            self.assertEqual(service._caller(a), want)

    def test_a_lookup_that_cannot_be_completed_is_nobody(self):
        from nobby_harness import peer
        def fails(conn): raise peer.Unknown('the peer has exited')
        old = peer.of; peer.of = fails
        try: self.assertEqual(service._caller(None), (None, None))
        finally: peer.of = old

class Calls(Running):
    def test_a_call_reaches_the_function_and_its_result_comes_back(self):
        self.start(ECHO)
        r = service.call('echo', 'echo', {'text': 'hello', 'n': 3})
        self.assertEqual((r.ok, r.result, r.error), (True, {'agent': 'scheduler', 'args': {'text': 'hello', 'n': 3}}, None))

    def test_a_call_with_no_arguments_and_a_function_with_no_result(self):
        self.start(ECHO)
        r = service.call('echo', 'quiet')
        self.assertEqual((r.ok, r.result), (True, None))

    def test_the_agent_a_function_is_given_is_the_socket_the_request_came_on(self):
        self.start(ECHO, agents='scheduler gmail')
        for agent in ('scheduler', 'gmail'):
            self.assertEqual(service.call('echo', 'echo', agent=agent).result['agent'], agent)

    def test_a_name_stated_in_the_request_is_ignored(self):
        self.start(ECHO, agents='scheduler gmail')
        got = self.raw(b'{"op": "echo", "agent": "gmail", "args": {"agent": "gmail"}}\n', agent='scheduler')
        self.assertEqual(got['result']['agent'], 'scheduler')

    def test_with_one_socket_directory_visible_the_agent_need_not_say_who_it_is(self):
        self.start(ECHO)
        self.assertEqual(service.call('echo', 'echo').result['agent'], 'scheduler')

    def test_with_several_visible_and_none_named_the_call_is_refused(self):
        self.start(ECHO, agents='scheduler gmail')
        r = service.call('echo', 'echo')
        self.assertEqual((r.ok, r.error), (False, 'which_agent'))

    def test_an_agent_the_owner_did_not_list_has_no_socket(self):
        self.start(ECHO)
        self.assertFalse(os.path.exists(self.sock('gmail')))
        self.assertEqual(service.call('echo', 'echo', agent='gmail').error, 'unavailable')

    def test_an_agent_taken_out_of_the_owners_file_while_the_service_starts_is_not_served(self):
        # nobby remove takes the name out after the service read the file and before it made the agent's directory:
        # the service reads the file once more when every socket exists.
        read, was = [], service.served
        def served(name):
            read.append(name)
            if len(read) == 2: self.owner('[echo]\nagents = scheduler\n')      # between the two reads, gmail is taken out
            return was(name)
        self.addCleanup(setattr, service, 'served', was); service.served = served
        self.start(ECHO, agents='scheduler gmail')
        self.assertEqual((read, sorted(os.listdir(os.path.join(self.tmp.name, 'run', 'echo')))), (['echo', 'echo'], ['scheduler']))
        self.assertEqual(service.call('echo', 'echo', {'x': 1}, agent='scheduler').result, {'agent': 'scheduler', 'args': {'x': 1}})
        self.assertEqual(service.call('echo', 'echo', agent='gmail').error, 'unavailable')
        self.stop.set(); self.thread.join(5)                                   # at its end it removes the socket of the agent it serves, and no error is raised
        self.assertEqual(self.crashed, [])

    def test_the_second_read_of_the_owners_file_drops_nobody_it_still_lists(self):
        self.start(ECHO, agents='scheduler gmail')
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp.name, 'run', 'echo'))), ['gmail', 'scheduler'])
        for agent in ('scheduler', 'gmail'): self.assertTrue(service.call('echo', 'echo', agent=agent).ok)

    def test_with_no_owners_file_nobody_is_served(self):
        self.start(ECHO, agents=None)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, 'run', 'echo')), [])
        self.assertEqual(service.call('echo', 'echo').error, 'unavailable')

    def test_a_service_that_is_not_running_is_unavailable_and_nothing_is_raised(self):
        self.assertEqual(service.call('echo', 'echo').error, 'unavailable')
        self.assertEqual(service.call('echo', 'echo', agent='scheduler').error, 'unavailable')

    def test_a_socket_left_behind_by_a_service_that_died_is_unavailable(self):
        self.make('run', 'echo', 'scheduler')
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(self.sock()); s.close()
        self.assertEqual(service.call('echo', 'echo').error, 'unavailable')

    def test_an_operation_the_service_does_not_have(self):
        self.start(ECHO)
        self.assertEqual(self.raw(b'{"op": "delete-everything"}\n'), {'ok': False, 'error': 'unknown_op'})

    def test_a_request_that_is_not_one(self):
        self.start(ECHO)
        for data in (b'not json\n', b'[1, 2]\n', b'{"args": {}}\n', b'{"op": 7}\n', b'{"op": "echo", "args": "text"}\n', b'\n'):
            self.assertEqual(self.raw(data), {'ok': False, 'error': 'bad_request'}, data)

    def test_deeply_nested_brackets_are_a_bad_request_and_the_service_continues(self):
        # json.loads raises RecursionError for them, which is not a ValueError: it ended the service for every agent.
        self.start(ECHO)
        self.assertEqual(self.raw(b'[' * 100000 + b'\n'), {'ok': False, 'error': 'bad_request'})
        self.assertEqual(service.call('echo', 'echo', {'text': 'after'}).ok, True)

    def test_a_request_has_a_number_of_seconds_to_arrive_in_all_however_slowly_it_is_sent(self):
        # One connection is served at a time. The timeout of a socket is a limit for one read: an agent that sent a
        # byte at a time kept the service from every other agent for as long as it sent.
        self.start(ECHO)
        was = service.READ; service.READ = 1; self.addCleanup(setattr, service, 'READ', was)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(5); s.connect(self.sock('scheduler')); self.addCleanup(s.close)
        def slowly():
            try:
                for _ in range(40): s.sendall(b'x'); time.sleep(0.2)
            except OSError: pass
        threading.Thread(target=slowly, daemon=True).start()
        began = time.monotonic()
        self.assertEqual(service.call('echo', 'echo', {'text': 'meanwhile'}, timeout=6).ok, True)
        self.assertLess(time.monotonic() - began, 3)

    def test_a_request_longer_than_the_limit_is_refused_and_the_service_continues(self):
        self.start(ECHO)
        self.assertEqual(self.raw(b'{"op": "echo", "args": {"text": "' + b'x' * (service.MAX + 10)), {'ok': False, 'error': 'too_large'})
        self.assertEqual(service.call('echo', 'echo', {'text': 'x' * (service.MAX + 10)}).error, 'too_large')
        self.assertTrue(service.call('echo', 'echo').ok)

    def test_a_result_longer_than_the_limit_or_not_json_is_an_error_not_a_crash(self):
        self.start({'echo': lambda a, args, s: 'x' * (service.MAX + 10), 'quiet': lambda a, args, s: object()})
        self.assertEqual(service.call('echo', 'echo').error, 'too_large')
        self.assertEqual(service.call('echo', 'quiet').error, 'failed')
        self.assertTrue(self.thread.is_alive())

class Failures(Running):
    def boom(self, agent, args, settings): raise RuntimeError(f'could not log in with {SECRET}')
    def refuse(self, agent, args, settings): raise service.Error(args.get('word', 'denied'))

    def test_a_function_that_raises_is_failed_and_its_message_is_not_sent(self):
        self.start({'echo': self.boom, 'quiet': self.boom})
        got = self.raw(b'{"op": "echo", "args": {"password": "' + SECRET.encode() + b'"}}\n')
        self.assertEqual(got, {'ok': False, 'error': 'failed'})
        self.assertEqual(self.log.getvalue(), 'service echo: scheduler echo: failed (RuntimeError)\n')
        self.assertEqual(service.call('echo', 'quiet').error, 'failed')

    def test_a_function_refuses_with_an_error_code_of_its_own(self):
        self.start({'echo': self.refuse, 'quiet': self.refuse})
        self.assertEqual(service.call('echo', 'echo').error, 'denied')
        self.assertEqual(service.call('echo', 'echo', {'word': 'over_budget'}).error, 'over_budget')

    def test_a_refusal_that_is_not_one_error_code_is_sent_as_failed(self):
        self.start({'echo': self.refuse, 'quiet': self.refuse})
        for word in (f'the password {SECRET} was wrong', 'Denied', '', 'a b'):
            self.assertEqual(service.call('echo', 'echo', {'word': word}).error, 'failed', word)
        self.assertNotIn(SECRET, self.log.getvalue())

    def test_a_function_that_takes_too_long_is_answered_timeout_and_nothing_else_runs_until_it_ends(self):
        slow, ran = threading.Event(), []; self.addCleanup(slow.set)
        self.start({'echo': lambda a, args, s: slow.wait(30), 'quiet': lambda a, args, s: ran.append(1) or 'still here'}, limit=0.3)
        self.assertEqual(service.call('echo', 'echo').error, 'timeout')
        self.assertEqual(service.call('echo', 'quiet').error, 'busy'); self.assertEqual(ran, [], 'two calls never run together')
        self.assertEqual(service.call('echo', 'no-such-op').error, 'unknown_op', 'a request that runs nothing is still answered')
        slow.set()
        for _ in range(100):
            r = service.call('echo', 'quiet')
            if r.ok: break
            time.sleep(0.05)
        self.assertEqual((r.result, ran), ('still here', [1]))
        self.assertIn('service echo: scheduler quiet: busy\n', self.log.getvalue())

    def test_an_agent_that_waits_longer_than_its_own_timeout_gets_timeout(self):
        slow = threading.Event(); self.addCleanup(slow.set)
        self.start({'echo': lambda a, args, s: slow.wait(2), 'quiet': lambda a, args, s: None})
        self.assertEqual(service.call('echo', 'echo', timeout=0.3).error, 'timeout')

class Starting(Running):
    def fails(self, functions, **more):
        self.declare(more.pop('declaration', DECLARATION)); self.owner('[echo]\nagents = scheduler\n')
        with self.assertRaises(config.ConfigError) as e: service.serve(functions, name='echo', stop=threading.Event(), **more)
        return str(e.exception)

    def test_the_functions_must_be_exactly_the_operations_declared(self):
        self.assertIn('the declaration lists echo, quiet; the service answers echo', self.fails({'echo': ECHO['echo']}))
        self.assertIn('the service answers echo, extra, quiet', self.fails({**ECHO, 'extra': ECHO['echo']}))

    def test_the_name_comes_from_the_launcher_when_none_is_given(self):
        self.declare(); self.owner('[echo]\nagents = scheduler\n'); self.env('NOBBY_SERVICE', 'echo')
        stop, ready = threading.Event(), threading.Event()
        t = threading.Thread(target=lambda: service.serve(ECHO, stop=stop, ready=ready), daemon=True); t.start()
        self.addCleanup(lambda: (stop.set(), t.join(5)))
        self.assertTrue(ready.wait(5)); self.assertTrue(service.call('echo', 'echo').ok)

    def test_the_socket_is_0666_and_its_directory_0755_so_that_an_agent_of_any_user_connects(self):
        self.start(ECHO)
        self.assertEqual(stat.S_IMODE(os.stat(self.sock()).st_mode), 0o666)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.sock())).st_mode), 0o755)

    def test_a_directory_left_from_the_last_run_is_reused_not_recreated(self):
        self.start(ECHO)
        before = os.stat(os.path.dirname(self.sock())).st_ino
        self.stop.set(); self.thread.join(5)
        self.start(ECHO)
        self.assertEqual(os.stat(os.path.dirname(self.sock())).st_ino, before)
        self.assertTrue(service.call('echo', 'echo').ok)

    def test_an_agent_the_owner_no_longer_lists_loses_its_socket_at_the_next_start(self):
        self.start(ECHO, agents='scheduler gmail')
        self.stop.set(); self.thread.join(5)
        self.make('run', 'echo', 'gmail')            # as if it had died and left its socket behind
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(self.sock('gmail')); s.close()
        self.start(ECHO, agents='scheduler')
        self.assertFalse(os.path.exists(os.path.dirname(self.sock('gmail'))))
        self.assertTrue(service.call('echo', 'echo').ok)

    def test_stopping_removes_the_sockets(self):
        self.start(ECHO)
        self.stop.set(); self.thread.join(5)
        self.assertFalse(os.path.exists(self.sock()))

    def test_a_name_too_long_for_a_socket_is_reported_at_the_start(self):
        self.declare(); self.owner('[echo]\nagents = ' + 'a' * 120 + '\n')
        with self.assertRaises(config.ConfigError) as e: service.serve(ECHO, name='echo', stop=threading.Event())
        self.assertIn('is too long for a socket', str(e.exception))

class Settings(Running):
    WITH = DECLARATION.replace('[ops]', 'private = echo-secret\nsettings = echo\n[ops]')
    ACCEPTS = {'host': 'required', 'password': 'required secret', 'port': 'optional'}
    SHOW = {'echo': lambda agent, args, settings: settings, 'quiet': lambda agent, args, settings: None}

    def test_a_function_is_given_the_settings_from_the_secret_and_the_plain_file(self):
        self.put('cred', 'echo-secret', f'[echo]\npassword = {SECRET}\n'); self.put('etc', 'echo.conf', '[echo]\nhost = mail.example.com\n')
        self.start(self.SHOW, declaration=self.WITH, settings=self.ACCEPTS)
        self.assertEqual(service.call('echo', 'echo').result, {'password': SECRET, 'host': 'mail.example.com'})

    def test_a_service_that_declares_no_settings_gets_none(self):
        self.start(self.SHOW)
        self.assertEqual(service.call('echo', 'echo').result, {})

    def test_a_secret_in_the_plain_file_is_refused_and_not_shown(self):
        self.put('etc', 'echo.conf', f'[echo]\nhost = h\npassword = {SECRET}\n')
        says = self.fails(self.SHOW, declaration=self.WITH, settings=self.ACCEPTS)
        self.assertIn('"password" is a secret and is accepted only in the secret', says); self.assertNotIn(SECRET, says)

    def test_what_is_wrong_with_the_settings_stops_the_service_at_the_start(self):
        for cred, plain, says in ((f'[echo]\npassword = {SECRET}\n', '', '"host" is required'),
                                  (f'[echo]\npassword = {SECRET}\n', '[echo]\nhost = h\nextra = 1\n', '"extra" is not a setting here'),
                                  (f'[echo]\npassword = {SECRET}\nhost = a\n', '[echo]\nhost = b\n', '"host" is already set in the secret'),
                                  (f'[other]\npassword = {SECRET}\n', '[echo]\nhost = h\n', '[other] is not a section here; the service reads [echo]')):
            self.put('cred', 'echo-secret', cred); self.put('etc', 'echo.conf', plain)
            got = self.fails(self.SHOW, declaration=self.WITH, settings=self.ACCEPTS)
            self.assertIn(says, got); self.assertNotIn(SECRET, got)

    fails = Starting.fails

    def test_run_ends_a_program_with_status_2_and_one_line_when_its_settings_are_wrong(self):
        self.put('etc', 'echo.conf', f'[echo]\nhost = h\npassword = {SECRET}\n')
        self.declare(self.WITH); self.owner('[echo]\nagents = scheduler\n')
        with self.assertRaises(SystemExit) as e: service.run(self.SHOW, settings=self.ACCEPTS, name='echo', stop=threading.Event())
        self.assertEqual(e.exception.code, 2)
        said = self.log.getvalue()
        self.assertTrue(said.startswith('service: ') and said.count('\n') == 1, said); self.assertNotIn(SECRET, said)

SERVICE_USER, AGENT_USER, OTHER_USER, CALLERS = 61001, 61002, 61003, 61009
CHILD = """import os, socket, sys, time
sys.path.insert(0, sys.argv[1])
from nobby_harness import service
s, path = service._listen(sys.argv[2], 'scheduler')
print('listening', flush=True)
s.setblocking(True); s.settimeout(float(sys.argv[3]))
try:
    while True:
        c, _ = s.accept(); c.sendall(b'ok\\n'); c.close()
except socket.timeout: pass
"""
CONNECT = """import socket, sys
s = socket.socket(socket.AF_UNIX)
try: s.connect(sys.argv[1]); print('connected' if s.recv(8) else 'nothing')
except OSError as e: print('refused')
"""

@unittest.skipUnless(os.geteuid() == 0, 'not run as root: who may connect to a socket in a directory root prepared is not proven here')
class WhoMayConnect(unittest.TestCase):
    """The service's socket directory as its unit prepares it: made by root, owned by the service's
    user, mode 0755. Any user connects; who is answered is the unit check's to decide, and is not
    tested here. The users and the group are numbers nobody on this machine has."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='svc'); self.addCleanup(shutil.rmtree, self.tmp)
        os.chmod(self.tmp, 0o755)
        shutil.copytree(os.path.join(HERE, '..', 'nobby_harness'), os.path.join(self.tmp, 'lib', 'nobby_harness'), ignore=shutil.ignore_patterns('__pycache__'))
        for d, _, files in os.walk(os.path.join(self.tmp, 'lib')):
            os.chmod(d, 0o755)
            for f in files: os.chmod(os.path.join(d, f), 0o644)
        self.root = os.path.join(self.tmp, 'echo'); os.mkdir(self.root)
        os.chown(self.root, SERVICE_USER, SERVICE_USER); os.chmod(self.root, 0o755)
        self.folder = os.path.join(self.root, 'scheduler'); self.sock = os.path.join(self.folder, 'socket')

    def service(self, seconds=3):
        p = subprocess.Popen([sys.executable, '-c', CHILD, os.path.join(self.tmp, 'lib'), self.root, str(seconds)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, user=SERVICE_USER, group=SERVICE_USER, extra_groups=[], env={'PATH': os.environ.get('PATH', '/usr/bin:/bin')}, cwd='/', umask=0o027)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close(), p.stderr.close()))
        self.assertEqual(p.stdout.readline(), 'listening\n', p.stderr.read() if p.poll() is not None else '')
        return p

    def connect(self, user, groups):
        r = subprocess.run([sys.executable, '-c', CONNECT, self.sock], capture_output=True, text=True, user=user, group=user, extra_groups=groups, cwd='/', timeout=30)
        return r.stdout.strip()

    def test_the_directory_is_0755_and_the_socket_0666_whatever_the_umask_of_the_service(self):
        self.service()                            # the unit sets UMask=0027; here the service is started with it
        f, s = os.stat(self.folder), os.stat(self.sock)
        self.assertEqual((f.st_uid, stat.S_IMODE(f.st_mode)), (SERVICE_USER, 0o755))
        self.assertEqual((s.st_uid, stat.S_IMODE(s.st_mode)), (SERVICE_USER, 0o666))

    def test_a_user_in_no_group_of_the_service_connects(self):
        self.service()
        self.assertEqual(self.connect(AGENT_USER, []), 'connected')
        self.assertEqual(self.connect(OTHER_USER, []), 'connected')

    def test_a_directory_an_earlier_release_made_for_a_group_is_set_to_0755_at_the_next_start(self):
        # Release 0.8.3: root gave the service's directory to a group with the set-group-id bit, and the
        # service made each agent's directory 0750 inside it.
        os.chown(self.root, SERVICE_USER, CALLERS); os.chmod(self.root, 0o2750)
        os.mkdir(self.folder); os.chown(self.folder, SERVICE_USER, CALLERS); os.chmod(self.folder, 0o2750)
        self.service()
        self.assertEqual(stat.S_IMODE(os.stat(self.folder).st_mode) & 0o777, 0o755)
        self.assertEqual(stat.S_IMODE(os.stat(self.sock).st_mode), 0o666)
        self.assertEqual(self.connect(AGENT_USER, [CALLERS]), 'connected')        # the user of an agent of that release
        self.assertEqual(self.connect(OTHER_USER, []), 'refused')                 # the directory above still admits the group only

class Launcher(Base):
    """libexec/run-service itself, started the way its unit starts it."""
    SH = os.path.join(HERE, '..', 'libexec', 'run-service')

    def program(self, text='#!/bin/sh\necho "started as $NOBBY_SERVICE with $# arguments"\n', mode=0o755):
        path = os.path.join(self.tmp.name, 'serve'); self.put('', 'serve', text); os.chmod(path, mode)
        return path

    def sh(self, *argv):
        env = {**os.environ, 'PYTHONPATH': os.path.join(HERE, '..')}
        return subprocess.run([self.SH, *argv], env=env, cwd=self.tmp.name, capture_output=True, text=True, timeout=30)

    def test_it_is_executable(self):
        self.assertTrue(os.access(self.SH, os.X_OK))

    def test_it_starts_the_program_the_declaration_names_and_tells_it_which_service_it_is(self):
        self.declare(DECLARATION.replace('/usr/lib/example/serve', self.program()))
        r = self.sh('echo')
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, 'started as echo with 0 arguments\n', ''))

    def test_the_programs_own_exit_status_is_the_launchers(self):
        self.declare(DECLARATION.replace('/usr/lib/example/serve', self.program('#!/bin/sh\nexit 7\n')))
        self.assertEqual(self.sh('echo').returncode, 7)

    def test_what_cannot_be_started_is_exit_2_and_one_line(self):
        self.assertEqual((self.sh('echo').returncode, self.sh('echo').stderr), (2, 'run-service: no service named "echo" is declared\n'))
        self.declare(DECLARATION.replace('leaves-machine', 'explodes'))
        r = self.sh('echo'); self.assertEqual(r.returncode, 2); self.assertIn('which is not an effect', r.stderr); self.assertEqual(r.stderr.count('\n'), 1)
        self.declare()
        r = self.sh('echo'); self.assertEqual(r.returncode, 2); self.assertIn('which is not an executable file', r.stderr)
        self.declare(DECLARATION.replace('/usr/lib/example/serve', self.program(mode=0o644)))
        r = self.sh('echo'); self.assertEqual(r.returncode, 2); self.assertIn('which is not an executable file', r.stderr)

    def test_usage(self):
        for argv in ((), ('echo', 'extra')):
            r = self.sh(*argv); self.assertEqual((r.returncode, r.stderr), (2, 'usage: run-service NAME\n'))

    def test_a_file_in_the_current_directory_cannot_mock_for_the_library(self):
        self.put('', 'nobby_harness.py', 'raise SystemExit("the wrong module was imported")\n')
        self.declare(DECLARATION.replace('/usr/lib/example/serve', self.program()))
        self.assertEqual(self.sh('echo').returncode, 0)

if __name__ == '__main__':
    unittest.main()
