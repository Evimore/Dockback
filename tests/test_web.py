"""The web page: who gets in, and what a request may do. No Docker needed: python3 -m unittest tests.test_web"""
import concurrent.futures
import http.client
import json
import os
import pathlib
import re
import shutil
import tempfile
import threading
import time
import unittest
import urllib.parse

from tests import demo

web = demo.load('dockback-web')


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='cu-test-')
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        path = os.environ['PATH']
        self.addCleanup(os.environ.__setitem__, 'PATH', path)
        os.environ['PATH'] = f'{tmp.name}/bin:{path}'
        self.server = web.Server(('127.0.0.1', 0), web.Handler)
        self.port = self.server.server_port
        self.conf = demo.build(self.tmp, self.port)
        self.cfg = web.core.Config(self.conf)
        self.login = web.Login(self.cfg)
        web.Handler.conf, web.Handler.login, web.Handler.cfg = str(self.conf), self.login, self.cfg
        web.Handler.job = web.Job(str(self.conf), self.cfg)
        self.ran = []
        web.Handler.job.start = lambda *args: self.ran.append(args) or True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cookie = ''

    def ask(self, method, path, form=None, **headers):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        self.addCleanup(c.close)
        h = {'Cookie': self.cookie}
        if method == 'POST':
            h['Origin'] = f'http://127.0.0.1:{self.port}'
        h |= {k.replace('_', '-'): v for k, v in headers.items()}
        c.request(method, path, urllib.parse.urlencode(form or {}), {k: v for k, v in h.items() if v is not None})
        a = c.getresponse()
        a.text = a.read().decode()
        return a

    def set_up_and_log_in(self):
        code = self.login.new_link(self.cfg).split('code=')[1]
        a = self.ask('POST', '/setup', {'code': code, 'password': demo.PASSWORD})
        self.assertEqual(a.status, 303, a.text)
        self.assertIn('HttpOnly; SameSite=Lax', a.headers['Set-Cookie'])
        self.cookie = a.headers['Set-Cookie'].split(';')[0]
        self.csrf = re.search('name="csrf" value="([^"]+)"', self.ask('GET', '/').text)[1]
        return code

    def do(self, action, **form):
        return self.ask('POST', '/do/' + action, form | {'csrf': self.csrf})


class Web(Base):
    def test_nothing_is_shown_or_done_without_logging_in(self):
        for path in ('/', '/activity', '/settings', '/app/cloud', '/back/home/x', '/upgrade/cloud/cloud'):
            a = self.ask('GET', path)
            self.assertIn('Set up Dockback', a.text)
            self.assertNotIn('Documents', a.text)
        self.assertEqual(self.ask('POST', '/do/update', {'name': 'cloud'}).status, 303)
        self.assertEqual(self.ran, [])

    def test_setup_link_works_once_and_expires(self):
        self.assertEqual(self.ask('GET', '/setup?code=wrong').status, 403)
        self.assertEqual(self.ask('GET', '/setup').status, 403)
        code = self.set_up_and_log_in()
        self.assertEqual(self.ask('POST', '/setup', {'code': code, 'password': 'another-password'}).status, 403)
        code = self.login.new_link(self.cfg).split('code=')[1]
        with self.login.store() as d:
            d['links'][0]['until'] = time.time() - 1
        self.assertEqual(self.ask('GET', f'/setup?code={code}').status, 403)

    def test_short_password_is_refused_and_a_new_one_ends_old_sessions(self):
        self.set_up_and_log_in()
        code = self.login.new_link(self.cfg).split('code=')[1]
        self.assertEqual(self.ask('POST', '/setup', {'code': code, 'password': 'short'}).status, 400)
        self.assertEqual(self.ask('POST', '/setup', {'code': code, 'password': 'long enough now'}).status, 303)
        self.assertIn('Log in', self.ask('GET', '/').text)

    def test_guessing_is_stopped(self):
        self.set_up_and_log_in()
        for _ in range(5):
            self.assertEqual(self.ask('POST', '/login', {'password': 'guess'}).status, 401)
        self.assertEqual(self.ask('POST', '/login', {'password': demo.PASSWORD}).status, 429)
        self.login.wrong.clear()
        self.assertEqual(self.ask('POST', '/login', {'password': demo.PASSWORD}).status, 303)

    def test_guesses_sent_together_are_counted_too(self):
        self.set_up_and_log_in()
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            codes = list(pool.map(lambda _: self.ask('POST', '/login', {'password': 'guess'}).status, range(20)))
        self.assertEqual((codes.count(401), codes.count(429)), (5, 15))

    def test_strangers_cannot_cancel_a_link_or_flood_discord(self):
        sent = []
        original = web.core.send
        self.addCleanup(setattr, web.core, 'send', original)
        web.core.send = lambda *_: False
        self.conf.write_text(self.conf.read_text().replace('[web]', '[notify]\nalerts_file = "/nonexistent"\n[web]'))
        for _ in range(web.MAX_LINKS + 1):
            self.assertIn('Discord not reachable', self.ask('POST', '/send-link').text)
        self.assertEqual(json.loads(self.login.file.read_text())['links'], [], 'links that never arrived do not count')
        web.core.send = lambda cfg, kind, *embeds: sent.append(embeds[0]['fields'][0]['value']) or ['Discord']
        self.assertEqual([self.ask('POST', '/send-link').status for _ in range(6)], [200] * web.MAX_LINKS + [429] * (6 - web.MAX_LINKS))
        self.assertEqual(len(sent), web.MAX_LINKS)
        self.assertEqual(self.ask('POST', '/setup', {'code': 'junk', 'password': 'long enough now'}).status, 403)
        first, last = (x.split('code=')[1] for x in (sent[0], sent[-1]))
        self.assertEqual(self.ask('POST', '/setup', {'code': first, 'password': demo.PASSWORD}).status, 303)
        self.assertEqual(self.ask('GET', f'/setup?code={last}').status, 403, 'the other links end with the first use')

    def test_apps_that_are_gone_do_not_break_the_page(self):
        self.set_up_and_log_in()
        (self.tmp / 'stacks' / 'cloud' / 'compose.yml').rename(self.tmp / 'stacks' / 'cloud' / 'old-compose.yml')
        self.cfg.record('cloud', 'updated', 'x')
        self.assertNotIn('cloud', self.cfg.names())
        for path in ('/', '/activity'):
            self.assertEqual(self.ask('GET', path).status, 200)
        self.assertEqual(self.ask('GET', '/app/cloud').status, 404)
        self.cfg.journal.write_text('{"stack": "cloud"}')
        self.assertEqual(self.ask('GET', '/').status, 200)
        web.core.newer_majors(self.cfg, [])
        self.assertEqual(json.loads(self.cfg.new_file.read_text())['majors'], {})

    def test_a_watched_app_without_a_variable_is_compared_by_the_version_of_its_image(self):
        w = {'service': 'app', 'image': 'example/app:latest'}
        image = lambda v: {'Env': [], 'Labels': {'org.opencontainers.image.version': v}}  # noqa: E731
        self.assertEqual([web.core.watched(image(v), w) for v in ('3.6.3', 'v3.10.0')], ['3.6', '3.10'])
        self.assertTrue(web.core.is_newer('3.10', '3.9'))
        self.assertFalse(web.core.is_newer('3.6', '3.6'))
        with self.assertRaises(web.core.Problem):
            web.core.watched(image('main'), w)
        text = web.about_upgrade({'have': '3.6', 'newest': '3.7', 'upgrade': False, 'note': 'Needs a newer converter.'}, '')
        self.assertEqual(text, '3.6 → 3.7\nNeeds a newer converter. Dockback does not install this.')

    def test_mistakes_in_the_settings_are_only_shown_after_logging_in(self):
        self.set_up_and_log_in()
        self.conf.write_text(self.conf.read_text() + '[stacks.secret-app]\nnonsense = 1\n')
        a = self.ask('GET', '/')
        self.assertEqual(a.status, 400)
        self.assertIn('secret-app', a.text)
        self.cookie = ''
        a = self.ask('GET', '/')
        self.assertEqual(a.status, 400)
        self.assertNotIn('secret-app', a.text)

    def test_two_clicks_at_once_start_one_job(self):
        job, started = web.Job(str(self.conf), self.cfg), []

        class Slow:
            def __init__(self, *a, **kw):
                time.sleep(0.1)
                started.append(self)

            def poll(self):
                return None

        original = web.subprocess.Popen
        self.addCleanup(setattr, web.subprocess, 'Popen', original)
        web.subprocess.Popen = Slow
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda _: job.start('look'), range(8)))
        self.assertEqual((len(started), answers.count(True)), (1, 1))

    def test_requests_from_other_sites_are_refused(self):
        self.set_up_and_log_in()
        form = {'name': 'cloud', 'csrf': self.csrf}
        for origin in ('https://evil.example.com', 'null', None):
            self.assertEqual(self.ask('POST', '/do/update', form, Origin=origin).status, 403)
        self.assertEqual(self.ask('POST', '/do/update', {'name': 'cloud', 'csrf': 'wrong'}).status, 403)
        self.assertEqual(self.ask('POST', '/do/update', {'name': 'cloud'}).status, 403)
        self.assertEqual(self.ask('GET', '/', Host='evil.example.com').status, 421)
        self.assertEqual(self.ask('GET', '/do/update?name=cloud').status, 404)
        self.assertEqual(self.ran, [])
        policy = self.ask('GET', '/').headers['Content-Security-Policy']
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn('unsafe', policy)

    def test_only_known_actions_apps_and_copies_are_accepted(self):
        self.set_up_and_log_in()

        def do(what, **form):
            return self.ask('POST', f'/do/{what}', form | {'csrf': self.csrf}).status

        self.assertEqual(do('update', name='../../etc'), 404)
        self.assertEqual(do('update', name='--config'), 404)
        self.assertEqual(do('delete', name='cloud'), 404)
        self.assertEqual(do('back', name='home', copy='../../x'), 404)
        self.assertEqual(do('upgrade', name='cloud', service='cloud-db'), 400, 'only services with "upgrade" in the settings')
        self.assertEqual(self.ran, [])
        self.assertEqual(do('update', name='home'), 303)
        self.assertEqual(do('update-all'), 303)
        self.assertEqual(do('upgrade', name='cloud', service='cloud'), 303)
        copy = self.cfg.stack('home').snapshots()[0]
        self.assertEqual(do('back', name='home', copy=copy), 303)
        self.assertEqual(self.ran, [('update', 'home'), ('update',), ('upgrade', 'cloud', 'cloud'), ('undo', 'home', copy)])

    def test_pause_and_resume(self):
        self.set_up_and_log_in()
        self.ask('POST', '/do/pause', {'name': 'notes', 'csrf': self.csrf})
        self.assertEqual(self.cfg.paused(), ['notes', 'wiki'])
        self.assertIn('Resume updates', self.ask('GET', '/app/notes').text)
        self.ask('POST', '/do/resume', {'name': 'notes', 'csrf': self.csrf})
        self.assertEqual(self.cfg.paused(), ['wiki'])

    def test_every_page_escapes_what_it_shows(self):
        self.set_up_and_log_in()
        bad = '<script>alert(1)</script>'
        self.cfg.record('home', 'error', bad)
        self.cfg.record(bad, bad, bad)
        data = json.loads((self.tmp / 'data.json').read_text())
        for i in data['images']:
            i['Config']['Labels']['org.opencontainers.image.version'] = bad
        (self.tmp / 'data.json').write_text(json.dumps(data))
        for path in ('/', '/activity', '/app/home', '/upgrade/cloud/cloud', f'/back/home/{self.cfg.stack("home").snapshots()[0]}'):
            a = self.ask('GET', path)
            self.assertEqual(a.status, 200, path)
            self.assertNotIn(bad, a.text, path)

    def test_an_app_that_could_not_be_put_back_is_shown(self):
        self.set_up_and_log_in()
        self.cfg.journal.write_text('{"stack": "photos"}')
        a = self.ask('GET', '/')
        self.assertIn('Needs attention: Photos', a.text)
        self.assertIn('/do/recover', a.text)

    def test_busy(self):
        self.set_up_and_log_in()
        with web.core.lock(self.cfg, 'update photos'):
            self.assertIn('Updating Photos', self.ask('GET', '/').text)
            self.cfg.journal.write_text('{"stack": "photos"}')
            page = self.ask('GET', '/app/photos').text
            self.assertIn('>Updating</span>', page)
            self.assertNotIn('Healthy', page, 'its containers are being replaced')
            self.cfg.journal.unlink()
            self.assertEqual(self.ask('POST', '/do/look', {'csrf': self.csrf}).status, 409)

    def test_the_outcome_of_an_action_is_said_plainly(self):
        self.set_up_and_log_in()
        job = web.Handler.job
        job.proc = type('Done', (), {'returncode': 0, 'poll': lambda self: self.returncode})()

        def after(code, *args, **results):
            job.proc.returncode, job.args, job.started, job.ended = code, list(args), int(time.time()), time.time()
            self.cfg.copies.joinpath('history.jsonl').write_text('')
            for name, (result, text) in results.items():
                self.cfg.record(name, result, text)
            return self.ask('GET', '/').text

        self.assertIn('Home updated', after(0, 'update', 'home', home=('updated', 'home 1 → 2')))
        text = after(1, 'update', 'home', home=('undone', 'home 1 → 2: home is unhealthy'))
        self.assertIn('<strong>Update failed: Home</strong>', text)
        self.assertIn('1 → 2. Rolled back: home is unhealthy', text)
        self.assertIn('1 updated, 1 failed', after(1, 'update', home=('updated', 'x'), music=('undone', 'x: y')))
        self.assertIn('Notes is up to date', after(0, 'look', 'notes'))
        self.assertIn('Update available: Home', after(0, 'look', 'home'))
        self.assertIn('No new updates', after(0, 'update'))
        self.assertIn('Action failed', after(1, 'update'))
        new = json.loads(self.cfg.new_file.read_text())
        self.cfg.new_file.write_text(json.dumps(new | {'unknown': ['notes', 'feeds']}))
        self.assertIn('2 apps not checked', after(0, 'update'))
        self.assertIn('Not checked: Notes', after(0, 'look', 'notes'))
        self.assertIn('>Not checked<span', self.ask('GET', '/app/notes').text)

    def test_times_in_the_log_are_the_owners(self):
        page = web.Page(self.cfg, web.Handler.job, '')
        page.zone = web.zoneinfo.ZoneInfo('Asia/Tokyo')
        noon = web.datetime.datetime.combine(web.datetime.date.today(), web.datetime.time(12)).astimezone(page.zone)
        self.assertEqual(page.local('12:00:00 home: x 12:00:00\nplain'), f'{noon:%H:%M:%S} home: x 12:00:00\nplain')

    def test_status_file_holds_counts_and_nothing_else(self):
        folder = self.tmp / 'public'
        folder.mkdir()
        self.conf.write_text(f'status_file = "{folder}/status.json"\n' + self.conf.read_text())
        cfg = web.core.Config(self.conf)

        def status():
            with web.core.lock(cfg, 'look'):
                pass
            return json.loads((folder / 'status.json').read_text())

        # home, documents and the major upgrade of cloud wait; music failed
        self.assertEqual(status(), {'waiting': 3, 'failed': 1, 'last_run': None, 'last_run_text': None})
        web.core.main(['--config', str(self.conf), 'pause', 'home'])
        web.core.write_json(cfg.state_file, {'last_run': 1893456000})
        got = status()
        self.assertEqual((got['waiting'], web.datetime.datetime.fromisoformat(got['last_run']).timestamp()), (2, 1893456000))
        self.assertRegex(got['last_run_text'], r'^(31 Dec|1 Jan)$')
        self.assertRegex(got['last_run'], r'[+-]\d\d:\d\d$')
        cfg.journal.write_text('{"stack": "photos"}')
        self.assertEqual(status()['failed'], 2)
        self.assertEqual((folder / 'status.json').stat().st_mode & 0o777, 0o644)
        self.assertEqual([p.name for p in folder.iterdir()], ['status.json'])
        (folder / 'status.json').unlink()
        folder.rmdir()
        with web.core.lock(cfg, 'look'):
            pass  # a missing folder must not stop anything

    def test_badges_say_what_waits_and_for_which_container(self):
        self.set_up_and_log_in()
        home, app = self.ask('GET', '/').text, self.ask('GET', '/app/cloud').text
        self.assertIn('>2 upgrades<span class="hide">: cloud\ncloud-db</span></a>', home)
        self.assertIn('>1 update<span class="hide">: home</span></a>', home)
        self.assertNotIn('Upgrades</h2>', home + app)
        cards = home[home.index('<ul class="apps">'):home.index('id="none"')]
        self.assertNotIn('16.4', cards, 'other services are only on the page of their app')
        self.assertIn('<strong>cloud-db</strong>', app)
        self.assertIn(': PostgreSQL 16 → 18\nNothing to do now. Version 16 gets', app)
        self.assertIn('data has to be moved by hand', app)
        self.assertIn(': 30 → 31\nInstalled when you approve it.</span>', app)
        self.assertEqual(re.findall('href="(/upgrade/[^"]+)">Review upgrade', app), ['/upgrade/cloud/cloud'])
        self.assertIn(': 2030.1.2 → 2030.1.3</span>', self.ask('GET', '/app/home').text)
        self.assertIn('failed before and was rolled back', self.ask('GET', '/app/music').text)
        self.assertIn('<strong>documents-broker</strong>', self.ask('GET', '/app/documents').text)

    def test_what_an_update_badge_says(self):
        self.assertEqual(web.about_update('1.2', '1.3', False), '1.2 → 1.3')
        self.assertEqual(web.about_update('1.2', '1.2', False), '1.2, newer build')
        self.assertEqual(web.about_update('1.2', '', False), '1.2 → newer build')

    def test_the_list_can_show_only_some_apps(self):
        self.set_up_and_log_in()

        def shown(which):
            page = self.ask('GET', '/?show=' + which).text.split('id="tray"')[0]
            return re.findall('<li data-in="[^"]*"><div.*?<strong><a href="/app/([^"]+)"', page)  # the others have "hidden"

        self.assertEqual(shown('updates'), ['documents', 'home'])
        self.assertEqual(shown('upgrades'), ['cloud'])
        self.assertEqual(shown('problems'), ['music'])
        self.assertEqual(len(shown('<nonsense>')), len(demo.APPS))
        home = self.ask('GET', '/').text
        badges = re.findall(r'data-show="([^"]+)" aria-pressed="false">(\d+) ([^<]+)</a>', home)
        self.assertEqual(badges, [('updates', '2', 'updates'), ('upgrades', '1', 'upgrade'), ('problems', '1', 'problem'),
                                  ('current', '6', 'up to date'), ('paused', '1', 'paused')])
        self.assertEqual(sum(int(n) for _, n, _ in badges), len(demo.APPS), 'every app is accounted for')
        self.assertIn('data-show="paused" aria-pressed="true">', self.ask('GET', '/?show=paused').text)
        self.assertEqual(shown('paused'), ['wiki'])
        self.cfg.new_file.write_text(json.dumps({'time': 1, 'unknown': ['feeds', 'notes']}))
        self.assertEqual(shown('not-checked'), ['feeds', 'notes'])
        self.assertIn('Retries every hour', self.ask('GET', '/').text)

    def test_containers_that_cannot_be_managed_are_listed_with_the_reason(self):
        self.set_up_and_log_in()
        page = self.ask('GET', '/settings').text
        self.assertIn('<strong>tunnel</strong><p class="small soft">Started without Compose</p>', page)
        self.assertIn('<strong>monitor</strong><p class="small soft">To manage it, add /srv to stacks_dir in the settings file.</p>', page)
        data = json.loads((self.tmp / 'data.json').read_text())
        for c in data['containers']:
            if c['Name'] == '/notes':
                c['Config']['Labels']['com.docker.compose.project'] = 'my-notes'
        (self.tmp / 'data.json').write_text(json.dumps(data))
        self.assertIn('Runs as &quot;my-notes&quot;, but its folder is &quot;notes&quot;.', self.ask('GET', '/settings').text)
        self.conf.write_text(self.conf.read_text().replace('[stacks.notes]\n', '[stacks.notes]\nproject = "my-notes"\n'))
        self.assertNotIn('my-notes', self.ask('GET', '/settings').text)
        self.assertIn('Healthy', self.ask('GET', '/app/notes').text)

    def test_apps_can_be_in_several_folders_with_any_name(self):
        self.set_up_and_log_in()
        other = self.tmp / 'more' / 'My App #1'
        other.mkdir(parents=True)
        (other / 'compose.yml').write_text('services: {}')
        self.conf.write_text(self.conf.read_text().replace(f'stacks_dir = "{self.tmp}/stacks"', f'stacks_dir = ["{self.tmp}/stacks", "{self.tmp}/more"]'))
        page = self.ask('GET', '/').text
        self.assertIn('<a href="/app/My%20App%20%231">My App #1</a>', page)
        self.assertEqual(self.ask('GET', '/app/My%20App%20%231').status, 200)
        self.assertEqual(self.save('save-app', name='My App #1', timeout='3').headers['Location'], '/app/My%20App%20%231?saved')
        st = web.core.Config(self.conf).stack('My App #1')
        self.assertEqual((st.project, st.tag('web', 'x')), ('myapp1', 'localhost/dockback/myapp1-web:x'))

    def test_every_compose_file_is_used(self):
        st = self.cfg.stack('home')
        self.assertEqual(st.compose_files(), [st.file])
        (st.dir / 'compose.override.yml').write_text('')
        self.assertEqual(st.compose_files(), [st.file, st.dir / 'compose.override.yml'])
        (st.dir / '.env').write_text('A=1\nCOMPOSE_FILE=compose.yml:extra.yml\n')
        self.assertEqual(st.compose_files(), [st.file, st.dir / 'extra.yml'])

    def test_problems_with_the_server_are_said_plainly(self):
        self.set_up_and_log_in()
        docker = self.tmp / 'bin' / 'docker'
        working = docker.read_text()
        docker.write_text('#!/bin/sh\necho "failed to connect to the docker API at unix:///var/run/docker.sock" >&2\nexit 1\n')
        a = self.ask('GET', '/')
        self.assertEqual(a.status, 503)
        self.assertIn('Docker is not reachable', a.text)
        self.assertEqual(self.ask('GET', '/settings').status, 200, 'the settings still open')
        docker.write_text(working)
        (self.tmp / 'stacks').rename(self.tmp / 'gone')
        self.assertIn('does not exist. Check stacks_dir', self.ask('GET', '/').text)
        (self.tmp / 'stacks').mkdir()
        page = self.ask('GET', '/').text
        self.assertIn('No apps found', page)
        self.assertIn(f'{self.tmp}/stacks', page)
        with self.assertRaisesRegex(web.core.Problem, 'no-such-program is not installed'):
            web.core.run('no-such-program')

    def test_what_was_typed_is_kept_when_it_cannot_be_saved(self):
        self.set_up_and_log_in()
        a = self.save('save-app', name='home', title='New name', link='nonsense', timeout='3', exclude='cache')
        self.assertEqual(a.status, 400)
        self.assertIn('Addresses must start with', a.text)
        for text in 'value="New name"', 'value="nonsense"', '>cache</textarea>':
            self.assertIn(text, a.text)

    def test_the_example_settings_work(self):
        text = (demo.ROOT / 'dockback.example.toml').read_text()
        self.conf.write_text(text.replace('/opt/stacks', f'{self.tmp}/stacks').replace('/var/lib/dockback', f'{self.tmp}/copies'))
        cfg = web.core.Config(self.conf)
        self.assertEqual((cfg.notify.get('alerts_file'), cfg.web['url']), (None, 'http://localhost:8099'))

    def test_advice_about_postgres_follows_its_support(self):
        self.assertEqual(web.advice('PostgreSQL', 60), 'Nothing to do now. Version 60 gets security fixes until November 2072.')
        self.assertIn('Upgrade soon', web.advice('PostgreSQL', 11))
        self.assertNotIn('Nothing to do', web.advice('MySQL', 8))

    def test_the_image_for_this_machine_is_read(self):
        info = {'linux/arm64/v8': {'config': 1}, 'linux/amd64': {'config': 2}, 'unknown/unknown': {}}
        original = web.core.os.uname
        self.addCleanup(setattr, web.core.os, 'uname', original)
        for machine, want in ('aarch64', 1), ('x86_64', 2), ('riscv64', 1):
            web.core.os.uname = lambda m=machine: type('U', (), {'machine': m})
            self.assertEqual(web.core.for_this_machine(info), {'config': want})

    def save(self, what, **form):
        return self.ask('POST', f'/do/{what}', form | {'csrf': self.csrf})

    def test_settings_are_kept_beside_the_file(self):
        self.set_up_and_log_in()
        calls = []
        original = web.set_schedule
        self.addCleanup(setattr, web, 'set_schedule', original)
        web.set_schedule = lambda *a: calls.append(a)
        before = self.conf.read_text()
        good = {'on': '1', 'day': 'Sun', 'time': '05:00', 'keep': '4', 'timeout': '7.5', 'free': '20', 'timezone': 'Europe/London'}
        self.assertEqual(self.save('save-updates', **good).status, 303)
        cfg = web.core.Config(self.conf)
        self.assertEqual((cfg.defaults['keep'], cfg.defaults['timeout'], cfg.min_free, cfg.web['timezone']), (4, 450, 20 * 10**9, 'Europe/London'))
        self.assertEqual(cfg.stack('home').opts['keep'], 4)
        self.assertEqual(calls, [(True, 'Sun', '05:00', 'Europe/London')])
        self.assertEqual(self.save('save-updates', **good | {'day': 'Mon'}).status, 303)
        self.assertEqual(calls[1:], [(True, 'Mon', '05:00', 'Europe/London')])
        for wrong in ({'keep': '0'}, {'keep': 'nan'}, {'timeout': 'inf'}, {'free': ''}, {'time': '5:00\nx'}, {'day': 'Sun\nOnCalendar=*'}, {'timezone': '../../etc/passwd'}):
            self.assertEqual(self.save('save-updates', **good | wrong).status, 400, wrong)
        self.assertEqual((len(calls), self.conf.read_text()), (2, before))
        self.assertEqual(self.cfg.page_file.stat().st_mode & 0o077, 0)

    def test_the_schedule_is_written_as_a_drop_in(self):
        original = web.TIMER_DIR
        self.addCleanup(setattr, web, 'TIMER_DIR', original)
        web.TIMER_DIR = self.tmp / 'timer.d'
        web.set_schedule(True, '', '04:30', 'Europe/London')
        self.assertIn('\nOnCalendar=\nOnCalendar=*-*-* 04:30:00 Europe/London\n', (web.TIMER_DIR / 'zz-page.conf').read_text())
        self.assertEqual(web.schedule(), {'on': True, 'day': 'Sun', 'time': '05:00'})

    def test_the_page_cannot_change_folders_or_commands(self):
        self.set_up_and_log_in()
        web.core.write_json(self.cfg.page_file, {'stacks_dir': '/', 'copies_dir': '/', 'status_file': '/x', 'web': {'url': 'x', 'listen': ['x']},
                                                 'defaults': {'busy': 'x'}, 'stacks': {'home': {'busy': 'x', 'data': ['/'], 'keep': 3}}})
        cfg = web.core.Config(self.conf)
        self.assertEqual((cfg.stacks_dirs, cfg.copies, cfg.web['url']), (self.cfg.stacks_dirs, self.cfg.copies, self.cfg.web['url']))
        self.assertEqual((cfg.stack('home').opts['busy'], cfg.stack('home').opts['keep']), ('', self.cfg.stack('home').opts['keep']))

    def test_webhooks_are_checked_and_never_shown(self):
        self.set_up_and_log_in()
        for wrong in ('https://evil.example.com/api/webhooks/1/x', 'http://discord.com/api/webhooks/1/x', 'https://discord.com.evil.example/api/webhooks/1/x'):
            self.assertEqual(self.save('save-notify', alerts=wrong).status, 400, wrong)
        self.assertEqual(self.save('save-notify', mention='<@everyone>').status, 400)
        self.assertEqual(self.save('save-notify', alerts='https://discord.com/api/webhooks/123/sec-ret', mention='123456789012345678').status, 303)
        file = self.cfg.copies / 'alerts-webhook'
        self.assertEqual((file.read_text().strip(), file.stat().st_mode & 0o077), ('https://discord.com/api/webhooks/123/sec-ret', 0))
        page = self.ask('GET', '/settings').text
        self.assertNotIn('sec-ret', page)
        self.assertIn('123456789012345678', page)
        self.assertEqual(self.save('save-notify').status, 303)
        self.assertEqual(web.core.Config(self.conf).notify, {'alerts_file': str(file)}, 'an empty field keeps the address')

    def test_telegram_is_set_up_on_the_page(self):
        self.set_up_and_log_in()
        token, shared = '123456789:' + 'made-up_' * 5, self.tmp / 'tokens.env'
        shared.write_text('SOME_BOT=x\n')
        self.conf.write_text(self.conf.read_text().replace('[web]', f'[notify]\ntelegram_token_file = "{shared}"\ntelegram_token_name = "SOME_BOT"\n[web]'))
        web.Handler.cfg = web.core.Config(self.conf)
        self.assertIn('Messages off', self.ask('GET', '/').text)
        for wrong in {'token': 'https://example.com/x', 'chat': '1'}, {'token': token, 'chat': '@someone'}, {'token': token}:
            self.assertEqual(self.save('save-telegram', **wrong).status, 400, wrong)
        self.assertEqual(self.save('save-telegram', token=token, chat='-100123').status, 303)
        file, cfg = self.cfg.copies / 'telegram-token', web.core.Config(self.conf)
        self.assertEqual((file.stat().st_mode & 0o077, web.core.telegram_token(cfg), shared.read_text()), (0, token, 'SOME_BOT=x\n'))
        page = self.ask('GET', '/settings').text
        self.assertIn('value="-100123"', page)
        self.assertNotIn('made-up', page)
        self.assertNotIn('Messages off', self.ask('GET', '/').text)
        sent = []
        self.addCleanup(setattr, web.core, 'post', web.core.post)
        web.core.post = lambda url, body: sent.append(body)
        self.assertEqual(self.do('test', to='Discord').status, 400)
        self.assertEqual(self.do('test', to='Telegram').status, 200)
        self.assertEqual([b['disable_notification'] for b in sent], [False, True])
        self.assertIn('Check Telegram.', self.ask('POST', '/send-link').text)
        self.assertIn('/setup?code=', sent[-1]['rich_message']['html'], 'no button for an address without https')
        self.assertEqual(self.save('save-telegram', chat='').status, 303)
        self.assertEqual(web.core.places(web.core.Config(self.conf)), [], 'no chat turns it off')
        self.assertEqual([h['text'] for h in self.cfg.history() if h['result'] == 'settings'][:2],
                         ['Telegram turned off', 'Telegram bot token replaced. Telegram chat ID changed'])
        self.assertNotIn('made-up', self.cfg.history_file.read_text())

    def test_an_app_can_be_changed_on_the_page(self):
        self.set_up_and_log_in()
        good = {'name': 'home', 'title': 'My <b>Home', 'link': 'https://h.example.com', 'icon': '', 'timeout': '3', 'exclude': 'config/cache\n\n/logs/'}
        self.assertEqual(self.save('save-app', **good).headers['Location'], '/app/home?saved')
        o = web.core.Config(self.conf).stack('home').opts
        self.assertEqual((o['title'], o['link'], o['timeout'], o['exclude']), ('My <b>Home', 'https://h.example.com', 180, ['config/cache', 'logs']))
        page = self.ask('GET', '/app/home?saved').text
        self.assertRegex(page, 'class="note toast go" data-key="saved [^"]+" role="status"><strong>Saved')
        self.assertIn('My &lt;b&gt;Home', page)
        for wrong in ({'link': 'javascript:alert(1)'}, {'icon': 'data:x'}, {'exclude': '../x'}, {'picture': 'eHg='}, {'name': 'nope'}):
            self.assertIn(self.save('save-app', **good | wrong).status, (400, 404), wrong)
        for wrong in '*', 'config/*', 'conf?g', 'c[o]nfig', '.', './config', 'config/../..':
            self.assertEqual(self.save('save-app', **good | {'exclude': wrong}).status, 400, wrong)
        self.assertEqual(web.core.Config(self.conf).stack('home').opts['exclude'], ['config/cache', 'logs'], 'nothing refused is kept')
        self.assertEqual(self.save('unmanage', name='home').status, 303)
        self.assertEqual(self.ask('GET', '/app/home').status, 404)
        self.assertIn('/do/manage', self.ask('GET', '/settings').text)
        self.assertEqual(self.save('manage', name='home').status, 303)
        self.assertEqual(self.ask('GET', '/app/home').status, 200)

    def test_patterns_cannot_empty_a_copy(self):
        for text in '[defaults]\nexclude = ["*"]\n', '[stacks.x]\nexclude = ["config/*"]\n':
            other = self.tmp / 'other.toml'
            other.write_text(f'stacks_dir = "{self.tmp}/stacks"\ncopies_dir = "{self.tmp}/copies"\n{text}')
            with self.assertRaises(web.core.Problem):
                web.core.Config(other)
        st = self.cfg.stack('home')
        source, target = self.tmp / 'source', self.tmp / 'target'
        for folder in source, target:
            (folder / 'cache').mkdir(parents=True)
            (folder / 'data').write_text(folder.name)
        st.opts['exclude'] = ['*']  # as an old copy could say
        with self.assertRaises(web.core.Problem):
            st.sync(source, target)
        self.assertEqual((target / 'data').read_text(), 'target', 'refused before anything is written')
        st.opts['exclude'] = ['cache']
        (source / 'cache' / 'x').touch()
        if web.core.shutil.which('rsync'):  # not needed for the other tests
            st.sync(source, target)
            self.assertEqual(((target / 'data').read_text(), (target / 'cache' / 'x').exists()), ('source', False))

    def test_the_color_of_a_letter_stays_when_an_app_is_renamed(self):
        colors = {re.search('class="([^"]+)"', web.Page.picture({'name': 'home', 'title': t, 'icon': ''}))[1] for t in ('Home', 'home', 'Other')}
        self.assertEqual(len(colors), 1)

    def test_custom_icons(self):
        self.set_up_and_log_in()
        png = b'\x89PNG\r\n\x1a\n\0\0\0\rIHDR' + bytes([0, 0, 0, 128] * 2) + b'rest' * 5000
        form = {'name': 'home', 'timeout': '3', 'picture': 'data:image/png;base64,' + web.base64.b64encode(png).decode()}
        self.assertEqual(self.save('save-app', **form).status, 303)
        icon = web.core.Config(self.conf).stack('home').opts['icon']
        self.assertIn(icon, self.ask('GET', '/').text)
        self.assertEqual(self.save('save-app', name='home', timeout='3').status, 303)
        self.assertEqual(web.core.Config(self.conf).stack('home').opts['icon'], icon, 'saving something else keeps it')
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        self.addCleanup(c.close)
        c.request('GET', icon, headers={'Cookie': self.cookie})
        a = c.getresponse()
        self.assertEqual((a.headers['Content-Type'], a.read()), ('image/png', png))
        self.assertEqual(self.ask('GET', '/icon/cloud').status, 404)
        self.save('save-app', name='home', timeout='3', **{'no-icon': '1'})
        self.assertEqual(web.core.Config(self.conf).stack('home').opts['icon'], '')
        self.cookie = ''
        self.assertIn('Log in', self.ask('GET', icon).text)

    def test_activity_links_to_apps_and_can_show_problems_only(self):
        self.set_up_and_log_in()
        page = self.ask('GET', '/activity').text
        self.assertIn('<a href="/app/photos">Photos</a>', page)
        page = self.ask('GET', '/activity?show=problems').text
        page = page[page.index('<main'):page.index('</main>')]
        self.assertIn('/app/music', page)
        self.assertNotIn('/app/photos', page)

    def test_a_finished_update_does_not_stay_on_the_page(self):
        self.set_up_and_log_in()
        job = web.Handler.job
        job.proc = type('Done', (), {'returncode': 0, 'poll': lambda self: 0})()
        job.args, job.started, job.ended = ['update', 'home'], int(time.time()), time.time()
        self.cfg.record('home', 'updated', 'home 1 → 2')
        self.assertRegex(self.ask('GET', '/').text, 'class="note toast go" data-key="done [0-9]+" role="status"><strong>Home updated')
        job.ended = time.time() - 31
        self.assertNotIn('Home updated', self.ask('GET', '/').text)

    def test_the_bell_counts_until_things_are_marked_as_read(self):
        self.set_up_and_log_in()  # which is in the log too
        self.assertIn('aria-label="Notifications, 4 unread"', self.ask('GET', '/').text)
        self.assertIn('data-new="3"', self.ask('GET', '/activity').text, 'looking does not mark anything')
        self.assertEqual(self.ask('POST', '/do/read', {'n': 3, 'csrf': self.csrf}, Accept='text/plain').text, '3')
        page = self.ask('GET', '/activity').text
        self.assertNotIn('data-new="3"', page)
        upto = re.search('name="upto" value="([0-9]+)"', page)[1]
        self.cfg.record('home', 'updated', '1 → 2')
        self.cfg.record('', 'checked', 'nothing', quiet=True)
        self.assertEqual(self.do('read', upto=upto).status, 303)
        self.assertEqual(len(self.cfg.unread()), 1, 'what came in after the page was loaded stays unread')
        self.do('read', n='junk')
        self.assertEqual(self.ask('POST', '/do/read', {'upto': 99}).status, 403, 'needs the token of the form')
        self.assertEqual(len(self.cfg.unread()), 1)
        self.assertEqual(self.ask('GET', '/activity?show=checks&before=x').status, 200)

    def test_changes_of_settings_are_logged_without_secrets(self):
        self.set_up_and_log_in()
        hook = 'https://discord.com/api/webhooks/123456/very-secret'
        self.save('save-notify', alerts=hook, mention='123456789012345678')
        self.save('save-app', name='home', title='House', link='', icon='', timeout='5', exclude='')
        self.save('save-password', now=demo.PASSWORD, new='long enough now')
        found = [(h['stack'], h['result'], h['text']) for h in self.cfg.history(limit=3)]
        self.assertEqual(found, [('', 'password', 'Changed on the page. Other devices were logged out.'),
                                 ('home', 'settings', 'Name: Home → House. Address: https://home.example.com → none'),
                                 ('', 'settings', 'Webhook for problems replaced. Discord user ID changed')])
        self.save('save-app', name='home', title='House', link='', icon='', timeout='5', exclude='')
        self.assertEqual(self.cfg.history(limit=1)[0]['result'], 'password', 'saving without a change is no news')
        for secret in 'very-secret', '123456789012345678', demo.PASSWORD:
            self.assertNotIn(secret, self.cfg.history_file.read_text())

    def test_the_export_holds_everything_and_no_secrets(self):
        self.set_up_and_log_in()
        with open(self.cfg.history_file, 'a') as f:  # as an older version would have saved it
            f.write(json.dumps({'time': 1, 'stack': 'home', 'result': 'error', 'text': 'DB_PASSWORD=hunter2 failed'}) + '\n')
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        self.addCleanup(c.close)
        c.request('GET', '/export', headers={'Cookie': self.cookie})
        a = c.getresponse()
        self.assertRegex(a.headers['Content-Disposition'], r'^attachment; filename="dockback-log-[0-9-]+\.zip"$')
        with web.zipfile.ZipFile(web.io.BytesIO(a.read())) as z:
            files = {n: z.read(n).decode() for n in z.namelist()}
        self.assertEqual(sorted(files), ['README.txt', 'activity.jsonl', 'activity.txt', 'service.txt'])
        self.assertEqual(len(files['activity.jsonl'].splitlines()), len(self.cfg.history(limit=None)))
        self.assertIn('Automatic check. 3 updates, 2 upgrades\n    Checked 11 apps', files['activity.txt'])
        self.assertIn('DB_PASSWORD=*** failed', files['activity.txt'])
        self.assertNotIn('hunter2', ''.join(files.values()))
        self.cookie = ''
        self.assertIn('Log in', self.ask('GET', '/export').text)

    def test_guessing_is_logged_but_does_not_fill_the_bell(self):
        self.set_up_and_log_in()
        before = len(self.cfg.unread())
        for _ in range(2):
            for _ in range(6):
                self.ask('POST', '/login', {'password': 'guess'})
            self.login.wrong.clear()
        self.assertEqual(sum(h['result'] == 'blocked' for h in self.cfg.history()), 2)
        self.assertEqual(len(self.cfg.unread()), before + 1)

    def test_an_app_that_could_not_be_rolled_back_stays_on_the_page(self):
        self.set_up_and_log_in()
        self.cfg.journal.write_text('{"stack": "photos"}')
        home, app = self.ask('GET', '/').text, self.ask('GET', '/app/photos').text
        self.assertIn('>Needs attention<span', home[:home.index('id="tray"')])
        self.assertIn('/do/recover', app[:app.index('id="tray"')])
        self.assertIn('/do/recover', home[home.index('id="tray"'):])

    def test_changing_the_password_ends_other_sessions(self):
        self.set_up_and_log_in()
        old = self.cookie
        self.assertEqual(self.save('save-password', now='wrong', new='long enough now').status, 400)
        a = self.save('save-password', now=demo.PASSWORD, new='long enough now')
        self.assertEqual(a.status, 303)
        self.assertIn('Log in', self.ask('GET', '/').text)
        self.cookie = a.headers['Set-Cookie'].split(';')[0]
        self.assertNotEqual(self.cookie, old)
        self.assertIn('Settings</h1>', self.ask('GET', '/settings').text)

    def test_the_main_button_fits_the_app(self):
        self.set_up_and_log_in()
        for name, text, action in (('home', 'Update', 'update'), ('music', 'Retry update', 'again'), ('notes', 'Check for updates', 'look')):
            page = self.ask('GET', f'/app/{name}').text
            self.assertRegex(page, f'/do/{action}"[^§]*?class="main" >{text}</button>')
        self.cfg.record('home', 'went back', 'to the copy 2030-01-01_000000')
        self.assertRegex(self.ask('GET', '/app/home').text, '/do/again"[^§]*?class="main" >Update</button>')
        self.assertEqual(self.ask('POST', '/do/look', {'name': 'notes', 'csrf': self.csrf}).status, 303)
        self.assertEqual(self.ran, [('look', 'notes')])

    def test_the_main_page_is_called_dockback(self):
        self.assertIn('<title>Set up Dockback</title>', self.ask('GET', '/').text)
        self.set_up_and_log_in()
        self.assertIn('<title>Dockback</title>', self.ask('GET', '/').text)
        self.assertIn('<title>Home · Dockback</title>', self.ask('GET', '/app/home').text)

    def test_logging_out(self):
        self.set_up_and_log_in()
        self.ask('POST', '/logout', {'csrf': self.csrf})
        self.assertIn('Forgot password', self.ask('GET', '/').text)

    def test_secrets_are_stored_as_hashes_only_root_can_read(self):
        self.set_up_and_log_in()
        text = self.login.file.read_text()
        self.assertNotIn(demo.PASSWORD, text)
        self.assertNotIn(self.cookie.split('=')[1], text)
        self.assertEqual(self.login.file.stat().st_mode & 0o077, 0)


class BackupTime(Base):
    """No updates start while backups run, and everything else goes on."""
    def set_up(self, start, end, zone='UTC'):
        self.set_up_and_log_in()
        web.core.write_json(self.cfg.page_file, {'backup_time': f'{start}-{end}', 'web': {'timezone': zone}})

    def around_now(self):
        now = time.time()
        clock = [time.strftime('%H:%M', time.gmtime(now + s)) for s in (-3600, 3600)]
        self.set_up(*clock)
        return clock[1]

    def test_update_buttons_are_off_and_say_why(self):
        end = self.around_now()
        for path in '/', '/app/home', '/app/music', '/upgrade/cloud/cloud':
            page = self.ask('GET', path).text
            self.assertRegex(page, f'<button type="button" class="main tip" aria-disabled="true">(Update|Retry|Upgrade)[^<]*'
                                   f'<span class="hide">: Backup time. Updates can start at {end}.</span>', path)
            for action in web.STARTS_UPDATE:
                self.assertNotIn(f'action="/do/{action}"', page, path)
        self.assertIn(f'Backup time until {end}', self.ask('GET', '/').text)

    def test_the_server_refuses_updates_too(self):
        self.around_now()
        for action, form in (('update-all', {}), ('update', {'name': 'home'}), ('again', {'name': 'music'}), ('upgrade', {'name': 'cloud', 'service': 'cloud'})):
            self.assertEqual(self.do(action, **form).status, 409, action)
        self.assertEqual(self.ran, [])

    def test_rolling_back_and_checking_stay_possible(self):
        end = self.around_now()
        stamp = self.cfg.stack('home').snapshots()[-1]
        self.assertIn(f'It is backup time until {end}', self.ask('GET', f'/back/home/{stamp}').text)
        self.assertEqual(self.do('back', name='home', copy=stamp).status, 303)
        self.assertEqual(self.do('look').status, 303)
        self.assertEqual([r[0] for r in self.ran], ['undo', 'look'])

    def test_updates_that_wait_are_shown_and_do_not_block_a_rollback(self):
        end = self.around_now()
        job = web.Job(str(self.conf), self.cfg)
        job.proc = type('Waiting', (), {'poll': lambda s: None, 'pid': 7})()
        self.assertTrue(job.running())
        with open(self.cfg.copies / '.waiting', 'w') as f:
            web.core.fcntl.flock(f, web.core.fcntl.LOCK_EX)
            f.write(json.dumps({'apps': ['home', 'media'], 'pid': 7}))
            f.flush()
            self.assertFalse(job.running())
            page = self.ask('GET', '/').text
            self.assertIn(f'<strong>2 updates waiting</strong><p class="small">Home, Media Server. Continues at {end}, after backup time.', page)
            self.assertNotIn('data-busy', page)
        self.assertNotIn('waiting</strong>', self.ask('GET', '/').text)

    def test_it_is_set_on_the_page(self):
        self.set_up_and_log_in()
        form = {'keep': 3, 'timeout': 5, 'free': 10, 'timezone': '', 'on': 1, 'day': 'Sun', 'time': '05:00'}
        for start, end, code in ('02:00', '', 400), ('02:00', '02:00', 400), ('2', '3', 400), ('23:30', '04:30', 303):
            self.assertEqual(self.do('save-updates', **form, **{'backup-from': start, 'backup-to': end}).status, code, (start, end))
        self.assertEqual(web.core.read_json(self.cfg.page_file, {})['backup_time'], '23:30-04:30')
        self.assertIn('id="backup-to" name="backup-to" type="time" value="04:30"', self.ask('GET', '/settings').text)
        self.assertEqual(self.do('save-updates', **form).status, 303)
        self.assertNotIn('backup_time', web.core.read_json(self.cfg.page_file, {}))

    def test_it_can_pass_midnight_and_follows_the_time_zone(self):
        cfg = self.cfg
        cfg.backup, cfg.web = web.core.time_span('23:00-04:30'), {'timezone': 'Asia/Tokyo'}
        at = lambda text: web.core.datetime.datetime.fromisoformat(text + '+09:00').timestamp()  # noqa: E731
        for now, end in (('2030-01-01T22:59', None), ('2030-01-01T23:00', '2030-01-02T04:30'), ('2030-01-02T04:29', '2030-01-02T04:30'), ('2030-01-02T04:30', None)):
            self.assertEqual(cfg.backup_until(at(now)), end and at(end), now)


class SeveralFolders(Base):
    def test_an_app_that_is_in_two_folders_is_left_alone(self):
        self.set_up_and_log_in()
        (self.tmp / 'more' / 'home').mkdir(parents=True)
        (self.tmp / 'more' / 'home' / 'compose.yml').write_text('services: {}')
        self.conf.write_text(self.conf.read_text().replace(f'stacks_dir = "{self.tmp}/stacks"', f'stacks_dir = ["{self.tmp}/stacks", "{self.tmp}/more"]'))
        self.assertNotIn('/app/home"', self.ask('GET', '/').text.split('id="tray"')[0])
        self.assertIn(f'<strong>home</strong><p class="small soft">It is in several folders: {self.tmp}/stacks/home, {self.tmp}/more/home.', self.ask('GET', '/settings').text)
        with self.assertRaisesRegex(web.core.Problem, 'several folders'):
            web.core.Config(self.conf).stack('home')


class Versions(unittest.TestCase):
    def test_an_image_without_a_version_is_not_asked_about_every_day(self):
        asked, core = [], web.core
        cfg = type('Cfg', (), {'copies': pathlib.Path(tempfile.mkdtemp(prefix='cu-test-'))})
        self.addCleanup(shutil.rmtree, cfg.copies)
        for name, new in ('FOUND', {}), ('published_version', lambda *a: asked.append(1) or ''):
            self.addCleanup(setattr, core, name, getattr(core, name))
            setattr(core, name, new)
        image = {'Config': {}, 'Created': '2030-01-02T00', 'RepoTags': ['x:latest'], 'RepoDigests': ['x@sha256:1']}
        core.learn(cfg, 'x', image)
        core.learn(cfg, 'x', image)
        self.assertEqual((len(asked), core.version_of(image)), (1, 'latest (2030-01-02)'))
        core.FOUND['sha256:1'] -= 8 * 86400
        core.learn(cfg, 'x', image)
        self.assertEqual(len(asked), 2, 'its version tag can come out later')


if __name__ == '__main__':
    unittest.main()
