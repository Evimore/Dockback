"""The Discord messages. No Docker needed: python3 -m unittest tests.test_messages"""
import http.server
import importlib.machinery
import importlib.util
import json
import pathlib
import tempfile
import threading
import unittest

path = str(pathlib.Path(__file__).resolve().parent.parent / 'dockback')
loader = importlib.machinery.SourceFileLoader('dockback', path)
dockback = importlib.util.module_from_spec(importlib.util.spec_from_loader('dockback', loader))
loader.exec_module(dockback)


class Messages(unittest.TestCase):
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

    def test_examples_use_titles_and_links_and_say_test(self):
        got = []

        class Hook(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Hook)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as d:
            tmp = pathlib.Path(d)
            (tmp / 'stacks' / 'some-app').mkdir(parents=True)
            (tmp / 'stacks' / 'some-app' / 'compose.yml').write_text('services: {}')
            for kind in ('updates', 'alerts'):
                (tmp / kind).write_text(f'http://127.0.0.1:{server.server_port}/{kind}')
            (tmp / 'settings.toml').write_text(f'''
stacks_dir = "{tmp}/stacks"
copies_dir = "{tmp}/copies"
[notify]
updates_file = "{tmp}/updates"
alerts_file = "{tmp}/alerts"
avatar = "https://example.com/icon.png"
mention = "123456789012345678"
[stacks.some-app]
title = "Some App"
link = "https://some-app.example.com"
''')
            self.assertEqual(dockback.main(['--config', str(tmp / 'settings.toml'), 'test-message']), 0)
        self.assertEqual([p for p, _ in got], ['/updates'] * 4 + ['/alerts'])
        for _, body in got:
            self.assertEqual(body['avatar_url'], 'https://example.com/icon.png')
            self.assertIn('TEST', body['content'] or body['embeds'][0]['title'])
            self.assertNotIn('say', body['embeds'][0])
        self.assertEqual([b['content'] for _, b in got], [
            '', '', '🧪 TEST: ⚠️ Not checked for a week: Some App',
            '<@123456789012345678> 🧪 TEST: ⏳ Update pending: Some App 2',
            '🧪 TEST: ❌ Update failed: Some App. Rolled back and running.'], 'phones only show this in a notification')
        self.assertEqual([b['allowed_mentions'] for _, b in got[2:4]], [{'parse': []}, {'users': ['123456789012345678']}])
        self.assertEqual(got[4][1]['embeds'][0]['url'], 'https://some-app.example.com')
        self.assertIn('https://some-app.example.com', got[0][1]['embeds'][0]['fields'][0]['value'])
        self.assertEqual(got[4][1]['embeds'][0]['color'], dockback.RED)

    def test_the_version_of_ubuntu_is_not_the_version_of_the_app(self):
        image = {'Created': '2030-01-02T00:00', 'Config': {'Labels': {'org.opencontainers.image.version': '24.04', 'org.opencontainers.image.ref.name': 'ubuntu'}}}
        self.assertEqual(dockback.version_of(image), 'built 2030-01-02')


if __name__ == '__main__':
    unittest.main()
