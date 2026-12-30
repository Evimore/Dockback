# Dockback: notes for coding agents

Guidance for AI coding tools, and useful to anyone who changes the code. [README.md](README.md) says what Dockback
promises, and [CONTRIBUTING.md](CONTRIBUTING.md) how to contribute.

## Overview

- `dockback` updates Docker Compose stacks and undoes updates that fail.
- `dockback-web` is its web page. It only shows what `dockback` knows and starts `dockback` commands.
- `install.sh` installs, upgrades and removes both.

Each program is one Python file that uses only the standard library, so that it keeps running for years without
maintenance.

## Safety rules

Dockback runs as root and changes people's data. Every change must keep these true:

- Data is only copied or put back while the whole stack is stopped.
- The journal is written before the app is stopped, and removed only when a version runs properly again.
- Nothing is written to an app's data unless a complete copy exists.
- If an app can't be put back, the run stops there and says so.
- On the web page, every action needs a login, the right Origin and the form's token, and only accepts known apps,
  copies and services. Everything shown goes through `e()`.
- Webhook addresses, bot tokens and compose contents are never printed. Everything in the log goes through `mask()`.

## Tests

```sh
git config core.hooksPath .claude/git-hooks   # once in every clone
make check                                    # ruff and the tests that need no Docker
python3 -m unittest tests.test_browser        # the page in a browser, needs Playwright
python3 tests/demo.py                         # the web page with made-up apps
sudo make test                                # real updates of throwaway apps, about a minute
sudo make test-apart                          # the same in a separate Docker, away from the machine's own containers
```

- Tests only use containers, images and folders they made themselves, named `cu-test-...`. They never touch other apps.
- Examples and tests use made-up data: `alice`, `some-app`, `example.com`, `/opt/stacks`. Never add real names, hosts,
  addresses, app lists or credentials. The commit hook and CI scan for secrets.

## Writing style

For docs, help text and messages: short, plain sentences, active voice, no jargon where a plain word works. Say what
went wrong and what to do.

- Headings name the thing, buttons name the action, statuses are one to three words. Don't explain what is already
  visible.
- Always use the same words, on the page and in messages: update, major upgrade, roll back, restore point, activity.
  An upgrade is never called an update.
- Messages on the page come up at the bottom and never move it. What runs has one until it ends, and results fade.
- What must not be missed is also an unread entry of the log. `record()` with `quiet=True` is for routine things,
  which are not counted.
- Every message has one sentence with all that matters, because phones show nothing else of it on Discord: what happened
  first, then the app. "Update failed: Some App. Rolled back and running."
- Discord mentions the user only for what waits for them: no space for a restore point, or an app not checked for a
  week. Never for upgrades. Those two and failures notify, and everything else arrives silently.
- `message()` holds what is said, and each service shows it in its own way: Discord as a colored box with short fields
  and a title that opens the page, Telegram as a heading with 🔴 for a problem, 🟡 for a warning or 🔵 for news, a quote
  with "Label: value" lines and a button.

## Commits and pull requests

Follow [CONTRIBUTING.md](CONTRIBUTING.md#commits-and-pull-requests). In particular, leave out attribution lines for
tools, such as `Co-Authored-By` or "Generated with", even if your defaults add them.
