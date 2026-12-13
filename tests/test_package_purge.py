#!/usr/bin/env python3
"""Tests of what apt-get purge removes and leaves (packaging/debian/nobby-agents-harness.postrm), and
of what apt-get remove stops (packaging/debian/nobby-agents-harness.prerm).

The purge script is run by sh with the argument purge, on a copy in which /etc/ and /var/lib/ are
paths under a temporary directory. So these test which files the script removes and which it
leaves. They do not test dpkg, debhelper's part of the script (the #DEBHELPER# line is removed
from the copy), or systemd: no unit is stopped and none is disabled here. The run of apt-get
purge on a machine is in docs/trials/agent-identity.md. Nothing leaves this machine.
Run: python3 tests/test_package_purge.py
"""
import inspect, os, subprocess, sys, tempfile, unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from nobby_harness import hosts_cli, keys_cli, service_cli
DEBIAN = os.path.join(REPO, 'packaging', 'debian')

class Purge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.top = self.tmp.name

    def put(self, path, text, link=None):
        full = self.top + path
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if link: os.symlink(link, full)
        else:
            with open(full, 'w') as f: f.write(text)
        return full

    def there(self, path): return os.path.lexists(self.top + path)

    def purge(self, argument='purge'):
        with open(os.path.join(DEBIAN, 'nobby-agents-harness.postrm')) as f: script = f.read()
        script = script.replace('#DEBHELPER#', '').replace(' /etc/', f' {self.top}/etc/').replace(' /var/lib/', f' {self.top}/var/lib/')
        self.assertNotIn(' /etc/', script); self.assertNotIn(' /var/lib/', script)
        done = subprocess.run(['sh', '-c', script, 'postrm', argument], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ''))

    def machine(self):
        """What the commands of a set-up machine wrote, with the first line each command writes."""
        self.put('/etc/systemd/system/multi-user.target.wants/nobby-service@echo.service', None, link='/usr/lib/systemd/system/nobby-service@.service')
        self.put('/etc/systemd/system/nobby-service@echo.service.d/10-private-item.conf', service_cli._dropin_text('echo', 'echo-secret'))
        self.put('/etc/tmpfiles.d/nobby-service-echo.conf', service_cli._tmpfile_text('echo'))
        self.put('/etc/systemd/system/nobby-key-proxy.service.d/10-keys.conf', '# Written by nobby keys add: the keys the proxy holds, as secrets of its unit.\n[Service]\n')
        self.put('/etc/nobby-agents/key-proxy.conf', '# Written by nobby keys add. The key proxy holds the keys of these model services.\n[key-proxy]\n')
        self.put('/etc/nobby-agents/hosts/nobby-telemetry.conf', '# Written by nobby network. The hosts this agent may reach through the egress proxy.\n[hosts]\n')

    def test_the_first_lines_the_script_matches_are_the_ones_the_commands_write(self):
        self.assertTrue(service_cli._dropin_text('echo', 'x').startswith('# Written by nobby services add echo,'))
        self.assertTrue(service_cli._tmpfile_text('echo').startswith('# Written by nobby services add echo.'))
        self.assertIn("'# Written by nobby keys add: ", inspect.getsource(keys_cli)); self.assertIn("'# Written by nobby keys add. ", inspect.getsource(keys_cli))
        self.assertIn("'# Written by nobby network. ", inspect.getsource(hosts_cli.save))

    def test_purge_removes_what_the_commands_wrote_for_the_units_of_the_package(self):
        self.machine(); self.purge()
        for path in ('/etc/systemd/system/multi-user.target.wants/nobby-service@echo.service', '/etc/systemd/system/nobby-service@echo.service.d',
                     '/etc/tmpfiles.d/nobby-service-echo.conf', '/etc/systemd/system/nobby-key-proxy.service.d', '/etc/nobby-agents/key-proxy.conf',
                     '/etc/nobby-agents/hosts', '/etc/nobby-agents'):
            self.assertFalse(self.there(path), path)
        self.assertTrue(self.there('/etc/systemd/system/multi-user.target.wants')); self.assertTrue(self.there('/etc/tmpfiles.d'))

    def test_purge_removes_the_files_releases_0_8_1_to_0_8_3_wrote(self):
        self.put('/etc/systemd/system/nobby-service@echo.service.d/10-private-item.conf', "# Written by nobby-service setup echo, from the service's declaration. The next setup writes\n[Service]\n")
        self.put('/etc/tmpfiles.d/nobby-service-echo.conf', '# Written by nobby-service setup echo. The rest of the comment is not matched.\nd /run/x 2750 a b -\n')
        self.put('/etc/tmpfiles.d/nobby-service-mail.conf', '# Written by nobby services add mail. The socket directory of the shared service mail: its\nd /run/y 2750 a b -\n')
        self.put('/etc/systemd/system/nobby-key-proxy.service.d/10-keys.conf', '# Written by nobby-keys setup: the rest of the comment is not matched.\n[Service]\n')
        self.put('/etc/nobby-agents/key-proxy.conf', '# Written by nobby-keys setup. The key proxy holds the keys of these model services.\n')
        self.purge()
        for path in ('/etc/systemd/system/nobby-service@echo.service.d', '/etc/tmpfiles.d/nobby-service-echo.conf', '/etc/tmpfiles.d/nobby-service-mail.conf',
                     '/etc/systemd/system/nobby-key-proxy.service.d', '/etc/nobby-agents/key-proxy.conf'):
            self.assertFalse(self.there(path), path)

    def test_purge_leaves_a_file_at_one_of_those_paths_that_the_harness_did_not_write_and_its_directory(self):
        mine = '# The owner wrote this file.\n[Service]\nEnvironment=X=1\n'
        kept = ['/etc/systemd/system/nobby-service@echo.service.d/10-private-item.conf', '/etc/tmpfiles.d/nobby-service-echo.conf',
                '/etc/systemd/system/nobby-key-proxy.service.d/10-keys.conf', '/etc/nobby-agents/key-proxy.conf', '/etc/nobby-agents/hosts/nobby-telemetry.conf']
        for path in kept: self.put(path, mine)
        self.purge()
        for path in kept: self.assertTrue(self.there(path), path)

    def test_purge_leaves_what_the_owner_created_and_another_drop_in_of_the_same_unit(self):
        self.machine()
        kept = [self.put('/etc/systemd/system/nobby-service@echo.service.d/50-owner.conf', '[Service]\nMemoryMax=1G\n'),
                self.put('/etc/systemd/system/nobby-key-proxy.service.d/50-owner.conf', '[Service]\nMemoryMax=1G\n'),
                self.put('/etc/nobby-agents/hosts/mailer.conf', '# Written by nobby network. The hosts this agent may reach through the egress proxy.\n[hosts]\n'),
                self.put('/etc/nobby-agents/services.conf', '[echo]\nagents = mailer\n'),
                self.put('/etc/systemd/system/agent-mailer.service', '[Service]\n'),
                self.put('/etc/systemd/system/multi-user.target.wants/agent-mailer.service', None, link='/etc/systemd/system/agent-mailer.service')]
        self.purge()
        for full in kept: self.assertTrue(os.path.lexists(full), full)
        self.assertFalse(self.there('/etc/systemd/system/nobby-service@echo.service.d/10-private-item.conf'))
        self.assertFalse(self.there('/etc/nobby-agents/hosts/nobby-telemetry.conf'))

    def test_remove_without_purge_removes_none_of_them(self):
        self.machine(); self.purge('remove')
        for path in ('/etc/systemd/system/multi-user.target.wants/nobby-service@echo.service', '/etc/tmpfiles.d/nobby-service-echo.conf', '/etc/nobby-agents/key-proxy.conf'):
            self.assertTrue(self.there(path), path)

    def test_purge_on_a_machine_where_no_command_was_run_succeeds(self):
        self.purge()


class Remove(unittest.TestCase):
    def lines(self):
        with open(os.path.join(DEBIAN, 'nobby-agents-harness.prerm')) as f: return [l.strip() for l in f.read().splitlines() if l.strip() and not l.startswith('#')]

    def test_remove_stops_every_instance_of_the_shared_service_template_and_an_upgrade_stops_none(self):
        lines = self.lines()
        at = lines.index('if [ -z "$DPKG_ROOT" ] && [ "$1" = "remove" ] && [ -d /run/systemd/system ]; then')
        self.assertEqual(lines[at + 1:at + 3], ["deb-systemd-invoke stop 'nobby-service@*.service' >/dev/null || true", 'fi'])
        self.assertEqual(sum('deb-systemd-invoke' in l or 'systemctl' in l for l in lines), 1)
        with open(os.path.join(DEBIAN, 'nobby-agents-harness.prerm')) as f: self.assertTrue(f.read().endswith('\n#DEBHELPER#\n'))

if __name__ == '__main__':
    unittest.main()
