# Security

## Reporting a vulnerability

Please report security problems privately, through
[Report a vulnerability](https://github.com/Evimore/Dockback/security/advisories/new) on the repository's Security tab,
not in a public issue. Say which version you use, what can go wrong and how to reproduce it.

The newest version gets security fixes.

## Checking a download

Each release comes with a signed record of where its archive was built. To check a download, use the
[GitHub CLI](https://cli.github.com) with the name of your file:

```sh
gh attestation verify dockback-0.1.0.tar.gz --repo Evimore/Dockback
```

If it succeeds, the file was built by a workflow of this repository and hasn't changed since.

## What to know

- Dockback runs as root, because it controls Docker and must keep the owners of the files it copies.
  Its settings file can run commands (`busy`), so only root should be able to change it.
- Copies contain the apps' own passwords. The folder that holds them is open to root only.
- The web page has one password, stored as a scrypt hash. Sessions and setup links are stored as hashes too. Every
  action checks the login, the site it came from and a token. After five wrong passwords it waits five minutes.
  Setup links go to the Discord channel for alerts and to the Telegram chat, so whoever reads those can take over the page.
  It listens on 127.0.0.1 unless you change that. It's meant to sit behind a VPN or another login.
- Webhook addresses and the Telegram bot token are read from separate files and are never printed.
