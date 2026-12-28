"""Pictures of the demo, for the README and to check the design. Needs Playwright:

    docker run --rm -v "$PWD:/w" -w /w mcr.microsoft.com/playwright/python:TAG sh -c \\
        'apt-get -qq update; apt-get -qq install fonts-inter; pip install -q playwright==VERSION; python3 tests/screenshots.py docs'

Fails when a page is wider than the screen or the browser reports a problem.
"""
import concurrent.futures
import pathlib
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
URL = 'http://127.0.0.1:8098'
SETS = {
    'desktop-light': ['/', '/app/cloud', '/activity', '/settings'],
    'desktop-dark': ['/', '/app/media'],
    'phone-light': ['/', '/app/cloud', '/upgrade/cloud/cloud', '/activity', '/settings'],
    'phone-dark': ['/', '/app/media'],
}


def shoot(name, out):
    device, scheme = name.split('-')
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        size = p.devices['iPhone 13'] if device == 'phone' else {'viewport': {'width': 1100, 'height': 760}, 'device_scale_factor': 2}
        size = {k: v for k, v in size.items() if k != 'default_browser_type'}
        page = browser.new_context(**size, color_scheme=scheme, reduced_motion='reduce').new_page()
        page.on('console', lambda m: problems.append(f'{name}: {m.text}') if m.type == 'error' else None)
        page.on('pageerror', lambda x: problems.append(f'{name}: {x}'))
        page.goto(URL)
        page.screenshot(path=out / f'{name}-login.png')
        page.fill('#p', 'demo-password')
        page.click('button.main')
        page.wait_for_selector('.apps')
        for path in SETS[name]:
            page.goto(URL + path)
            wide = page.evaluate('document.documentElement.scrollWidth - innerWidth')
            if wide > 0:
                problems.append(f'{name} {path}: {wide} pixels too wide')
            word = path.strip('/').split('/')[0] or 'home'
            page.screenshot(path=out / f'{name}-{word}.png', full_page=True)
        browser.close()
    return problems


def main():
    out = pathlib.Path(sys.argv[1])
    out.mkdir(exist_ok=True)
    demo = subprocess.Popen([sys.executable, '-B', ROOT / 'tests' / 'demo.py'])
    try:
        time.sleep(2)
        with concurrent.futures.ProcessPoolExecutor() as pool:
            problems = [x for r in pool.map(shoot, SETS, [out] * len(SETS)) for x in r]
    finally:
        demo.terminate()
    print(*problems or ['no problems'], sep='\n')
    return bool(problems)


if __name__ == '__main__':
    sys.exit(main())
