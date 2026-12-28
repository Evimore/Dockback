"""The web page: who gets in, and what a request may do. No Docker needed: python3 -m unittest tests.test_web"""
import concurrent.futures
import contextlib
import http.client
import json
import os
import pathlib
import re
import tempfile
import threading
import time
import unittest
import urllib.parse

from tests import demo

web = demo.load('dockback-web')


class Web(unittest.TestCase):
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
        web.core.send = lambda cfg, kind, *embeds: sent.append(embeds[0]['fields'][0]['value']) or True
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
        self.assertIn('Update failed: Home. Rolled back and running.', text)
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
        self.assertIn('>Not checked</span>', self.ask('GET', '/app/notes').text)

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

    def test_major_upgrades_are_shown_with_their_app(self):
        self.set_up_and_log_in()
        home, app = self.ask('GET', '/').text, self.ask('GET', '/app/cloud').text
        self.assertIn('>Upgrade pending</span>', home)
        for page in home, app:
            self.assertIn('href="/upgrade/cloud/cloud">Review upgrade</a>', page)
            self.assertIn("<strong>Cloud&#x27;s database</strong>", page)
            self.assertIn('PostgreSQL 16 → 17', page)
        self.assertIn('Version 17 available', home, 'also on the card of its app')
        self.assertIn('2 upgrades</a>', home)
        self.assertNotIn('Upgrades</h2>', self.ask('GET', '/app/home').text)

    def test_advice_about_postgres_follows_its_support(self):
        self.assertEqual(web.advice('PostgreSQL', 60), ('Nothing to do now. Version 60 gets security fixes until November 2072.', False))
        self.assertTrue(web.advice('PostgreSQL', 11)[1])
        self.assertNotIn('Nothing to do', web.advice('MySQL', 8)[0])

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
        self.assertEqual((cfg.stacks_dir, cfg.copies, cfg.web['url']), (self.cfg.stacks_dir, self.cfg.copies, self.cfg.web['url']))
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

    def test_an_app_can_be_changed_on_the_page(self):
        self.set_up_and_log_in()
        good = {'name': 'home', 'title': 'My <b>Home', 'link': 'https://h.example.com', 'icon': '', 'timeout': '3', 'exclude': 'config/cache\n\n/logs/'}
        self.assertEqual(self.save('save-app', **good).headers['Location'], '/app/home?saved')
        o = web.core.Config(self.conf).stack('home').opts
        self.assertEqual((o['title'], o['link'], o['timeout'], o['exclude']), ('My <b>Home', 'https://h.example.com', 180, ['config/cache', 'logs']))
        page = self.ask('GET', '/app/home?saved').text
        self.assertIn('data-fade><strong>Saved', page)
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
        with contextlib.suppress(FileNotFoundError):  # rsync is not needed for the other tests
            st.sync(source, target)
            self.assertEqual(((target / 'data').read_text(), (target / 'cache' / 'x').exists()), ('source', False))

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
        self.assertIn('aria-current="page">Activity', page)
        page = self.ask('GET', '/activity?show=problems').text
        self.assertIn('/app/music', page)
        self.assertNotIn('/app/photos', page)

    def test_a_finished_update_does_not_stay_on_the_page(self):
        self.set_up_and_log_in()
        job = web.Handler.job
        job.proc = type('Done', (), {'returncode': 0, 'poll': lambda self: 0})()
        job.args, job.started, job.ended = ['update', 'home'], int(time.time()), time.time()
        self.cfg.record('home', 'updated', 'home 1 → 2')
        self.assertIn('data-fade><strong>Home updated', self.ask('GET', '/').text)
        self.assertEqual(self.save('dismiss').status, 303)
        self.assertNotIn('Home updated', self.ask('GET', '/').text)
        job.proc = type('Done', (), {'returncode': 0, 'poll': lambda self: 0})()
        job.ended = time.time() - 31
        self.assertNotIn('Home updated', self.ask('GET', '/').text)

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


if __name__ == '__main__':
    unittest.main()
