"""What the page does without reloading, in a real browser. Needs Playwright, no Docker: python3 -m unittest tests.test_browser"""
import json
import time
import unittest

from tests import demo
from tests.test_web import Base, web

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, 'Playwright is not installed')
class Browser(Base):
    @classmethod
    def setUpClass(cls):
        cls.play = sync_playwright().start()
        cls.browser = cls.play.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.play.stop()

    def setUp(self):
        super().setUp()
        self.set_up_and_log_in()
        self.url = f'http://127.0.0.1:{self.port}'
        self.page = self.browser.new_context(viewport={'width': 900, 'height': 500}).new_page()
        self.addCleanup(self.page.context.close)
        self.problems = []
        self.page.on('pageerror', lambda x: self.problems.append(str(x)))
        self.page.goto(self.url)
        self.page.fill('#p', demo.PASSWORD)
        self.page.click('button.main')
        self.page.wait_for_selector('.apps')
        self.page.evaluate('window.same = true')  # gone after a reload

    def tearDown(self):
        self.assertEqual(self.problems, [])
        self.assertTrue(self.page.evaluate('window.same === true'), 'the page was reloaded')

    def shown(self):
        return self.page.locator('.apps li:visible strong').all_inner_texts()

    def test_a_badge_filters_and_a_second_click_shows_everything(self):
        p, everything = self.page, self.shown()
        asked = []
        p.on('request', lambda r: asked.append(r.url) if not r.url.endswith('/icon.svg') else None)  # Chromium asks for it again when the address changes
        badge = p.locator('[data-show=updates]')
        badge.click()
        self.assertEqual((self.shown(), p.url), (['Documents', 'Home'], self.url + '/?show=updates'))
        self.assertEqual(badge.get_attribute('aria-pressed'), 'true')
        p.locator('[data-show=paused]').click()
        self.assertEqual((self.shown(), badge.get_attribute('aria-pressed')), (['Wiki'], 'false'))
        p.locator('[data-show=paused]').click()
        self.assertEqual((self.shown(), p.url), (everything, self.url + '/'))
        badge.focus()
        p.keyboard.press('Space')
        self.assertEqual(self.shown(), ['Documents', 'Home'])
        p.fill('#find', 'hom')
        self.assertEqual(self.shown(), ['Home'])
        p.keyboard.press('ControlOrMeta+a')
        p.keyboard.type('x')
        self.assertTrue(p.locator('#none').is_visible())
        self.assertEqual(asked, [], 'nothing is asked from the server')

    def test_the_filter_and_the_place_are_kept_when_coming_back(self):
        p = self.page
        p.click('[data-show=current]')
        p.evaluate('scrollTo(0, 150)')
        p.click('text=Recipes')
        p.wait_for_selector('h1:has-text("Recipes")')
        self.assertEqual((p.title(), p.evaluate('scrollY')), ('Recipes · Dockback', 0))
        p.go_back()
        p.wait_for_selector('.apps')
        self.assertEqual((len(self.shown()), p.evaluate('scrollY'), p.title()), (6, 150, 'Dockback'))

    def test_a_card_opens_its_app_wherever_it_is_clicked(self):
        p = self.page
        narrow = "document.querySelectorAll('.version').forEach(v => { v.style.maxWidth = '1.5rem'; }); dispatchEvent(new Event('resize'))"
        p.evaluate(narrow)
        card = p.locator('.card.app', has_text='Documents')
        self.assertGreater(card.locator('.tip').count(), 1)
        spots = [card.locator('.tip').nth(i) for i in range(card.locator('.tip').count())] + [card.locator('.pic')]
        for spot in spots:
            box = spot.bounding_box()
            if 'tip' in (spot.get_attribute('class') or ''):
                spot.hover()
                self.assertTrue(p.locator('#tip').is_visible())
            p.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
            p.wait_for_selector('h1:has-text("Documents")')
            self.assertFalse(p.locator('#tip').is_visible())
            p.go_back()
            p.wait_for_selector('.apps')
            p.wait_for_selector('html:not(.loading)', state='attached')
            p.evaluate(narrow)
        p.goto(self.url + '/app/documents')
        p.evaluate('window.same = true')
        p.locator('.head .tip').first.click()  # no hover on a phone: a tap shows what the badge says
        self.assertEqual(p.locator('#tip').inner_text(), 'documents')

    def test_an_update_is_followed_and_the_rest_stays(self):
        p, asked = self.page, []

        class Going:
            returncode, pid = 0, 1
            code = None

            def poll(self):
                return self.code

        def start(*args):
            asked.append(args)
            web.Handler.job.proc, web.Handler.job.args, web.Handler.job.started = Going(), list(args), int(time.time())
            web.Handler.job.log.write_text('23:01:02 home: saving data\n')
            self.cfg.journal.write_text('{"stack": "home"}')
            return True
        web.Handler.job.start = start
        p.click('[data-show=current]')
        p.click('text=Update all')
        p.wait_for_selector('text=Updating apps…')
        p.wait_for_selector('text=Home: saving data')
        self.assertEqual((asked, p.url), ([('update',)], self.url + '/?show=current'))
        self.assertNotIn('Documents', self.shown())
        p.fill('#find', 'wik')
        web.Handler.job.log.write_text('23:01:02 home: starting new version\n')
        p.wait_for_selector('text=Home: starting new version')
        self.assertEqual(p.input_value('#find'), 'wik')
        self.assertEqual(p.evaluate('document.activeElement.id'), 'find')
        with open(self.cfg.history_file, 'a') as f:
            f.write(json.dumps({'time': int(time.time()) + 1, 'stack': 'home', 'result': 'updated', 'text': '1 → 2'}) + '\n')
        self.cfg.journal.unlink()
        web.Handler.job.proc.code = 0
        p.wait_for_selector('text=1 updated')
        p.click('[aria-label=Dismiss]')
        self.assertEqual(p.locator('.note').count(), 0)

    def test_saving_stays_in_place_and_a_mistake_keeps_what_was_typed(self):
        p = self.page
        p.click('text=Settings')
        p.fill('#backup-from', '02:00')
        p.fill('#keep', '4')
        p.locator('form[action="/do/save-updates"] .save').click()
        p.wait_for_selector('.toast.bad >> text=Backup time needs a start')
        self.assertEqual(p.input_value('#keep'), '4')
        p.fill('#backup-to', '04:30')
        place = p.evaluate('scrollY')
        p.locator('form[action="/do/save-updates"] .save').click()
        p.wait_for_selector('.toast.go >> text=Saved')
        self.assertEqual((p.input_value('#backup-to'), p.evaluate('scrollY'), p.url), ('04:30', place, self.url + '/settings'))

    def test_a_refused_action_says_so_and_can_be_tried_again(self):
        p = self.page
        web.Handler.job.start = lambda *args: False
        p.click('text=Check for updates')
        p.wait_for_selector('.toast.bad >> text=Dockback is busy')
        self.assertTrue(p.locator('text=Check for updates').is_enabled())
        self.assertEqual(len(self.shown()), len(demo.APPS))


del Base  # its own tests run in test_web

if __name__ == '__main__':
    unittest.main()
