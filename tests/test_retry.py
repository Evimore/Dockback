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
                                 (dockback, 'send', lambda cfg, kind, *e, mention=False: self.sent.extend('@' * mention + (x['say'] or x['title']) for x in e))):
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
        self.assertEqual(self.sent, ['✅ All apps up to date ✅'], 'said once, when it is true')

    def test_an_app_that_never_answers_is_not_called_up_to_date(self):
        self.refusals = {'two': 99}
        self.assertEqual(self.run_it('--retry', 'update'), 0)
        self.assertEqual(len(self.waits), len(dockback.RETRY_MINUTES))
        self.assertGreaterEqual(sum(self.waits), 6 * 3600, 'longer than the six hours over which requests are counted')
        self.assertEqual(self.unknown(), ['two'])
        self.assertEqual(self.sent, ['⚠️ Apps not checked ⚠️'])

    def test_without_retry_it_says_so_at_once(self):
        self.refusals = {'two': 1}
        self.assertEqual(self.run_it('update'), 0)
        self.assertEqual((self.waits, self.unknown(), self.sent), ([], ['two'], ['⚠️ Apps not checked ⚠️']))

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
        quiet, ping = ['⚠️ Apps not checked ⚠️'], ['@⚠️ Not checked for a week: two.']
        self.assertEqual(said, [quiet, quiet, ping, [], ping])
        self.refusals = {}
        clock[0] += 60
        self.run_it('update')
        self.refusals, self.sent[:] = {'two': 99}, []
        self.run_it('update')
        self.assertEqual(self.sent, quiet, 'an answer starts the week again')

    def test_no_answer_is_told_apart_from_other_failures(self):
        for text, kind in (('toomanyrequests: You have reached your unauthenticated pull rate limit', dockback.Unreachable),
                           ('dial tcp: lookup example.com: no such host', dockback.Unreachable),
                           ('manifest unknown', dockback.Problem)):
            with self.assertRaises(dockback.Problem) as got, dockback.asking_a_registry():
                raise dockback.Problem(text)
            self.assertIs(type(got.exception), kind, text)


if __name__ == '__main__':
    unittest.main()
