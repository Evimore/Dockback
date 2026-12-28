# Contributing

Issues and pull requests are welcome.

```sh
git config core.hooksPath .claude/git-hooks
make check
sudo make test
```

- A change in behavior comes with a test. The tests update throwaway apps in real containers, so they
  need Docker, rsync and root. They remove everything they make.
- Keep personal data out of code, tests and commits. List your own private words in
  `.git/info/private-words`, one per line, and the commit hook refuses them. It also scans for
  passwords and keys when [gitleaks](https://github.com/gitleaks/gitleaks) is installed.
- Standard library only.
- Name branches after what they build, and write commit subjects as short commands (`Add a dry run`).
