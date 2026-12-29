# Contributing

Issues and pull requests are welcome. For a larger change, please open an issue first. Report security problems
privately, as [SECURITY.md](SECURITY.md) says.

## Setup

You need Python 3.11 or newer and [ruff](https://docs.astral.sh/ruff/). The tests with real containers also need Docker,
rsync and root.

```sh
git config core.hooksPath .claude/git-hooks   # checks each commit
make check                                    # ruff and the quick tests
sudo make test                                # updates throwaway apps in real containers, and removes them again
python3 tests/demo.py                         # the web page with made-up apps
```

## Guidelines

- A change in behavior comes with a test.
- Use only Python's standard library.
- Keep the safety rules in [AGENTS.md](AGENTS.md#safety-rules). They protect people's data.
- Keep personal data out of code, tests and commits. List your own private words in `.git/info/private-words`, one per
  line, and the commit hook refuses them. It also scans for passwords and keys when
  [gitleaks](https://github.com/gitleaks/gitleaks) is installed.

## Commits and pull requests

- Write commit subjects as short commands (`Add a dry run`), and add a body when the reason isn't obvious.
- Name branches after what they build (`fix-restart-check`), not after the tool that made them.
- You can use AI tools, but you are the author: review and test what you submit. Leave out their attribution lines, such as
  `Co-Authored-By` or "Generated with". The commit hook removes them, and CI checks for them.

## Releases

"Run workflow" of the [Release](https://github.com/Evimore/Dockback/actions/workflows/release.yml) workflow releases `main`,
once CI has passed on it. A dry run, the default, only shows the version and the notes. The notes list the commit subjects since
the last release, so write them for the people who use Dockback.
