#!/usr/bin/env python3
"""Tests of a shared service called from inside the sandbox: which agent the service takes a
caller for (docs/design/services.md, "Who is asking").

A service here is serve() in a thread of this process, on sockets in a temporary directory. The
caller is a program run through the real libexec/sandbox, with bwrap, on this machine. So these
test that the sandbox's mount namespace is what separates one agent from another, and what happens when a
unit adds back more than its own socket directory. They test nothing about a service's unit, its
user or the callers group; the service and the caller here are one user, as all agents are.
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

    def test_an_agent_granted_the_whole_directory_or_one_above_it_can_impersonate_any_agent_it_names(self):
        # This is what nobby check reports: such a grant gives up the separation.
        for grant in (os.path.join(self.run_root, 'echo'), self.run_root):
            self.assertEqual(self.call('--ro-try', grant, claim='gmail'), 'gmail', grant)
            self.assertEqual(self.call('--ro-try', grant, claim='scheduler'), 'scheduler', grant)

    def test_outside_the_sandbox_the_same_user_can_impersonate_any_agent_it_names(self):
        # All agents are one user. The separation is the sandbox, not the account.
        r = subprocess.run([sys.executable, '-P', '-c', CALL, 'gmail'], env={**os.environ, 'PYTHONPATH': REPO}, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.strip(), 'gmail')

if __name__ == '__main__':
    unittest.main()
