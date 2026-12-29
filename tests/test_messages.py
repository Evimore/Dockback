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
    def receiver(self, status=204):
        """A stand-in for Discord and Telegram: what is sent to it, and its address."""
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(status)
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
''')
        return str(tmp / 'settings.toml')

    def test_long_messages_are_split_within_discords_limits(self):
        fields = [dockback.field(f'app {i}', 'x' * 400) for i in range(60)]
        parts = dockback.split(dockback.updated_embed(fields))
        self.assertEqual([f for p in parts for f in p['fields']], fields)
        for p in parts:
            self.assertLessEqual(len(p['fields']), 25)
            self.assertLess(len(p['title'] + p['description']) + sum(len(f['name'] + f['value']) for f in p['fields']), 6000)

    def test_long_reasons_and_empty_values_are_accepted(self):
        self.assertEqual(len(dockback.field('Reason', 'x' * 5000)['value']), 1024)
        self.assertEqual(dockback.field('Reason', '')['value'], '-')

    def test_reasons_hold_no_secrets(self):
        st = type('App', (), {'title': 'Some App', 'opts': {'link': ''}, 'changes': [], 'name_of': str})()
        for secret in 'postgres://app:hunter2secret@db/app', 'DB_PASSWORD=hunter2secret':
            for text in f'docker failed: {secret}', 'x' * 1010 + ' ' + secret:
                self.assertNotIn('hunter', json.dumps(dockback.undone_embed(st, text)))

    def test_examples_use_titles_and_links_and_say_test(self):
        got, address = self.receiver()
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            for kind in ('updates', 'alerts'):
                (tmp / kind).write_text(f'{address}/{kind}')
            conf = self.config(tmp, f'''updates_file = "{tmp}/updates"
alerts_file = "{tmp}/alerts"
avatar = "https://example.com/icon.png"
mention = "123456789012345678"''')
            self.assertEqual(dockback.main(['--config', conf, 'test-message']), 0)
        self.assertEqual([p for p, _ in got], ['/updates'] * 3 + ['/alerts'])
        for _, body in got:
            self.assertEqual(body['avatar_url'], 'https://example.com/icon.png')
            self.assertIn('TEST', body['content'] or body['embeds'][0]['title'])
            self.assertNotIn('say', body['embeds'][0])
        self.assertEqual([b['content'] for _, b in got], [
            '', '', '<@123456789012345678> 🧪 TEST: ⚠️ Not checked for a week: Some App',
            '🧪 TEST: ❌ Update failed: Some App. Rolled back and running.'], 'phones only show this in a notification')
        self.assertEqual([b['allowed_mentions'] for _, b in got[1:3]], [{'parse': []}, {'users': ['123456789012345678']}])
        self.assertEqual(got[3][1]['embeds'][0]['url'], 'https://some-app.example.com')
        self.assertIn('https://some-app.example.com', got[0][1]['embeds'][0]['fields'][0]['value'])
        self.assertEqual(got[3][1]['embeds'][0]['color'], dockback.RED)

    def test_telegram_gets_the_same_messages_and_only_what_matters_has_a_sound(self):
        got, _ = self.receiver()
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            (tmp / 'tokens.env').write_text(f'OTHER=1\nSOME_BOT="{TOKEN}"\n')
            conf = self.config(tmp, f'telegram_chat = -100123\ntelegram_token_file = "{tmp}/tokens.env"\ntelegram_token_name = "SOME_BOT"')
            self.assertEqual(dockback.main(['--config', conf, 'test-message']), 0)
        self.assertEqual({p for p, _ in got}, {f'/bot{TOKEN}/sendMessage'})
        self.assertEqual([b['disable_notification'] for _, b in got], [True, True, False, False])
        self.assertEqual({(b['chat_id'], b['parse_mode'], b['link_preview_options']['is_disabled']) for _, b in got}, {('-100123', 'HTML', True)})
        self.assertEqual(got[0][1]['text'], '<b>🧪 TEST: ✅ 1 updated ✅</b>\n<b>Example only. Nothing changed.</b>\n\n'
                                            '<b>Some App</b>\n<code>1.2.3</code> → <code>1.3.0</code>\nhttps://some-app.example.com')
        self.assertTrue(got[3][1]['text'].startswith('🧪 TEST: ❌ Update failed: Some App. Rolled back and running.\n'
                                                     '<a href="https://some-app.example.com"><b>Some App</b></a>\n'), got[3][1]['text'])

    def test_long_and_odd_text_fits_in_telegram(self):
        fields = [dockback.field(f'app {i}', '<b> & `a**b**` ' + 'x' * 2000) for i in range(9)]
        texts = list(dockback.telegram_texts(dockback.embed('T' * 300, 1, fields, 'd' * 3000, 's' * 3000)))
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
            self.assertEqual(dockback.send(cfg, 'alerts', dockback.embed('x', 1)), ['Discord'])
            (tmp / 'token').write_text('OTHER=1\n')
            self.assertEqual(dockback.send(cfg, 'updates', dockback.embed('x', 1)), [])
            told = [h['text'] for h in cfg.history()]
            self.assertEqual(sorted(told), ['Telegram for problems: HTTPError 403', 'Telegram for results: no bot token in telegram_token_file'])
            self.assertNotIn('made-up', cfg.history_file.read_text() + ''.join(dockback.LINES[said:]))
        self.assertEqual((len(got), len(good)), (1, 1))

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
