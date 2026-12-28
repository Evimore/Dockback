"""The web page with made-up apps, to look at or to test. Nothing real is touched and Docker isn't needed.

    python3 tests/demo.py        then open http://127.0.0.1:8098, password "demo-password"
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
PASSWORD = 'demo-password'

# folder: title, [(service, version, health)], what is new
APPS = {
    'cloud': ('Cloud', [('cloud', '30.0.4', 'healthy'), ('cloud-db', '16.4', 'healthy')], []),
    'documents': ('Documents', [('documents', '2.14.1', 'healthy'), ('broker', '7.4.1', 'healthy')], ['documents']),
    'feeds': ('Feeds', [('feeds', '1.24.3', 'healthy')], []),
    'home': ('Home', [('home', '2030.1.2', 'healthy')], ['home']),
    'media': ('Media Server', [('media', '10.10.3', 'healthy')], []),
    'music': ('Music', [('music', '0.54.1', 'healthy')], ['music']),
    'notes': ('Notes', [('notes', '1.9.0', 'healthy')], []),
    'passwords': ('Passwords', [('passwords', '1.32.5', 'healthy')], []),
    'photos': ('Photos', [('photos', '1.121.0', 'healthy'), ('db', '16.4', 'healthy')], []),
    'recipes': ('Recipes', [('recipes', '2.4.1', 'healthy')], []),
    'wiki': ('Wiki', [('wiki', '2.5.306', None)], []),
}

FAKE_DOCKER = '''#!{python}
import json, sys
data, a = json.load(open({data!r})), sys.argv[1:]
if a[0] == 'ps':
    stack = next((x.split('project=')[1] for x in a if 'project=' in x), None)
    names = [c['Config']['Labels'].get('com.docker.compose.project') for c in data['containers']]
    print(*(c['Id'] for c, n in zip(data['containers'], names) if (n == stack if stack else n or '-q' in a)))
elif a[0] == 'inspect':
    print(json.dumps([c for c in data['containers'] if c['Id'] in a]))
elif a[:2] == ['image', 'inspect']:
    names = [x for x in a[2:] if not x.startswith(('-', '{{'))]
    found = [i for i in data['images'] if i['Id'] in names or set(i['RepoTags']) & set(names)]
    print(json.dumps(found) if found else '[]')
    sys.exit(0 if found else 1)
elif a[0] == 'compose' and 'config' in a:
    stack = a[a.index('-p') + 1]
    print(json.dumps({{'services': {{c['Config']['Labels']['com.docker.compose.service']: {{'image': c['Config']['Image']}} for c in
                      data['containers'] if c['Config']['Labels'].get('com.docker.compose.project') == stack}}}}))
elif a[0] in ('buildx', 'tag'):
    print('sha256:none')
else:
    sys.exit('the demo has no docker ' + ' '.join(a))
'''


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace('-', '_'), str(ROOT / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def build(tmp, port):
    """Make a folder with stacks, copies, settings and a fake docker. Returns the settings file."""
    tmp = pathlib.Path(tmp)
    containers, images, settings = [], [], ''
    now = time.time()
    copies = tmp / 'copies'
    for name, (title, services, _) in APPS.items():
        d = tmp / 'stacks' / name
        d.mkdir(parents=True)
        text = 'services:\n'
        settings += f'\n[stacks.{name}]\ntitle = "{title}"\nlink = "https://{name}.example.com"\n'
        stamps = [time.strftime('%Y-%m-%d_%H%M%S', time.localtime(now - days * 86400)) for days in (22, 8)]
        for s, version, health in services:
            tag = version.split('.')[0]
            ref = {'cloud-db': 'postgres', 'db': 'postgres', 'broker': 'redis'}.get(s, f'example/{name}-{s}') + f':{tag}'
            text += f'  {s}:\n    image: {ref}\n'
            key = f'{name}-{s}'
            old = [f'localhost/dockback/{name}-{s}:{stamp}' for stamp in stamps]
            env = [f'APP_MAJOR={tag}']
            key_old = f'{key}-old'
            images.append({'Id': f'sha256:{key}', 'RepoTags': [ref], 'Created': '2030-01-01', 'Config': {
                'Labels': {'org.opencontainers.image.version': version}, 'Env': env}})
            images.append({'Id': f'sha256:{key_old}', 'RepoTags': old, 'Created': '2029-12-01', 'Config': {
                'Labels': {'org.opencontainers.image.version': '.'.join([*version.split('.')[:-1], '0'])}, 'Env': env}})
            containers.append({'Id': key, 'Name': f'/{s}' if s == name or s.startswith(name) else f'/{key}', 'Image': f'sha256:{key}', 'Mounts': [], 'Config': {'Image': ref, 'Labels': {
                'com.docker.compose.project': name, 'com.docker.compose.service': s,
                'com.docker.compose.project.working_dir': str(d)}},
                'State': {'Running': True, 'StartedAt': 'x', 'Health': {'Status': health} if health else None}})
        (d / 'compose.yml').write_text(text)
        if name in ('home', 'media', 'photos', 'documents'):
            for stamp in stamps:
                c = copies / name / stamp
                (c / 'dir0').mkdir(parents=True)
                (c / 'copy.json').write_text(json.dumps({'images': {s: {} for s, _, _ in services}, 'wanted': [], 'sources': {},
                                                         'exclude': [], 'compose': text}))
    for name, labels in ('tunnel', {}), ('monitor-web-1', {'com.docker.compose.project': 'monitor', 'com.docker.compose.service': 'web',
                                                           'com.docker.compose.project.working_dir': '/srv/monitor'}):
        containers.append({'Id': name, 'Name': f'/{name}', 'Image': 'sha256:other', 'Mounts': [], 'Config': {'Image': 'example/other', 'Labels': labels},
                           'State': {'Running': True, 'StartedAt': 'x'}})
    settings += 'watch = []\n'
    settings = settings.replace('[stacks.cloud]\n', '''[stacks.cloud]
watch = [{ service = "cloud", image = "example/cloud:latest", env = "APP_MAJOR", upgrade = true },
         { service = "cloud-db", image = "example/db:latest", env = "APP_MAJOR" }]
''')
    (tmp / 'data.json').write_text(json.dumps({'containers': containers, 'images': images}))
    (tmp / 'bin').mkdir()
    (tmp / 'bin' / 'docker').write_text(FAKE_DOCKER.format(python=sys.executable, data=str(tmp / 'data.json')))
    (tmp / 'bin' / 'docker').chmod(0o755)
    (tmp / 'bin' / 'systemctl').write_text(f'''#!/bin/sh
case "$*" in *TimersCalendar*) printf 'UnitFileState=enabled\\nTimersCalendar={{ OnCalendar=Sun *-*-* 05:00:00 ; next_elapse=x }}\\n';;
show*) echo @{int(now // 86400 + 3) * 86400 + 18000};; esac
''')
    (tmp / 'bin' / 'systemctl').chmod(0o755)
    (tmp / 'settings.toml').write_text(f'''stacks_dir = "{tmp}/stacks"
copies_dir = "{copies}"
[web]
url = "http://127.0.0.1:{port}"
listen = ["127.0.0.1:{port}"]
{settings}''')
    copies.mkdir(exist_ok=True)
    (copies / 'new.json').write_text(json.dumps({
        'time': int(now - 720), 'updates': {n: a[2] for n, a in APPS.items() if a[2]}, 'unknown': [], 'versions': {
            'documents/documents': ['', '2.14.3'], 'home/home': ['', '2030.1.3'], 'music/music': ['', '0.55.0']},
        'majors': {'cloud/cloud': {'have': 30, 'newest': 31, 'upgrade': True}, 'cloud/cloud-db': {'have': 16, 'newest': 18, 'upgrade': False}}}))
    (copies / 'paused.json').write_text('["wiki"]')
    history = [(8.1, 'photos', 'updated', '1.120.0 → 1.121.0'), (8.1, 'home', 'updated', '2030.1.0 → 2030.1.2'),
               (8, 'music', 'undone', 'music 0.54.1 → 0.55.0: music is unhealthy'),
               (6, 'media', 'went back', 'to the copy ' + time.strftime('%Y-%m-%d_%H%M%S', time.localtime(now - 8 * 86400))),
               (5.9, 'media', 'updated', 'media 10.10.0 → 10.10.3'), (3, 'wiki', 'paused', ''),
               (2.5, '', 'ran', 'No new updates'), (1.5, '', 'checked', '3 updates, 2 upgrades'), (0.5, '', 'checked', '3 updates, 2 upgrades'), (0.4, 'home', 'settings', 'Restore points: 3 → 4')]
    details = 'Checked 11 apps\n\nUpdates\n  Documents: documents 2.14.3\n  Home: home 2030.1.3\n  Music: music 0.55.0\n\nUpgrades\n  Cloud: cloud 30 → 31\n'
    (copies / 'history.jsonl').write_text(''.join(json.dumps(
        {'time': int(now - d * 86400), 'stack': s, 'result': r, 'text': t} | ({'auto': True, 'details': details} if r in ('checked', 'ran') else {})
        | ({'quiet': True} if r in ('checked', 'ran', 'paused', 'settings') else {})) + '\n' for d, s, r, t in history))
    (copies / 'read.json').write_text('{"upto": 2}')
    return tmp / 'settings.toml'


def main():
    with tempfile.TemporaryDirectory(prefix='dockback-demo-') as tmp:
        port = int(sys.argv[1]) if len(sys.argv) > 1 else 8098
        conf = build(tmp, port)
        os.environ['PATH'] = f'{tmp}/bin:' + os.environ['PATH']
        web = load('dockback-web')
        login = web.Login(web.core.Config(conf))
        code = login.new_link(web.core.Config(conf)).split('code=')[1]
        login.set_password(code, PASSWORD)
        print(f'open http://127.0.0.1:{port} and log in with {PASSWORD}', flush=True)
        web.main(['--config', str(conf)])


if __name__ == '__main__':
    main()
