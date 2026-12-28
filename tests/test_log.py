"""What is kept in the log. No Docker needed: python3 -m unittest tests.test_log"""
import contextlib
import io
import json
import time

from tests.test_retry import Retry, dockback


class Log(Retry):
    def setUp(self):
        super().setUp()
        self.cfg = dockback.Config(self.tmp / 'settings.toml')

    def entries(self, **like):
        return [h for h in self.cfg.history(limit=None) if all(h.get(k) == v for k, v in like.items())]

    def test_a_run_for_all_apps_is_one_quiet_entry(self):
        self.run_it('--retry', 'update')
        h, = self.entries()
        self.assertEqual((h['result'], h['text'], h['auto'], h['quiet']), ('ran', 'No new updates', True, True))
        self.assertIn('one: same', h['details'])
        self.assertEqual(self.cfg.unread(), set())

    def test_apps_that_were_missed_are_news(self):
        self.refusals = {'two': 99}
        self.run_it('--retry', 'update')
        h, = self.entries()
        self.assertEqual((h['text'], self.cfg.unread()), ('1 not checked', {1}))

    def test_a_failure_is_unread_and_has_its_output(self):
        def update(st, again=False, upgrade=None):
            dockback.log(f'{st.name}: saving data')
            raise dockback.Problem('docker compose failed: MYSQL_PASSWORD="hunter 2" and postgres://me:hunter2@db/x')
        dockback.Stack.update = update
        self.run_it('update', 'one')
        h, = self.entries()
        self.assertEqual((h['stack'], h['result'], self.cfg.unread()), ('one', 'error', {1}))
        self.assertIn('one: saving data', h['details'])
        self.assertNotIn('hunter', self.cfg.history_file.read_text())

    def test_a_check_says_what_it_found_and_is_only_news_when_something_is(self):
        found = {'updates': {'two': ['app', 'db']}, 'versions': {'two/app': ['sha', '2.0'], 'two/db': ['sha', '']}, 'majors': {'one/db': {'have': 16, 'newest': 18, 'upgrade': False}}, 'unknown': []}
        self.addCleanup(setattr, dockback, 'look', dockback.look)
        self.addCleanup(setattr, dockback.Stack, 'name_of', dockback.Stack.name_of)
        dockback.Stack.name_of = lambda st, s: s
        dockback.look = lambda cfg, names: dockback.write_json(cfg.new_file, found)
        for _ in range(2):
            self.run_it('--auto', 'look')
        again, first = self.entries()
        self.assertEqual((first['text'], first['auto']), ('1 update, 1 upgrade', True))
        self.assertEqual(first['details'], 'Checked 2 apps\n\nUpdates\n  two: app 2.0\n  two: db newer build\n\nUpgrades\n  one: db 16 → 18\n')
        self.assertEqual((first.get('quiet'), again.get('quiet'), self.cfg.unread()), (None, True, {1}))

        def broken(cfg, names):
            raise dockback.Problem('Docker is not running')
        dockback.look = broken
        with self.assertRaises(dockback.Problem), contextlib.redirect_stdout(io.StringIO()):
            self.run_it('look')
        self.assertEqual(self.entries()[0]['text'], 'Check for updates failed: Docker is not running')

    def test_half_a_line_does_not_swallow_the_next_entry(self):
        self.cfg.record('one', 'updated', 'x')
        with open(self.cfg.history_file, 'a') as f:
            f.write('{"time": 1, "st')
        self.cfg.record('one', 'undone', 'y')
        self.assertEqual([(h['n'], h['result']) for h in self.entries()], [(3, 'undone'), (1, 'updated')])

    def test_a_large_log_keeps_every_entry(self):
        self.addCleanup(setattr, dockback, 'HISTORY_BYTES', dockback.HISTORY_BYTES)
        dockback.HISTORY_BYTES = 1000
        old = {'time': int(time.time()) - 40 * 86400, 'stack': '', 'result': 'checked', 'text': 'x', 'details': 'd' * 900}
        self.cfg.history_file.write_text(json.dumps(old | {'quiet': True}) + '\n' + json.dumps(old) + '\n')
        self.cfg.record('one', 'updated', 'x')
        self.assertEqual([len(h.get('details', '')) for h in self.entries()], [0, 900, 0])

    def test_what_counts_as_a_secret(self):
        for text, want in (('token: abc', 'token: ***'), ("API_KEY='a b' x", 'API_KEY=*** x'), ('{"db_password": "x y"}', '{"db_password": ***}'),
                           ('Passwords: passwords 1.32', None), ('secret-app: check failed', None), ('home 1 → 2: home is unhealthy', None),
                           ('Bearer abcdefghijk', 'Bearer ***'), ('https://discord.com/api/webhooks/12/ab-C', 'https://discord.com/api/webhooks/***'),
                           ('https://x.example.com/setup?code=abc-1', 'https://x.example.com/setup?code=***'),
                           ('DB_PASS=hunter2 x', 'DB_PASS=*** x'), ('PAPERLESS_DBPASS=a,b', 'PAPERLESS_DBPASS=***'), ('mysql --password hunter2 -h x', 'mysql --password *** -h x'),
                           ('postgres://u:p/w@h/db', 'postgres://***@h/db'), ('postgres://u:p@w@h/db', 'postgres://***@h/db'),
                           ('https://hooks.slack.com/services/T0/B0/x', 'https://hooks.slack.com/services/***'), (r'{"password" : "a\"b c", "x": 1}', '{"password" : ***, "x": 1}'),
                           (r'{\"password\": \"abc\"}', r'{\"password\": ***}'), ('secret="never closed, a b', 'secret=***'), ('/bot123456:AA-b/send', '/bot***/send'),
                           ('Authorization: Basic YWJj', 'Authorization: Basic ***'), ('compass: 1.2 → 1.3', None), ('3 passed, 1 failed', None),
                           ('https://registry.example.com:5000/app@sha256:12', None), ('basic configuration', None)):
            self.assertEqual(dockback.mask(text), want or text)

    def test_masking_is_quick_on_any_text(self):
        for text in 'a' * 60000, 'secret' * 10000, '-' * 60000, 'pass' * 15000, 'x://' * 15000, 'x://a:' * 10000, 'secret="' * 7500, "token='\\" * 7500, '://' + 'a@' * 30000:
            began = time.monotonic()
            dockback.mask(text)
            self.assertLess(time.monotonic() - began, 1, text[:12])

    def test_undoing_and_pausing_do_not_change_how_the_last_update_went(self):
        self.cfg.record('one', 'undone', 'x')
        for result in 'checked', 'settings', 'paused':
            self.cfg.record('one', result, '')
        self.assertEqual(dockback.last_results(self.cfg)['one']['result'], 'undone')


for name in dir(Retry):  # those run in test_retry
    if name.startswith('test_'):
        setattr(Log, name, None)
del Retry
