"""End-to-end tests: real updates of throwaway apps, in real containers.

They need Docker with Compose, rsync and root (copies keep file owners):

    sudo DOCKBACK_E2E=1 python3 -m unittest tests.test_e2e

Everything they make is named cu-test-..., lives in a temporary folder and is removed afterwards.
The classes do not depend on each other, so they can run at the same time.
"""
import http.server
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid

from tests import demo

TOOL = pathlib.Path(__file__).resolve().parent.parent / 'dockback'

# Like many real apps: a new version changes the data in a way the old version cannot read.
APP = '''#!/bin/sh
trap 'exit 0' TERM
have=$(cat /data/schema 2>/dev/null || echo 0)
[ "$have" -le "$SCHEMA" ] || { echo "data is from a newer version"; exit 1; }
echo "$SCHEMA" >/data/schema
[ -z "$BREAK" ] || { rm -f /data/precious; sh -c "$BREAK"; }
touch /tmp/ok
while :; do sleep 0.2; done
'''


def sh(*cmd, check=True, **kw):
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if check and p.returncode:
        raise AssertionError(f'{cmd}: {p.stdout}{p.stderr}')
    return p.stdout.strip()


@unittest.skipUnless(os.environ.get('DOCKBACK_E2E'), 'set DOCKBACK_E2E=1 to run')
class Case(unittest.TestCase):
    def setUp(self):
        self.id = 'cu-test-' + uuid.uuid4().hex[:8]
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix='cu-test-'))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.addCleanup(self.remove_images)
        sh('docker', 'run', '-d', '--name', f'{self.id}-registry', '-p', '127.0.0.1::5000', 'registry:2')
        self.addCleanup(sh, 'docker', 'rm', '-fv', f'{self.id}-registry')
        port = sh('docker', 'port', f'{self.id}-registry', '5000').splitlines()[0].rsplit(':', 1)[1]
        self.image = f'localhost:{port}/{self.id}'
        self.dir = self.tmp / 'stacks' / self.id
        self.data = self.dir / 'data'
        self.data.mkdir(parents=True)
        self.messages = []
        test = self

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                test.messages.append((self.path, json.dumps(body, ensure_ascii=False)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for kind in ('updates', 'alerts'):
            (self.tmp / kind).write_text(f'http://127.0.0.1:{server.server_port}/{kind}\n')

    def remove_images(self):
        tags = sh('docker', 'images', '--format', '{{.Repository}}:{{.Tag}}').splitlines()
        mine = [t for t in tags if self.id in t]
        if mine:
            sh('docker', 'rmi', '-f', *mine, check=False)

    def publish(self, schema, breaks='', name='', tag='latest'):
        """Publish a new version of the app, without telling the running stack."""
        ctx = self.tmp / 'build'
        ctx.mkdir(exist_ok=True)
        (ctx / 'app.sh').write_text(APP)
        (ctx / 'Dockerfile').write_text(
            f'FROM {self.base}\nCOPY app.sh /app.sh\nENV SCHEMA={schema} BREAK="{breaks}"\n'
            f'LABEL org.opencontainers.image.version={schema}.0 test={self.id}\nENTRYPOINT ["sh", "/app.sh"]\n')
        ref = f'{self.image}{name}:{tag}'
        # Building takes over the name, and Docker may forget an image without one.
        old = sh('docker', 'images', '-q', ref)
        if old:
            sh('docker', 'tag', ref, ref + '-old')
        sh('docker', 'build', '-q', '-t', ref, ctx)
        sh('docker', 'push', '-q', ref)
        if old:
            new = sh('docker', 'image', 'inspect', '-f', '{{.Id}}', ref)
            sh('docker', 'tag', ref + '-old', ref)
            sh('docker', 'rmi', ref + '-old')
            sh('docker', 'rmi', new, check=False)  # some versions of Docker keep it without a name: it should only be in the registry
            self.assertNotEqual(sh('docker', 'image', 'inspect', '-f', '{{len .RepoTags}}', new, check=False), '0', 'an unnamed image stayed behind')

    base = 'busybox:stable'

    def start(self, compose, settings=''):
        (self.dir / 'compose.yml').write_text(compose)
        self.conf = self.tmp / 'settings.toml'
        self.conf.write_text(f'''
stacks_dir = "{self.tmp}/stacks"
copies_dir = "{self.tmp}/copies"
min_free_gb = 1
[notify]
updates_file = "{self.tmp}/updates"
alerts_file = "{self.tmp}/alerts"
[defaults]
timeout = 20
settle = 4
stop_timeout = 5
[stacks.{self.id}]
{settings}
''')
        self.addCleanup(self.compose, 'down', '-v', '-t', '1')
        self.compose('up', '-d', '--wait')

    def compose(self, *args):
        return sh('docker', 'compose', '-p', self.id, '-f', self.dir / 'compose.yml', *args)

    def tool(self, *args, code=0):
        p = subprocess.run([sys.executable, TOOL, '--config', self.conf, *args], capture_output=True, text=True)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def start_update(self):
        return subprocess.Popen([sys.executable, TOOL, '--config', self.conf, 'update'], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)


    def schema(self):
        return (self.data / 'schema').read_text().strip()

    def state(self, service='app'):
        c = self.compose('ps', '-aq', service)
        return json.loads(sh('docker', 'inspect', c))[0]

    def assertVersion(self, schema, service='app'):
        c = self.state(service)
        self.assertTrue(c['State']['Running'])
        self.assertIn(f'SCHEMA={schema}', c['Config']['Env'])
        self.assertEqual((c['State'].get('Health') or {}).get('Status', 'healthy'), 'healthy')

    def copies(self):
        d = self.tmp / 'copies' / self.id
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def simple(self, health=True, extra=''):
        check = 'healthcheck: {test: test -e /tmp/ok, interval: 1s, retries: 3}' if health else ''
        return f'''
services:
  app:
    image: {self.image}:latest
    restart: unless-stopped
    volumes: [./data:/data]
    {check}
{extra}'''


class Good(Case):
    def test_update_undo_and_undo_the_undo(self):
        self.publish(1)
        self.start(self.simple())
        (self.data / 'precious').write_text('one')
        os.chown(self.data / 'precious', 1234, 1234)
        self.assertIn('same', self.tool('update'))
        self.assertEqual(self.copies(), [])

        self.publish(2)
        self.assertIn('updated 1.0 → 2.0', self.tool('update'))
        self.assertVersion(2)
        self.assertEqual(self.schema(), '2')
        self.assertIn('✅ 1 updated ✅', self.messages[-1][1])
        self.assertIn('`1.0` → `2.0`', self.messages[-1][1])
        self.assertEqual(self.messages[-1][0], '/updates')
        first, = self.copies()

        (self.data / 'precious').write_text('two')
        (self.data / 'later').write_text('new file')
        out = self.tool('--yes', 'undo', self.id)
        self.assertVersion(1)
        self.assertEqual(self.schema(), '1')
        self.assertEqual((self.data / 'precious').read_text(), 'one')
        self.assertEqual((self.data / 'precious').stat().st_uid, 1234)
        self.assertFalse((self.data / 'later').exists())

        self.assertIn('failed before', self.tool('update'))
        self.assertVersion(1)

        safety = next(c for c in self.copies() if c != first)
        self.assertIn(safety, out)
        self.tool('--yes', 'undo', self.id, safety)
        self.assertVersion(2)
        self.assertEqual((self.data / 'precious').read_text(), 'two')
        self.assertTrue((self.data / 'later').exists())
        self.assertIn('same', self.tool('update'))
        failed = json.loads((self.tmp / 'copies' / 'state.json').read_text())['failed'][self.id]
        self.assertNotIn(self.state()['Image'], failed, 'a version you went back to is not a bad one')


class FullDisk(Case):
    def saved_images(self):
        return sorted(x for x in sh('docker', 'images', '--format', '{{.Repository}}:{{.Tag}}').splitlines() if self.id in x)

    def digests(self):
        """Of every image here, also of those without a name."""
        return sh('docker', 'images', '-a', '--digests', '--format', '{{.Digest}}').splitlines()

    def test_an_update_checks_the_space_before_and_after_the_download(self):
        self.publish(1)
        self.start(self.simple())
        self.publish(2)
        tool, before, saved = demo.load('dockback'), self.state(), self.saved_images()
        newest = sh('docker', 'buildx', 'imagetools', 'inspect', f'{self.image}:latest', '--format', '{{.Manifest.Digest}}')
        self.assertNotIn(newest, self.digests())
        real, room, pulls = shutil.disk_usage, [], []
        self.addCleanup(setattr, shutil, 'disk_usage', real)
        shutil.disk_usage = lambda p: real(p)._replace(free=room.pop(0))
        run = tool.run
        tool.run = lambda *a, **k: (pulls.append(a) if 'pull' in a else None, run(*a, **k))[1]
        compose = tool.Stack.compose
        tool.Stack.compose = lambda st, *a, **k: (pulls.append(a) if 'pull' in a else None, compose(st, *a, **k))[1]
        for room[:], downloads in ([10**6], False), ([10**15, 10**6], True):
            pulls.clear()
            stack = tool.Config(self.conf).stack(self.id)
            self.assertEqual(stack.update(), ('skipped', tool.NO_SPACE))
            self.assertEqual((bool(pulls), room, self.saved_images(), self.copies()), (downloads, [], saved, []))
            self.assertNotIn(newest, self.digests())
            self.assertEqual(self.state()['State']['StartedAt'], before['State']['StartedAt'])

    def test_a_rollback_checks_the_space_before_anything_stops(self):
        self.publish(1)
        self.start(self.simple())
        (self.data / 'big').write_bytes(os.urandom(10**7))
        self.publish(2)
        self.tool('update')
        (self.data / 'later').write_bytes(os.urandom(3 * 10**6))
        tool, before, copies, images = demo.load('dockback'), self.state(), self.copies(), self.saved_images()
        room = [10**6]
        real = shutil.disk_usage
        self.addCleanup(setattr, shutil, 'disk_usage', real)
        shutil.disk_usage = lambda p: real(p)._replace(free=10**9 + room[0])
        with self.assertRaisesRegex(tool.Problem, 'Not enough disk space .* Free up 1 GB'):
            tool.cmd_undo(tool.Config(self.conf), [self.id], True)
        now = self.state()
        self.assertEqual((now['Id'], now['State']['StartedAt']), (before['Id'], before['State']['StartedAt']))
        self.assertEqual((self.copies(), self.saved_images()), (copies, images))
        self.assertFalse((self.tmp / 'copies' / 'in-progress.json').exists())
        room[0] = 8 * 10**6  # less than the app, but the file that did not change takes no space
        self.assertEqual(tool.cmd_undo(tool.Config(self.conf), [self.id], True), 0)
        self.assertVersion(1)
        self.assertFalse((self.data / 'later').exists())
        self.assertEqual((self.data / 'big').stat().st_size, 10**7)


class Broken(Case):
    def test_unhealthy_update_is_put_back(self):
        self.publish(1)
        self.start(self.simple(), 'exclude = ["data/cache"]')
        (self.data / 'precious').write_text('keep me')
        (self.data / 'cache').mkdir()
        (self.data / 'cache' / 'big').write_text('not copied')
        self.publish(9, breaks='sleep 1000')
        self.assertIn('undone', self.tool('update', code=1))
        self.assertVersion(1)
        self.assertEqual(self.schema(), '1')
        self.assertEqual((self.data / 'precious').read_text(), 'keep me')
        self.assertEqual((self.data / 'cache' / 'big').read_text(), 'not copied')
        self.assertEqual(self.messages[0][0], '/alerts')
        self.assertEqual(len(self.messages), 1, 'a failed run must not also say that all is well')
        self.assertIn('Update failed', self.messages[0][1])
        self.assertIn(f'{self.id}-app-1 is unhealthy', self.messages[0][1])
        started = self.state()['State']['StartedAt']
        self.assertIn('failed before', self.tool('update'))
        self.assertEqual(self.state()['State']['StartedAt'], started, 'a known bad version must not stop the app')
        self.publish(2)
        self.assertIn('updated', self.tool('update'))
        self.assertVersion(2)


class BigVersion(Case):
    def test_next_major_version_and_back(self):
        self.publish(1, tag='1')
        self.publish(3)
        compose = self.simple().replace(':latest', ':1  # stays on 1')
        self.start(compose, f'watch = [{{service = "app", image = "{self.image}:latest", env = "SCHEMA", upgrade = true}}]')
        file = self.dir / 'compose.yml'
        self.tool('look')
        new = json.loads((self.tmp / 'copies' / 'new.json').read_text())
        self.assertEqual(new['majors'], {f'{self.id}/app': {'have': 1, 'newest': 3, 'upgrade': True}})
        self.assertEqual(new['updates'], {})

        self.publish(2, tag='2')
        self.assertIn('updated', self.tool('upgrade', self.id, 'app'))
        self.assertVersion(2)
        self.assertEqual(file.read_text(), compose.replace(':1 ', ':2 '), 'only the version changes, comments stay')

        self.publish(3, breaks='sleep 1000', tag='3')
        self.assertIn('undone', self.tool('upgrade', self.id, 'app', code=1))
        self.assertVersion(2)
        self.assertEqual(file.read_text(), compose.replace(':1 ', ':2 '), 'the compose file goes back too')
        self.assertIn('same', self.tool('update'))

        first = min(c for c in self.copies())
        self.tool('--yes', 'undo', self.id, first)
        self.assertVersion(1)
        self.assertEqual(self.schema(), '1')
        self.assertEqual(file.read_text(), compose)


class LookAndPause(Case):
    def test_look_changes_nothing_and_pause_is_respected(self):
        self.publish(1)
        self.start(self.simple())
        new = self.tmp / 'copies' / 'new.json'
        self.tool('look')
        self.assertEqual(json.loads(new.read_text())['updates'], {})
        self.publish(2)
        self.tool('look')
        found = json.loads(new.read_text())
        self.assertEqual(found['updates'], {self.id: ['app']})
        self.assertEqual(found['versions'][f'{self.id}/app'][1], '2.0', 'known without downloading it')
        self.assertEqual(self.messages, [])
        self.tool('pause', self.id)
        self.assertIn('paused', self.tool('update'))
        self.assertVersion(1)
        self.tool('resume', self.id)
        self.assertIn('updated', self.tool('update'))
        self.assertVersion(2)
        self.assertEqual(json.loads(new.read_text())['updates'], {})
        history = [json.loads(x)['result'] for x in (self.tmp / 'copies' / 'history.jsonl').read_text().splitlines()]
        self.assertEqual(history, ['checked', 'checked', 'paused', 'ran', 'resumed', 'updated', 'ran'])

        self.publish(9, breaks='sleep 1000')
        self.tool('update', code=1)
        self.assertIn('failed before', self.tool('update'))
        self.assertIn('undone', self.tool('--again', 'update', self.id, code=1), '--again tries it once more')
        self.assertVersion(2)


class SharedImage(Case):
    def test_image_already_pulled_by_another_stack(self):
        self.publish(1)
        self.start(self.simple())
        self.publish(9, breaks='sleep 1000')
        sh('docker', 'pull', '-q', f'{self.image}:latest')  # as if another stack using it was updated first
        self.assertIn('undone', self.tool('update', code=1))
        self.assertVersion(1)
        self.assertEqual(self.schema(), '1')


class CrashLoop(Case):
    def test_crash_loop_without_a_health_check_is_put_back(self):
        self.publish(1)
        self.start(self.simple(health=False))
        (self.data / 'precious').write_text('keep me')
        self.publish(9, breaks='kill 1; exit 1')
        self.assertIn('undone', self.tool('update', code=1))
        self.assertVersion(1)
        self.assertEqual((self.data / 'precious').read_text(), 'keep me')

    def test_busy_app_is_left_alone(self):
        self.publish(1)
        self.start(self.simple(), 'busy = "true"')
        self.publish(2)
        self.assertIn('App is busy', self.tool('update'))
        self.assertVersion(1)


    def test_backup_time_that_starts_during_the_download(self):
        """Nothing is touched until it ends, then the update goes on. A rollback doesn't wait."""
        self.publish(1)
        self.start(self.simple())
        self.publish(2)
        tool = demo.load('dockback')
        calls, seen = [], []

        def until(cfg, at=None):
            calls.append(time.time())
            if len(calls) == 4:  # asked at the start, before waiting, before the app, and after the download
                seen.append(calls[-1] + 3)
            if seen and time.time() < seen[0]:
                self.assertVersion(1)
                self.assertEqual(self.copies(), [])
                return seen[0]
            return None
        tool.Config.backup_until = until
        self.assertEqual(tool.main(['--config', str(self.conf), 'update']), 0)
        self.assertGreater(len(calls), 5)
        self.assertVersion(2)
        self.assertEqual(len(self.messages), 1)
        self.conf.write_text('backup_time = "00:00-23:59"\n' + self.conf.read_text())
        self.assertIn('It is backup time', self.tool('update', code=1))
        self.tool('--yes', 'undo', self.id)
        self.assertVersion(1)


class PowerCut(Case):
    def setUp(self):
        super().setUp()
        self.publish(1)
        self.start(self.simple())
        (self.data / 'precious').write_text('keep me')

    def recover_and_update(self):
        self.tool('recover')
        self.assertVersion(1)
        self.assertEqual(self.schema(), '1')
        self.assertEqual((self.data / 'precious').read_text(), 'keep me')
        self.assertIn('Interrupted', self.messages[-1][1])
        self.assertIn('updated', self.tool('update'), 'a power cut must not count against the new version')
        self.assertVersion(2)

    def test_while_copying(self):
        with open(self.data / 'big', 'wb') as f:
            for _ in range(400):
                f.write(os.urandom(2**20))
        self.publish(2)
        p = self.start_update()
        partial = self.tmp / 'copies' / self.id
        while not (partial.is_dir() and any(partial.rglob('.big.*'))):
            self.assertIsNone(p.poll())
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        self.assertFalse(any(partial.rglob('copy.json')))
        self.recover_and_update()
        self.assertEqual(len(self.copies()), 1, 'the half-made copy must be gone')

    def test_after_the_new_version_started(self):
        self.publish(2)
        p = self.start_update()
        while self.schema() != '2':
            self.assertIsNone(p.poll())
            time.sleep(0.02)
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        self.recover_and_update()


class Database(Case):
    base = 'postgres:16-alpine'

    def test_database_in_a_volume_is_put_back(self):
        db = f'{self.image}-db:latest'  # from the test's own registry, so that Docker Hub's limits don't matter
        if not sh('docker', 'images', '-q', self.base):
            sh('docker', 'pull', '-q', self.base)
        sh('docker', 'tag', self.base, db)
        sh('docker', 'push', '-q', db)
        self.publish(1)
        self.start(self.simple(extra=f'''
    environment: {{PGPASSWORD: example}}
    depends_on: {{db: {{condition: service_healthy}}}}
  db:
    image: {db}
    environment: {{POSTGRES_PASSWORD: example}}
    volumes: [db:/var/lib/postgresql/data]
    healthcheck: {{test: pg_isready -U postgres, interval: 1s, retries: 20}}
  off:
    image: {self.image}:latest
    volumes: [./data:/data]
volumes: {{db: {{}}}}
'''))
        self.compose('stop', '-t', '1', 'off')
        query = lambda q: self.compose('exec', '-T', 'db', 'psql', '-U', 'postgres', '-Atc', q)  # noqa: E731
        query("create table t(x int); insert into t select generate_series(1, 5000)")
        self.publish(9, breaks='psql -h db -U postgres -c \'drop table t\'; touch /data/dropped; sleep 1000')
        p = self.start_update()
        dropped, out = False, ''
        for line in p.stdout:
            out += line
            dropped = dropped or (self.data / 'dropped').exists()
        p.wait()
        self.assertEqual(p.returncode, 1, out)
        self.assertTrue(dropped, 'the broken version should have reached the database: ' + out)
        self.assertVersion(1)
        self.assertEqual(query('select count(*), sum(x) from t'), '5000|12502500')
        self.assertFalse(self.state('off')['State']['Running'], 'a service that was off must stay off')


if __name__ == '__main__':
    unittest.main()
