"""Installing and upgrading, into a temporary folder: python3 -m unittest tests.test_install"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='cu-test-')
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.dest = self.tmp / 'root'
        self.conf = self.dest / 'etc' / 'dockback.toml'
        for app in 'apps/one', 'apps/two', 'other apps/three':
            (self.tmp / app).mkdir(parents=True)
        self.docker('\n'.join(str(self.tmp / a) for a in ('apps/one', 'apps/two', 'other apps/three', 'gone/four')) + '\n')

    def docker(self, folders):
        """A docker that knows only which folders the running apps were started from."""
        (self.tmp / 'bin').mkdir(exist_ok=True)
        (self.tmp / 'folders').write_text(folders)
        (self.tmp / 'bin' / 'docker').write_text(f'#!/bin/sh\ncase $1 in ps) echo x;; inspect) cat "{self.tmp}/folders";; esac\n')
        (self.tmp / 'bin' / 'docker').chmod(0o755)

    def install(self, *args, code=0):
        env = os.environ | {'DESTDIR': str(self.dest), 'PATH': f'{self.tmp}/bin:' + os.environ['PATH']}
        p = subprocess.run(['sh', ROOT / 'install.sh', *args], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def release(self):
        """A folder like a release's downloads."""
        shutil.copytree(ROOT, self.tmp / 'source', ignore=shutil.ignore_patterns('.*', 'build', 'tests', '__pycache__'))
        subprocess.run(['make', '-s', 'dist', 'VERSION=0.0.1'], cwd=self.tmp / 'source', check=True, stdout=subprocess.DEVNULL)
        return self.tmp / 'source' / 'build'

    def piped(self, script, release, *args):
        """As "curl ... | sh" runs it, in a folder that also has a "dockback"."""
        env = os.environ | {'DESTDIR': str(self.dest), 'DOCKBACK_RELEASE': f'file://{release}', 'PATH': f'{self.tmp}/bin:' + os.environ['PATH'],
                            'TMPDIR': str(self.tmp / 'bin')}
        p = subprocess.run(['sh', '-s', '--', *args], input=script, capture_output=True, text=True, env=env, cwd=ROOT)
        self.assertEqual(sorted(f.name for f in (self.tmp / 'bin').iterdir()), ['docker'], 'the download is cleaned up')
        return p.returncode, p.stdout + p.stderr

    def test_one_command_downloads_installs_upgrades_and_removes(self):
        script, release = (ROOT / 'install.sh').read_text(), self.release()
        code, out = self.piped(script, release)
        self.assertEqual(code, 0, out)
        self.assertIn('Installed dockback 0.0.1', out)
        self.assertEqual(tomllib.loads(self.conf.read_text())['stacks_dir'][0], f'{self.tmp}/apps')
        self.assertIn('Upgraded to dockback 0.0.1', self.piped(script, release)[1])
        self.assertIn('Dockback is removed', self.piped(script, release, '--uninstall')[1])
        self.assertFalse((self.dest / 'usr/local/sbin/dockback').exists())

    def test_a_damaged_download_is_not_installed(self):
        script, release = (ROOT / 'install.sh').read_text(), self.release()
        with (release / 'dockback-0.0.1.tar.gz').open('ab') as f:
            f.write(b'x')
        code, out = self.piped(script, release)
        self.assertEqual(code, 1)
        self.assertIn('does not match its checksum', out)
        code, out = self.piped(script, self.tmp / 'nothing')
        self.assertEqual(code, 1)
        self.assertIn('could not download', out)
        self.assertFalse(self.dest.exists())

    def test_half_a_script_does_nothing(self):
        script, release = (ROOT / 'install.sh').read_text(), self.release()
        end = len(script.rstrip())
        for cut in [*range(0, end, 97), *range(end - 200, end)]:
            self.piped(script[:cut], release)
            self.assertFalse(self.dest.exists(), f'cut after {cut} of {end} characters')

    def test_the_first_install_finds_the_folders_of_the_running_apps(self):
        out = self.install()
        self.assertIn('Your apps are in', out)
        settings = tomllib.loads(self.conf.read_text())
        self.assertEqual(settings['stacks_dir'], [f'{self.tmp}/apps', f'{self.tmp}/other apps'], 'most used first, and only folders that exist')
        self.assertEqual(self.conf.stat().st_mode & 0o077, 0)
        self.assertEqual((self.dest / 'usr/local/sbin/dockback').stat().st_mode & 0o777, 0o755)
        self.assertEqual(len(list((self.dest / 'etc/systemd/system').iterdir())), 4)

    def test_an_app_right_under_the_root_does_not_make_the_whole_disk_a_folder_of_apps(self):
        self.docker(f'/tmp\n{self.tmp}/apps/one\n')
        self.install()
        self.assertEqual(tomllib.loads(self.conf.read_text())['stacks_dir'], [f'{self.tmp}/apps'])

    def test_nothing_is_replaced_or_removed_halfway_through_an_update(self):
        self.install()
        for where in '/var/lib/dockback', '/srv/restore points':
            self.conf.write_text(f'copies_dir = "{where}"\n')
            journal = self.dest / where[1:] / 'in-progress.json'
            journal.parent.mkdir(parents=True)
            journal.write_text('{}')
            self.assertIn('dockback recover', self.install(code=1))
            self.assertIn('dockback recover', self.install('--uninstall', code=1))
            self.assertTrue((self.dest / 'usr/local/sbin/dockback').exists())
            journal.unlink()
        self.assertIn('/srv/restore points', self.install('--uninstall'))

    def test_without_running_apps_it_says_what_to_set(self):
        self.docker('')
        self.assertIn('Set stacks_dir', self.install())
        self.assertEqual(tomllib.loads(self.conf.read_text())['stacks_dir'], '/opt/stacks')

    def test_upgrading_and_removing_keep_the_settings(self):
        self.install()
        self.conf.write_text('mine')
        program = self.dest / 'usr/local/sbin/dockback'
        program.write_text('old')
        self.assertIn('Upgraded to', self.install())
        self.assertEqual((self.conf.read_text(), program.read_bytes()), ('mine', (ROOT / 'dockback').read_bytes()))
        self.install('--uninstall')
        self.assertEqual([p.name for p in self.dest.rglob('*') if p.is_file()], ['dockback.toml'])
        self.assertIn('unknown option', self.install('--nonsense', code=1))


if __name__ == '__main__':
    unittest.main()
