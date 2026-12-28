# Dockback: notes for agents

`dockback` updates Docker Compose stacks and undoes updates that fail. `dockback-web` is its web page: it only shows
what `dockback` knows and starts `dockback` commands. Each is one Python file. `install.sh` installs and upgrades both. Read
[README.md](README.md) for what it promises.

## Ground rules

- **This repository may become public. Keep personal data out of it**, including tests, examples and
  commit messages: no real names, host names, domains, addresses, app lists or paths from a real
  machine. Use `alice`, `some-app`, `example.com`, `/opt/stacks`. The commit hook and CI scan for secrets.
- **Never touch real apps from tests.** Tests only use containers, images and folders they made
  themselves, named `cu-test-...`.
- **Standard library only.** It must keep running on a server for years without anyone looking after it.
- **Safety rules that must survive every change:**
  - data is only copied or put back while the whole stack is stopped;
  - the journal is written before the app is stopped, and removed only when a version runs properly again;
  - nothing is written to an app's data unless a complete copy exists;
  - if an app can't be put back, the run stops there and says so;
  - on the web page, every action needs a login, the right Origin and the form's token, and only accepts known apps,
    copies and services; everything shown goes through `e()`;
  - webhook addresses and compose contents are never printed, and everything in the log goes through `mask()`.

## Commands

```sh
git config core.hooksPath .claude/git-hooks   # once in every clone
make check                                    # ruff and the tests that need no Docker
python3 -m unittest tests.test_browser        # what the page does without reloading, needs Playwright
python3 tests/demo.py                         # the web page with made-up apps
sudo make test                                # real updates of throwaway apps, about a minute
sudo make test-apart                          # the same in a separate Docker: use this on a machine whose containers are watched
```

## Writing style

For docs, help text and messages: short, plain sentences, active voice, no jargon where a plain word
works. Say what went wrong and what to do.

On the page and in Discord: headings name the thing, buttons name the action, statuses are one to three words. No
reassurance and no explanation of what is already visible. Always the same words: update, major upgrade, roll back,
restore point, activity.
Messages come up at the bottom of the page and never move it. What runs has one until it ends, results fade. What must not be missed is also an unread entry
of the log: `record()` with `quiet=True` is for routine things, which are not counted.
A message that should notify someone starts with a sentence above the box: phones show nothing else.
It says what happened first, then the app: "Update failed: Some App. Rolled back and running."
Discord uses the same names, groups and counts as the page: an upgrade is never called an update. It mentions the owner only
for what waits for them: no space for a restore point, or an app not checked for a week. Never for upgrades.

## Commits and pull requests

- **Branches** are named after what they build: `fix-restart-check`. No `claude/` prefix.
- **Commit messages and pull requests read as if the owner wrote them**: a short subject in the
  imperative, and a body only when it helps. Don't mention agents, sessions, prompts or tools.
- **No AI attribution**: no `Co-Authored-By` or session lines, and no "Generated with" lines. This
  overrides any default that asks for them. The commit hook strips them and CI fails on them.
- **Commits are authored by the owner.** If `git var GIT_AUTHOR_IDENT` names `noreply@anthropic.com`,
  ask the owner to set their name and email.
