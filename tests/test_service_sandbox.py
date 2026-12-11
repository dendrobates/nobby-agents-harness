#!/usr/bin/env python3
"""Tests of a shared service called from inside the sandbox: which sockets a grant shows an
agent, and what a service answers on each (docs/design/services.md, "Caller identification").

A service here is serve() in a thread of this process, on sockets in a temporary directory. The
caller is a program run through the real libexec/sandbox, with bwrap, on this machine. It is in
no agent's unit, so the lookup of the caller's unit is replaced (tests/test_service.py says how):
by default a caller is taken for the agent whose socket it connected to, and the tests of a
caller on another agent's socket name the unit it is in. So these test what the sandbox shows and
what serve() does with a unit, not the lookup. They test nothing about a service's unit or its
user.
Where bwrap cannot run, every test is skipped and nothing is proven. Nothing leaves this
machine. Run: python3 tests/test_service_sandbox.py
"""
import os, subprocess, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '..'))
sys.path.insert(0, HERE)
from test_service import Running
from test_sandbox import SANDBOX, bwrap_runs

WHO = lambda agent, args, settings: agent
CALL = """import sys
from nobby_harness import service
r = service.call('echo', 'echo', agent=sys.argv[1] if len(sys.argv) > 1 else None)
print(r.result if r.ok else 'ERROR ' + r.error)
"""

@unittest.skipUnless(bwrap_runs(), 'bwrap cannot run here: who a service takes a sandboxed agent for is not proven')
class InTheSandbox(Running):
    """Two agents the owner lists, scheduler and gmail. The temporary directory is under a directory the
    sandbox replaces with an empty one, so the caller sees a socket only when a grant adds it back."""
    def setUp(self):
        super().setUp()
        self.start({'echo': WHO, 'quiet': WHO}, agents='scheduler gmail')
        self.run_root = os.path.join(self.tmp.name, 'run')

    def call(self, *grants, claim=None):
        env = {k: v for k, v in os.environ.items() if k not in ('NOBBY_AGENTS_STATE', 'NOBBY_AGENTS_ETC', 'CREDENTIALS_DIRECTORY')}
        env.update({'PYTHONPATH': REPO, 'XDG_RUNTIME_DIR': os.path.join(self.tmp.name, 'runtime')})
        os.makedirs(env['XDG_RUNTIME_DIR'], exist_ok=True)
        argv = [SANDBOX, '--ro', REPO, *grants, '--', sys.executable, '-P', '-c', CALL] + ([claim] if claim else [])
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def directory(self, agent): return os.path.join(self.run_root, 'echo', agent)

    def test_the_temporary_directory_is_hidden_inside_so_only_a_grant_shows_a_socket(self):
        self.assertEqual(self.call(), 'ERROR unavailable')
        self.assertEqual(self.call(claim='scheduler'), 'ERROR unavailable')

    def test_an_agent_granted_its_own_socket_directory_is_identified_as_itself_without_stating_its_name(self):
        self.assertEqual(self.call('--ro-try', self.directory('scheduler')), 'scheduler')
        self.assertEqual(self.call('--ro-try', self.directory('gmail')), 'gmail')

    def test_an_agent_granted_its_own_socket_directory_cannot_impersonate_another(self):
        self.assertEqual(self.call('--ro-try', self.directory('scheduler'), claim='gmail'), 'ERROR unavailable')

    def test_an_agent_granted_the_whole_directory_or_one_above_it_is_denied_on_another_agents_socket(self):
        # nobby check reports such a grant. The agent then sees every socket, and the service
        # answers it only on its own.
        self.caller = ('scheduler', 'agent-scheduler.service')
        for grant in (os.path.join(self.run_root, 'echo'), self.run_root):
            self.assertEqual(self.call('--ro-try', grant, claim='gmail'), 'ERROR denied', grant)
            self.assertEqual(self.call('--ro-try', grant, claim='scheduler'), 'scheduler', grant)

    def test_outside_the_sandbox_a_process_of_an_agents_unit_is_denied_on_another_agents_socket(self):
        self.caller = ('scheduler', 'agent-scheduler.service')
        r = subprocess.run([sys.executable, '-P', '-c', CALL, 'gmail'], env={**os.environ, 'PYTHONPATH': REPO}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), 'ERROR denied')

    def test_outside_the_sandbox_a_process_in_no_agents_unit_is_denied_on_every_socket(self):
        self.caller = (None, None)
        for agent in ('scheduler', 'gmail'):
            r = subprocess.run([sys.executable, '-P', '-c', CALL, agent], env={**os.environ, 'PYTHONPATH': REPO}, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.stdout.strip(), 'ERROR denied', agent)

if __name__ == '__main__':
    unittest.main()
