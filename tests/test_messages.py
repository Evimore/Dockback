"""The messages on Discord and Telegram. No Docker needed: python3 -m unittest tests.test_messages"""
import html
import http.server
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import tempfile
import threading
import unittest

path = str(pathlib.Path(__file__).resolve().parent.parent / 'dockback')
loader = importlib.machinery.SourceFileLoader('dockback', path)
dockback = importlib.util.module_from_spec(importlib.util.spec_from_loader('dockback', loader))
loader.exec_module(dockback)


TOKEN = '123456789:' + 'made-up_' * 5


class Messages(unittest.TestCase):
    def receiver(self, status=204, old=False, picky=False):
        """A stand-in for Discord and Telegram: what is sent to it, and its address. An 'old' one does not know formatted messages,
        and a 'picky' one takes no boxes."""
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(404 if old and self.path.endswith('/sendRichMessage') else 400 if picky and 'embeds' in got[-1][1] else status)
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f'http://127.0.0.1:{server.server_port}'
        self.addCleanup(setattr, dockback, 'TELEGRAM', dockback.TELEGRAM)
        dockback.TELEGRAM = address
        return got, address

    def config(self, tmp, notify):
        (tmp / 'stacks' / 'some-app').mkdir(parents=True)
        (tmp / 'stacks' / 'some-app' / 'compose.yml').write_text('services: {}')
        (tmp / 'settings.toml').write_text(f'''
stacks_dir = "{tmp}/stacks"
copies_dir = "{tmp}/copies"
[notify]
{notify}
[stacks.some-app]
title = "Some App"
link = "https://some-app.example.com"
icon = "https://example.com/some-app.png"
''')
        return str(tmp / 'settings.toml')

    def test_long_messages_are_split_within_discords_limits(self):
        fields = [dockback.field(f'app {i}', 'x' * 400) for i in range(60)]
        bodies = list(dockback.discord_bodies(dockback.message('Hi', 'T' * 300, 1, fields, 'd' * 3000), 'https://dockback.example.com'))
        boxes = [b['embeds'][0] for b in bodies]
        self.assertEqual([(f['name'], f['value']) for b in boxes for f in b['fields']], [(f['name'], f['value']) for f in fields])
        for b in boxes:
            self.assertLessEqual(len(b['fields']), 25)
            self.assertLess(len(b['title'] + b.get('description', '')) + sum(len(f['name'] + f['value']) for f in b['fields']), 6000)
        self.assertEqual([b['content'] for b in bodies], ['Hi'] + [''] * (len(bodies) - 1), 'said once')
        self.assertEqual({b['url'] for b in boxes}, {'https://dockback.example.com'})

    def test_long_reasons_and_empty_values_are_accepted(self):
        self.assertEqual(len(dockback.field('Reason', 'x' * 5000)['value']), 1024)
        self.assertEqual(dockback.field('Reason', '')['value'], '-')

    def test_reasons_hold_no_secrets(self):
        st = type('App', (), {'name': 'some-app', 'title': 'Some App', 'opts': {'link': '', 'icon': ''}, 'changes': [], 'name_of': str})()
        for secret in 'postgres://app:hunter2secret@db/app', 'DB_PASSWORD=hunter2secret':
            for text in f'docker failed: {secret}', 'x' * 1010 + ' ' + secret:
                self.assertNotIn('hunter', json.dumps(dockback.undone_message(st, dockback.why_field(text))))

    def test_examples_use_titles_and_links_and_say_test(self):
        got, address = self.receiver()
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            for kind in ('updates', 'alerts'):
                (tmp / kind).write_text(f'{address}/{kind}')
            conf = self.config(tmp, f'''updates_file = "{tmp}/updates"
alerts_file = "{tmp}/alerts"
avatar = "https://example.com/icon.png"
mention = "123456789012345678"
[web]
url = "https://dockback.example.com"''')
            self.assertEqual(dockback.main(['--config', conf, 'test-message']), 0)
        self.assertEqual([p for p, _ in got], ['/updates'] * 3 + ['/alerts'])
        self.assertEqual([b['content'] for _, b in got], [
            '🧪 TEST: ✅ Updated: Some App to 1.3.0', '🧪 TEST: ✅ No new updates. Upgrade available: Some App',
            '<@123456789012345678> 🧪 TEST: ⚠️ Not checked for a week: Some App',
            '🧪 TEST: ❌ Update failed: Some App. Rolled back and running.'], 'phones only show this in a notification')
        self.assertEqual([b.get('flags') for _, b in got], [dockback.SILENT] * 2 + [None] * 2, 'only what matters notifies')
        self.assertEqual([b['allowed_mentions'] for _, b in got[1:3]], [{'parse': []}, {'users': ['123456789012345678']}])
        self.assertEqual({b['avatar_url'] for _, b in got}, {'https://example.com/icon.png'})
        failed = got[3][1]
        self.assertTrue(failed['embeds'][0].pop('timestamp'))
        self.assertEqual(failed['embeds'], [{
            'title': 'TEST: Update failed', 'url': 'https://dockback.example.com/app/some-app', 'color': dockback.RED,
            'description': '**Example only. Nothing changed.**',
            'author': {'name': 'Some App', 'url': 'https://some-app.example.com', 'icon_url': 'https://example.com/some-app.png'},
            'fields': [{'name': 'Now', 'value': 'Rolled back and running', 'inline': True}, {'name': 'Version', 'value': '`1.2.3` → `1.3.0`', 'inline': True},
                       {'name': 'Reason', 'value': 'app is unhealthy', 'inline': False}]}])
        self.assertEqual([b['embeds'][0]['url'] for _, b in got[:3]], ['https://dockback.example.com'] * 3, 'every title opens the page')

    def test_several_apps_on_discord(self):
        apps = [type('App', (), {'title': n, 'opts': {'link': link, 'icon': '/icon/x'}, 'changes': []})() for n, link in (('A', 'https://a.example.com'), ('B', ''))]
        body, = dockback.discord_bodies(dockback.updated_message([(apps[0], '`1` → `2`'), (apps[1], 'web: `1` → `2`\ndb: `3` → `4`')]), 'http://localhost:8099')
        self.assertEqual((body['content'], body['embeds'][0]['title']), ('✅ Updated: A, B', '2 apps updated'))
        self.assertEqual(body['embeds'][0]['fields'], [{'name': 'A', 'value': '`1` → `2`\n[Open](https://a.example.com)', 'inline': True},
                                                       {'name': 'B', 'value': 'web: `1` → `2`\ndb: `3` → `4`', 'inline': False}])
        self.assertFalse({'url', 'author'} & set(body['embeds'][0]), 'no address that only works at home')
        body, = dockback.discord_bodies(dockback.updated_message([(apps[1], 'x')]), '')
        self.assertEqual(body['embeds'][0]['author'], {'name': 'B'}, 'no picture that only the page can open')
        body, = dockback.discord_bodies(dockback.nothing_message(), 'https://dockback.example.com')
        self.assertEqual((body['content'], body['embeds'][0]['title'], body['embeds'][0]['url']), ('✅ No new updates', 'No new updates', 'https://dockback.example.com'))
        link = dockback.message('Set', 'Set', 1, [dockback.field('Link', 'https://x.example.com/setup?code=1')], button=('Set password', 'https://x.example.com/setup?code=1'))
        body, = dockback.discord_bodies(link, 'https://x.example.com')
        self.assertEqual((body['embeds'][0]['url'], 'fields' in body['embeds'][0]), ('https://x.example.com/setup?code=1', False))
        long, = dockback.discord_bodies(dockback.message('x', 'x', 1, [dockback.field('A', 'x' * 2000, 'https://a.example.com')]), '')
        self.assertEqual(len(long['embeds'][0]['fields'][0]['value']), 1024)

    def test_discord_gets_the_sentence_when_it_does_not_take_the_box(self):
        got, address = self.receiver(picky=True)
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            (tmp / 'alerts').write_text(f'{address}/alerts?thread_id=1')
            cfg = dockback.Config(self.config(tmp, f'alerts_file = "{tmp}/alerts"'))
            self.assertEqual(dockback.send(cfg, 'alerts', dockback.attention_message(None, 'C', 'why')), ['Discord'])
        self.assertEqual([p for p, _ in got], ['/alerts?thread_id=1'] * 2)
        self.assertEqual([sorted(b) for _, b in got], [['allowed_mentions', 'content', 'embeds', 'username'], ['allowed_mentions', 'content', 'username']])
        self.assertEqual(got[1][1]['content'], '🚨 Needs attention: C. It may be down, and updates are on hold.')

    def examples_on_telegram(self, more='', **receiver):
        got, _ = self.receiver(**receiver)
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            (tmp / 'tokens.env').write_text(f'OTHER=1\nSOME_BOT="{TOKEN}"\n')
            conf = self.config(tmp, f'telegram_chat = -100123\ntelegram_token_file = "{tmp}/tokens.env"\ntelegram_token_name = "SOME_BOT"\n{more}')
            self.assertEqual(dockback.main(['--config', conf, 'test-message']), 0)
        self.assertEqual({b['chat_id'] for _, b in got}, {'-100123'})
        return got

    def test_telegram_gets_a_heading_a_quote_and_a_button_and_only_what_matters_has_a_sound(self):
        got = self.examples_on_telegram('[web]\nurl = "https://dockback.example.com"')
        self.assertEqual({p for p, _ in got}, {f'/bot{TOKEN}/sendRichMessage'})
        self.assertEqual([b['disable_notification'] for _, b in got], [True, True, False, False])
        example = '<blockquote><b>Example only. Nothing changed.</b><br>'
        self.assertEqual([b['rich_message']['html'] for _, b in got], [
            f'<h3>🔵 TEST: Updated: Some App</h3>{example}<b>Version:</b> 1.2.3 → 1.3.0</blockquote>',
            f'<h3>🔵 TEST: No new updates</h3>{example}<b>Upgrade for Some App (app):</b> 1 → 2</blockquote>',
            f'<h3>🟡 TEST: Not checked for a week: Some App</h3>{example}<b>Reason:</b> Registry limit reached or no answer</blockquote>',
            f'<h3>🔴 TEST: Update failed: Some App</h3>{example}<b>Now:</b> Rolled back and running<br><b>Version:</b> 1.2.3 → 1.3.0<br>'
            '<b>Reason:</b> app is unhealthy</blockquote>'])
        self.assertEqual([b['reply_markup']['inline_keyboard'] for _, b in got[2:]], [
            [[{'text': 'Open Dockback', 'url': 'https://dockback.example.com'}]], [[{'text': 'Open Dockback', 'url': 'https://dockback.example.com/app/some-app'}]]])

    def test_telegram_has_no_button_for_an_address_that_only_works_at_home(self):
        for _, body in self.examples_on_telegram('[web]\nurl = "http://localhost:8099"') + self.examples_on_telegram():
            self.assertNotIn('reply_markup', body)

    def test_telegram_gets_text_when_it_does_not_take_the_formatted_message(self):
        got = self.examples_on_telegram(old=True)
        self.assertEqual([p.split('/')[-1] for p, _ in got], ['sendRichMessage', 'sendMessage'] * 4)
        got = [b for _, b in got[1::2]]
        self.assertEqual([b['disable_notification'] for b in got], [True, True, False, False])
        self.assertEqual({(b['parse_mode'], b['link_preview_options']['is_disabled']) for b in got}, {('HTML', True)})
        self.assertEqual(got[0]['text'], '🧪 TEST: ✅ Updated: Some App to 1.3.0\n\n<b>Example only. Nothing changed.</b>\n\n'
                                         '<b>Version</b>\n<code>1.2.3</code> → <code>1.3.0</code>')
        self.assertTrue(got[3]['text'].startswith('🧪 TEST: ❌ Update failed: Some App. Rolled back and running.\n'), got[3]['text'])

    def test_several_apps_and_services_on_telegram(self):
        apps = [(type('App', (), {'title': n, 'opts': {'link': link, 'icon': ''}, 'changes': []})(), text) for n, text, link in (
            ('A & B', '`1` → `2`', 'https://a.example.com/?x=1&y="2"'), ('C', 'web: `1` → `2`\ndb: `3` → `4`', ''))]
        body, = dockback.telegram_rich(dockback.updated_message(apps), '')
        self.assertEqual(body['rich_message']['html'], '<h3>🔵 2 apps updated</h3><blockquote><b><a href="https://a.example.com/?x=1&amp;y=&quot;2&quot;">'
                                                       'A &amp; B</a>:</b> 1 → 2<br><b>C:</b><br>web: 1 → 2<br>db: 3 → 4</blockquote>')
        link = dockback.message('Set', 'Set', dockback.ORANGE, [dockback.field('Link', 'https://x.example.com/setup?code=1')], button=('Set password', 'https://x.example.com/setup?code=1'))
        body, = dockback.telegram_rich(link, '')
        self.assertEqual((body['rich_message']['html'], body['reply_markup']['inline_keyboard'][0][0]['text']), ('<h3>🟡 Set</h3>', 'Set password'))

    def test_long_and_odd_text_fits_in_telegram(self):
        fields = [dockback.field(f'app {i}', '<b> & `a**b**` ' + 'x' * 2000) for i in range(9)]
        texts = list(dockback.telegram_texts(dockback.message('s' * 3000, 'T' * 300, 1, fields, 'd' * 3000)))
        big = list(dockback.telegram_rich(dockback.message('x', 'x', 1, fields * 9), ''))
        self.assertGreater(len(big), 1)
        for body in big:
            self.assertLess(len(html.unescape(re.sub('<[^>]+>', '', body['rich_message']['html']))), 32768)
        for text in texts:
            self.assertIsNone(re.search(r'<(?!/?(b|code)>)', text))
            self.assertLess(len(html.unescape(re.sub('<[^>]+>', '', text))), 4096)
        self.assertEqual(''.join(texts).count('&lt;b&gt; &amp; <code>a**b**</code> x'), 9)

    def test_one_place_can_fail_without_the_other_and_no_token_is_told(self):
        got, address = self.receiver(403)
        good, there = self.receiver()
        dockback.TELEGRAM = address
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            (tmp / 'token').write_text(TOKEN)
            (tmp / 'alerts').write_text(there)
            cfg = dockback.Config(self.config(tmp, f'telegram_chat = "1"\ntelegram_token_file = "{tmp}/token"\nalerts_file = "{tmp}/alerts"'))
            said = len(dockback.LINES)
            self.assertEqual(dockback.send(cfg, 'alerts', dockback.message('x', 'x', 1)), ['Discord'])
            (tmp / 'token').write_text('OTHER=1\n')
            self.assertEqual(dockback.send(cfg, 'updates', dockback.message('x', 'x', 1)), [])
            told = [h['text'] for h in cfg.history()]
            self.assertEqual(sorted(told), ['Telegram for problems: HTTPError 403', 'Telegram for results: no bot token in telegram_token_file'])
            self.assertNotIn('made-up', cfg.history_file.read_text() + ''.join(dockback.LINES[said:]))
        self.assertEqual(([p.split('/')[-1] for p, _ in got], len(good)), (['sendRichMessage', 'sendMessage'], 1))

    def test_the_version_of_ubuntu_is_not_the_version_of_the_app(self):
        image = {'Created': '2030-01-02T00:00', 'Config': {'Labels': {'org.opencontainers.image.version': '24.04', 'org.opencontainers.image.ref.name': 'ubuntu'}}}
        self.assertEqual(dockback.version_of(image), 'image (2030-01-02)')


    def test_the_most_exact_version_tag_is_used(self):
        for tags, want in ((['2', '2.5.13', 'latest'], '2.5.13'), (['2030.1.9-cuda', '2030.1.9'], '2030.1.9'), (['v1.2.3', '1.2'], 'v1.2.3'),
                           (['latest', '3', 'abcdef12', '2030-01-02_050000'], ''), ([], '')):
            self.assertEqual(dockback.exact(tags), want)
        image = {'Created': '2030-01-02T00:00', 'RepoTags': ['localhost/dockback/x:2030-01-02_1', 'some/app:latest'], 'Config': {}}
        self.assertEqual(dockback.version_of(image), 'latest (2030-01-02)')
        branch = {'Labels': {'org.opencontainers.image.version': 'main'}}
        self.assertEqual(dockback.version_of(image | {'Config': branch}), 'latest (2030-01-02)')
        self.assertEqual(dockback.version_of(image | {'RepoTags': ['some/app:1.2.3', 'some/app:latest']}), '1.2.3')

    def test_a_version_is_found_in_the_tags_of_the_registry_and_remembered(self):
        asked = []

        class Registry(http.server.BaseHTTPRequestHandler):
            def answer(self):
                asked.append(self.path)
                body = json.dumps({'tags': ['latest', '1.9.0', '1.10.0', '1.10.1', 'dev']}).encode() if 'tags/list' in self.path else b''
                self.send_response(200)
                self.send_header('Docker-Content-Digest', 'sha256:same' if self.path.endswith('/1.10.0') else 'sha256:other')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                if self.command == 'GET':
                    self.wfile.write(body)

            do_GET = do_HEAD = answer

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Registry)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(dockback.FOUND.clear)
        ref = f'127.0.0.1:{server.server_port}/some/app:latest'
        image = {'Created': '2030-01-02T00:00', 'RepoTags': [ref], 'RepoDigests': [f'{ref}@sha256:same'], 'Config': {}}
        with tempfile.TemporaryDirectory() as d:
            cfg = type('Cfg', (), {'copies': pathlib.Path(d)})
            dockback.learn(cfg, ref, image)
            n = len(asked)
            dockback.learn(cfg, ref, image)
            self.assertEqual(len(asked), n, 'asked only once')
            self.assertEqual(json.loads((cfg.copies / 'versions.json').read_text()), {'sha256:same': '1.10.0'})
        self.assertEqual(dockback.version_of(image | {'RepoTags': []}), '1.10.0', 'also when the tag has moved on')


if __name__ == '__main__':
    unittest.main()
