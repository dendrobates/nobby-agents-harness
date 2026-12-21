# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Rick Clark
"""The files the package nobby-desktop installs (packaging/debian/nobby-desktop.*, desktop/data), read as text. No
package is built and nothing is installed: these test that each file named exists and has the form its consumer
reads, and that the launcher finds its package through the symbolic link the package makes. Not tested here:
dh_python3, lintian, desktop-file-validate, appstreamcli, and an installed package (docs/trials/desktop.md)."""
import configparser, os, re, shutil, subprocess, sys, tempfile, unittest
import xml.etree.ElementTree as ET
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEBIAN, DATA = os.path.join(REPO, 'packaging', 'debian'), os.path.join(REPO, 'desktop', 'data')
ID = 'dev.nobbyagents.Desktop'

def read(*path): return open(os.path.join(*path), encoding='utf-8').read()

def installs():
    """packaging/debian/nobby-desktop.install -> [(source pattern, destination directory)]."""
    return [tuple(line.split()) for line in read(DEBIAN, 'nobby-desktop.install').splitlines() if line.strip()]

class Package(unittest.TestCase):
    def test_every_source_of_the_install_list_exists_and_every_module_of_the_program_is_installed(self):
        import glob
        for source, destination in installs():
            self.assertTrue(glob.glob(os.path.join(REPO, source)), source); self.assertTrue(destination.startswith('usr/share/'), destination)
        self.assertIn(('desktop/nobby_desktop/*.py', 'usr/share/nobby-desktop/nobby_desktop/'), installs())
        self.assertEqual(os.listdir(os.path.join(REPO, 'desktop', 'nobby_desktop')).count('__init__.py'), 1)
        nested = [d for d in os.listdir(os.path.join(REPO, 'desktop', 'nobby_desktop')) if os.path.isdir(os.path.join(REPO, 'desktop', 'nobby_desktop', d)) and d != '__pycache__']
        self.assertEqual(nested, [])                                 # a subpackage would need its own line of the install list

    def test_the_command_is_a_symbolic_link_to_the_launcher_which_finds_the_package_beside_its_real_path(self):
        self.assertEqual(read(DEBIAN, 'nobby-desktop.links').split(), ['usr/share/nobby-desktop/bin/nobby-desktop', 'usr/bin/nobby-desktop'])
        with tempfile.TemporaryDirectory() as root:
            share = os.path.join(root, 'usr', 'share', 'nobby-desktop')
            os.makedirs(os.path.join(share, 'bin')); os.makedirs(os.path.join(share, 'nobby_desktop')); os.makedirs(os.path.join(root, 'usr', 'bin'))
            shutil.copy(os.path.join(REPO, 'desktop', 'bin', 'nobby-desktop'), os.path.join(share, 'bin'))
            open(os.path.join(share, 'nobby_desktop', '__init__.py'), 'w').close()
            with open(os.path.join(share, 'nobby_desktop', 'app.py'), 'w') as f: f.write('def main():\n    print(__file__)\n    return 7\n')      # in place of the window
            os.symlink(os.path.join(share, 'bin', 'nobby-desktop'), os.path.join(root, 'usr', 'bin', 'nobby-desktop'))
            ran = subprocess.run([sys.executable, '-I', os.path.join(root, 'usr', 'bin', 'nobby-desktop')], capture_output=True, text=True, cwd='/')
        self.assertEqual((ran.returncode, ran.stdout.strip()), (7, os.path.join(os.path.realpath(share), 'nobby_desktop', 'app.py')), ran.stderr)
        self.assertTrue(os.access(os.path.join(REPO, 'desktop', 'bin', 'nobby-desktop'), os.X_OK))

    def test_the_control_stanza_depends_on_the_harness_of_this_release_and_on_gtk_and_nothing_depends_on_or_recommends_it(self):
        stanzas = {re.search(r'^Package: (\S+)', s, re.M).group(1): s for s in read(DEBIAN, 'control').split('\n\n') if s.startswith('Package:')}
        desktop = stanzas['nobby-desktop']
        for needed in ('nobby-agents-harness (>= 0.8.6)', 'pkexec', 'python3-gi', 'gir1.2-gtk-4.0', 'gir1.2-adw-1 (>= 1.9)', '${python3:Depends}', '${misc:Depends}'): self.assertIn(needed, desktop)
        self.assertIn('Architecture: all', desktop)
        for name, stanza in stanzas.items():
            if name != 'nobby-desktop': self.assertNotIn('nobby-desktop', stanza, name)
        self.assertEqual(read(DEBIAN, 'nobby-desktop.manpages').split(), ['debian/nobby-desktop.1'])
        self.assertTrue(read(DEBIAN, 'nobby-desktop.1').startswith('.TH NOBBY-DESKTOP 1 '))
        self.assertEqual([f for f in os.listdir(DEBIAN) if re.match(r'nobby-desktop\.(pre|post)(inst|rm)$', f)], [])     # no maintainer script is written

class Data(unittest.TestCase):
    def test_the_desktop_entry_runs_the_command_and_names_the_icon_of_the_application_id(self):
        entry = configparser.ConfigParser(interpolation=None); entry.optionxform = str
        entry.read(os.path.join(DATA, f'{ID}.desktop'), encoding='utf-8')
        e = entry['Desktop Entry']
        self.assertEqual((e['Type'], e['Exec'], e['Icon'], e['Terminal']), ('Application', 'nobby-desktop', ID, 'false'))
        self.assertTrue(e['Name'] and e['Comment']); self.assertTrue(e['Categories'].endswith(';')); self.assertIn('System', e['Categories'].split(';'))
        self.assertIn((f'desktop/data/{ID}.desktop', 'usr/share/applications/'), installs())
        app = read(REPO, 'desktop', 'nobby_desktop', 'app.py')
        self.assertIn(f"ID = '{ID}'", app)                             # the window's application ID is the name of the desktop entry

    def test_the_metainfo_is_a_desktop_application_component_with_the_same_id_licenses_and_launchable(self):
        c = ET.parse(os.path.join(DATA, f'{ID}.metainfo.xml')).getroot()
        self.assertEqual((c.tag, c.get('type'), c.findtext('id')), ('component', 'desktop-application', ID))
        self.assertEqual((c.findtext('metadata_license'), c.findtext('project_license')), ('CC0-1.0', 'Apache-2.0'))
        self.assertEqual((c.find('launchable').get('type'), c.findtext('launchable')), ('desktop-id', f'{ID}.desktop'))
        self.assertEqual(c.findtext('provides/binary'), 'nobby-desktop')
        self.assertTrue(c.findtext('name') and c.findtext('summary') and c.find('description/p') is not None)
        self.assertFalse(c.findtext('summary').endswith('.'))
        self.assertTrue(all(u.text.startswith('https://') for u in c.findall('url')))
        self.assertIn((f'desktop/data/{ID}.metainfo.xml', 'usr/share/metainfo/'), installs())

    def test_the_two_icons_are_svg_documents_named_for_the_application_id_in_the_hicolor_theme(self):
        for name, where, box in ((f'{ID}.svg', 'usr/share/icons/hicolor/scalable/apps/', '0 0 128 128'), (f'{ID}-symbolic.svg', 'usr/share/icons/hicolor/symbolic/apps/', '0 0 16 16')):
            root = ET.parse(os.path.join(DATA, name)).getroot()
            self.assertEqual((root.tag, root.get('viewBox')), ('{http://www.w3.org/2000/svg}svg', box))
            self.assertIn((f'desktop/data/{name}', where), installs())
            text = read(DATA, name)
            for refused in ('<image', 'href', '<script', '<text'): self.assertNotIn(refused, text, name)      # nothing fetched, embedded or scripted, and no font

    def test_the_policy_file_has_one_action_for_each_command_run_through_pkexec_each_auth_admin_for_usr_bin_nobby(self):
        import xml.etree.ElementTree as ET
        self.assertIn(('desktop/data/dev.nobbyagents.nobby.policy', 'usr/share/polkit-1/actions/'), installs())
        sys.path.insert(0, os.path.join(REPO, 'desktop'))
        from nobby_desktop import client
        actions = ET.parse(os.path.join(REPO, 'desktop', 'data', 'dev.nobbyagents.nobby.policy')).getroot().findall('action')
        first = {}
        for action in actions:
            notes = {a.get('key'): a.text for a in action.findall('annotate')}
            self.assertEqual(notes['org.freedesktop.policykit.exec.path'], client.NOBBY)
            self.assertEqual(action.get('id'), 'dev.nobbyagents.nobby.' + notes['org.freedesktop.policykit.exec.argv1'])
            self.assertEqual({d.tag: d.text for d in action.find('defaults')}, {'allow_any': 'auth_admin', 'allow_inactive': 'auth_admin', 'allow_active': 'auth_admin'})
            self.assertTrue(action.find('message').text.startswith('Authentication is required to '))
            first[notes['org.freedesktop.policykit.exec.argv1']] = action.get('id')
        self.assertEqual(sorted(first), ['adopt', 'paths', 'remove', 'run'])
        self.assertEqual(client.adopt('bot', ['/usr/bin/true'], {}, 'c' * 64).argv[:3], [client.PKEXEC, client.NOBBY, 'adopt'])      # argv1 of the apply is the action's

    def test_the_guide_and_the_man_page_name_no_view_or_command_the_program_does_not_have(self):
        sys.path.insert(0, os.path.join(REPO, 'desktop'))
        from nobby_desktop import client
        guide, man = read(REPO, 'docs', 'desktop.md'), read(DEBIAN, 'nobby-desktop.1')
        for command in client.COMMANDS: self.assertIn(f'nobby {command}', guide)
        self.assertEqual(sorted(set(re.findall(r'`nobby ((?:network |telemetry )?(?:list|show))[ `]', guide))), sorted([*(c for c in client.COMMANDS if c != 'adopt'), 'telemetry list']))
        for view in ('Agents', 'Permissions', 'Activity'): self.assertIn(f'.B {view}\n', man); self.assertIn(f'| {view} |', guide)
        self.assertIn(f'{client.TIMEOUT["list"]} s', guide); self.assertIn(f'{client.TIMEOUT["telemetry show"]} s', guide); self.assertIn(f'{client.LIMIT // (1024 * 1024)} MiB', guide)

if __name__ == '__main__': unittest.main()
