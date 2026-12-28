"""The web page: who gets in, and what a request may do. No Docker needed: python3 -m unittest tests.test_web"""
import concurrent.futures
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
        self.server = web.http.server.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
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
        for path in ('/', '/activity', '/app/cloud', '/back/home/x', '/upgrade/cloud/cloud'):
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
        self.assertEqual(do('upgrade', name='cloud', service='db'), 400, 'only services with "upgrade" in the settings')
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
        self.assertIn('<a href="/upgrade/cloud/cloud">Review Cloud 31</a>', home)
        self.assertNotIn('Version 17', home, 'one that is done by hand is only on the page of its app')
        self.assertIn('Needs your approval', app)
        self.assertIn('16.4 · Version 17 is a manual upgrade', app)
        self.assertNotIn('Major upgrade<', self.ask('GET', '/app/home').text)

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
