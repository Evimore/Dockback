"""Registries that refuse. No Docker needed: python3 -m unittest tests.test_retry"""
import contextlib
import io
import json
import pathlib
import tempfile
import unittest

from tests import demo

dockback = demo.load('dockback')


class Retry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='cu-test-')
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        for name in 'one', 'two':
            (self.tmp / 'stacks' / name).mkdir(parents=True)
            (self.tmp / 'stacks' / name / 'compose.yml').write_text('services: {}')
        (self.tmp / 'settings.toml').write_text(f'stacks_dir = "{self.tmp}/stacks"\ncopies_dir = "{self.tmp}/copies"\n')
        self.waits, self.sent, self.asked = [], [], []
        self.refusals = {}
        test = self

        def update(self, again=False, upgrade=None):
            test.asked.append(self.name)
            if test.refusals.get(self.name, 0) > 0:
                test.refusals[self.name] -= 1
                raise dockback.Unreachable('docker.io allows no more requests for now')
            return 'same', ''

        for where, what, new in ((dockback.Stack, 'update', update), (dockback.time, 'sleep', self.waits.append),
                                 (dockback, 'send', lambda cfg, kind, *e, mention=False: self.sent.extend('@' * mention + x['say'] for x in e))):
            self.addCleanup(setattr, where, what, getattr(where, what))
            setattr(where, what, new)

    def run_it(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return dockback.main(['--config', str(self.tmp / 'settings.toml'), *args])

    def unknown(self):
        return json.loads((self.tmp / 'copies' / 'new.json').read_text())['unknown']

    def test_only_the_refused_app_is_tried_again_until_it_answers(self):
        self.refusals = {'two': 2}
        self.assertEqual(self.run_it('--retry', 'update'), 0)
        self.assertEqual(self.asked, ['one', 'two', 'two', 'two'])
        self.assertEqual(self.waits, [15 * 60, 60 * 60])
        self.assertEqual(self.unknown(), [])
        self.assertEqual(self.sent, ['✅ No new updates'], 'said once, when it is true')

    def test_an_app_that_never_answers_is_not_called_up_to_date(self):
        self.refusals = {'two': 99}
        self.assertEqual(self.run_it('--retry', 'update'), 0)
        self.assertEqual(len(self.waits), len(dockback.RETRY_MINUTES))
        self.assertGreaterEqual(sum(self.waits), 6 * 3600, 'longer than the six hours over which requests are counted')
        self.assertEqual(self.unknown(), ['two'])
        self.assertEqual(self.sent, ['⚠️ Not checked: two'])

    def test_without_retry_it_says_so_at_once(self):
        self.refusals = {'two': 1}
        self.assertEqual(self.run_it('update'), 0)
        self.assertEqual((self.waits, self.unknown(), self.sent), ([], ['two'], ['⚠️ Not checked: two']))

    def test_after_a_week_without_an_answer_the_owner_is_pinged_once_a_week(self):
        self.refusals = {'two': 99}
        now = dockback.time.time()
        clock = [now]
        self.addCleanup(setattr, dockback.time, 'time', dockback.time.time)
        dockback.time.time = lambda: clock[0]
        said = []
        for day in 0, 6, 8, 9, 16:
            clock[0], self.sent[:] = now + day * 86400, []
            self.run_it('update')
            said.append(list(self.sent))
        quiet, ping = ['⚠️ Not checked: two'], ['@⚠️ Not checked for a week: two']
        self.assertEqual(said, [quiet, quiet, ping, [], ping])
        self.refusals = {}
        clock[0] += 60
        self.run_it('update')
        self.refusals, self.sent[:] = {'two': 99}, []
        self.run_it('update')
        self.assertEqual(self.sent, quiet, 'an answer starts the week again')

    def test_a_skipped_app_is_not_followed_by_no_new_updates(self):
        real = dockback.Stack.update
        dockback.Stack.update = lambda st, *a: ('skipped', dockback.NO_SPACE) if st.name == 'one' else real(st, *a)
        self.addCleanup(setattr, dockback.Stack, 'update', real)
        self.refusals = {'two': 1}
        self.run_it('--retry', 'update')
        self.assertEqual(self.sent, ['@⚠️ Update skipped: one. Not enough disk space.'])

    def test_upgrades_are_said_once_in_the_same_message_and_mention_nobody(self):
        found = [[('Two', 'two-db', 15, 19, False), ('One', 'one', 35, 37, True)], []]
        real = dockback.newer_majors
        self.addCleanup(setattr, dockback, 'newer_majors', real)
        dockback.newer_majors = lambda cfg, stacks: found.pop(0)
        sent, dockback.send = [], lambda cfg, kind, *e, mention=False: sent.extend((kind, mention, x) for x in e)
        self.run_it('update')
        self.run_it('update')
        self.assertEqual([(k, m, x['say']) for k, m, x in sent], [('updates', False, '✅ No new updates. Upgrade available: Two, One'), ('updates', False, '✅ No new updates')])
        self.assertEqual([(f['name'], f['value']) for f in sent[0][2]['fields']],
                         [('Upgrade for Two (two-db)', '`15` → `19`'), ('Upgrade for One', '`35` → `36`')])
        self.assertEqual(sent[1][2]['fields'], [])

    def test_a_full_disk_is_mentioned_once_until_there_is_room_again(self):
        full = [True]
        real = dockback.Stack.update
        self.addCleanup(setattr, dockback.Stack, 'update', real)
        dockback.Stack.update = lambda st, *a: ('skipped', dockback.NO_SPACE) if full[0] and st.name == 'two' else ('same', '')
        said = []
        for full[0] in True, True, False, True:
            self.sent[:] = []
            self.run_it('update')
            said.append([x for x in self.sent if 'kipped' in x])
        ping = ['@⚠️ Update skipped: two. Not enough disk space.']
        self.assertEqual(said, [ping, ['⏭️ Skipped: two. Not enough disk space for a restore point'], [], ping])

    def backup(self, start, now):
        """Backup time from 02:00 to 04:30, on a clock that only moves when something sleeps."""
        (self.tmp / 'settings.toml').write_text(f'backup_time = "{start}-04:30"\n' + (self.tmp / 'settings.toml').read_text() + '[web]\ntimezone = "UTC"\n')
        self.clock = [dockback.datetime.datetime.fromisoformat(f'2030-01-06T{now}:00+00:00').timestamp()]
        for name, new in ('time', lambda: self.clock[0]), ('sleep', lambda s: self.clock.__setitem__(0, self.clock[0] + s)):
            self.addCleanup(setattr, dockback.time, name, getattr(dockback.time, name))
            setattr(dockback.time, name, new)

    def updates(self, minutes):
        """Updates that take some time. Returns when each one started."""
        started = []

        def update(st, again=False, upgrade=None):
            started.append((st.name, f'{dockback.datetime.datetime.fromtimestamp(self.clock[0], dockback.datetime.UTC):%H:%M}'))
            self.clock[0] += minutes * 60
            st.changes = [('x', '1', '2')]
            return 'updated', '1 → 2'
        dockback.Stack.update = update
        return started

    def test_a_scheduled_run_starts_after_backup_time(self):
        self.backup('02:00', '03:00')
        self.assertEqual(self.run_it('--retry', 'update'), 0)
        self.assertEqual((self.asked, self.clock[0] % 86400), (['one', 'two'], 4.5 * 3600))
        self.assertEqual(self.sent, ['✅ No new updates'])

    def test_a_running_update_finishes_and_the_next_app_waits(self):
        for args in ['update'], ['--retry', 'update'], ['update', 'one', 'two']:
            with self.subTest(args):
                self.setUp()
                self.backup('02:00', '01:55')
                started = self.updates(10)
                self.assertEqual(self.run_it(*args), 0)
                self.assertEqual(started, [('one', '01:55'), ('two', '04:30')])
                self.assertEqual(len(self.sent), 2, 'both results, and not that everything was up to date')

    def test_a_new_update_is_refused_during_backup_time(self):
        self.backup('02:00', '03:00')
        for args in ['update'], ['update', 'one'], ['upgrade', 'one', 'x']:
            with self.assertRaisesRegex(dockback.Problem, 'New updates can start at 04:30'):
                self.run_it(*args)
        self.assertEqual(self.asked, [])

    def test_a_failed_update_does_not_make_everything_up_to_date(self):
        self.backup('02:00', '01:55')

        def update(st, again=False, upgrade=None):
            self.clock[0] += 600
            st.changes = [('x', '1', '2')]
            return ('undone', '1 → 2: broken') if st.name == 'one' else ('same', '')
        dockback.Stack.update = update
        self.assertEqual(self.run_it('--retry', 'update'), 1)
        self.assertEqual(len(self.sent), 1, self.sent)

    def test_removing_backup_time_lets_updates_go_on(self):
        self.backup('02:00', '03:00')
        cfg = dockback.Config(self.tmp / 'settings.toml')
        dockback.write_json(cfg.page_file, {'backup_time': ''})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dockback.wait_for_backup(cfg, []).backup, None)
        self.assertEqual(self.clock[0] % 86400, 3 * 3600 + 60)

    def test_no_answer_is_told_apart_from_other_failures(self):
        for text, kind in (('toomanyrequests: You have reached your unauthenticated pull rate limit', dockback.Unreachable),
                           ('dial tcp: lookup example.com: no such host', dockback.Unreachable),
                           ('manifest unknown', dockback.Problem)):
            with self.assertRaises(dockback.Problem) as got, dockback.asking_a_registry():
                raise dockback.Problem(text)
            self.assertIs(type(got.exception), kind, text)


if __name__ == '__main__':
    unittest.main()
