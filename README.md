<div align="center">

<img src="docs/icon.svg" width="88" alt="">

# Dockback

**Updates your Docker Compose apps, and rolls back the version and the data when an update fails.**

[![CI](https://github.com/Evimore/Dockback/actions/workflows/ci.yml/badge.svg)](https://github.com/Evimore/Dockback/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Evimore/Dockback?sort=semver)](https://github.com/Evimore/Dockback/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Install](#install) · [How it works](#how-it-works) · [Guide](docs/guide.md) · [Releases](https://github.com/Evimore/Dockback/releases)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/desktop-dark-home.png">
  <img src="docs/desktop-light-home.png" alt="The Dockback page: two updates available, a major upgrade, and every app with its version">
</picture>

</div>

## Why Dockback

Many apps upgrade their database when a new version starts. If that version then fails, going back to the old image
isn't enough, because the old version can't read the new data.

Dockback stops the app and copies its data before each update. When an update fails, the app gets back both its old
version and its old data.

## Install

```sh
curl -fsSL https://raw.githubusercontent.com/Evimore/Dockback/main/install.sh | sh
```

The installer finds the folders of your running apps, starts the web page and prints a link to choose its password. No app
is updated until you press Update or turn on automatic updates in Settings.

**You need:**

- Linux with systemd, such as Debian 12, Ubuntu 24.04 or newer
- Docker with Compose
- Python 3.11 or newer
- A folder for each app, with its compose file

Run the same command to upgrade Dockback. Your settings and restore points stay. The guide also covers
[installing by hand](docs/guide.md#install-by-hand) and [removing it](docs/guide.md#remove).

> [!IMPORTANT]
> Turn off other automatic updaters, such as Watchtower, for the apps that Dockback updates.

## How it works

1. **Download.** Dockback downloads the new images while the app keeps running.
2. **Copy.** It stops the app, its database included, and copies its data. This is the restore point.
3. **Update.** It starts the new version and waits until the app is healthy.
4. **Roll back.** If the app doesn't become healthy, the old version and data return, and you get a message.

If the power goes out halfway, the update is rolled back at the next start.

## Features

- **Web page** for computer and phone: update, roll back or pause each app.
- **Automatic updates** on the day and at the time you choose.
- **Restore points:** the last three of each app, to roll back later too. Files that didn't change take no extra space.
- **Major upgrades** wait for your approval, for apps [set up that way](docs/guide.md#versions-and-upgrades).
- **Failed versions** are skipped until a newer one comes out.
- **Backup time:** no update starts while your backups run.
- **Discord and Telegram messages** for results and problems.
- **Command line** for updates, rollbacks and restore points.

<p align="center">
  <img src="docs/phone-light-home.png" width="30%" alt="The same page on a phone">
  <img src="docs/phone-light-app.png" width="30%" alt="One app, with its services, restore points and activity">
  <img src="docs/phone-light-upgrade.png" width="30%" alt="The question before a major upgrade">
</p>

To look around first, clone this repository and run `python3 tests/demo.py`. It opens the page with made-up apps and touches
nothing.

## Before you rely on it

- **Restore points are not a backup.** They are on the same machine as your apps.
- **Media is not copied.** Dockback copies the app's own folder and its Docker volumes. `sudo dockback check` lists what
  each app writes elsewhere.
- **Health checks matter.** For an app without one, Dockback can only see that it stays up.
- **Apps are down while their data is copied:** seconds for most, minutes for many gigabytes.
- **Keep the page private.** It can change every app on the server. Only the server itself can open it until you change
  that, and the guide says [how to do so safely](docs/guide.md#open-the-page-from-other-devices).

## Documentation

- [Guide](docs/guide.md): the web page, the command line, versions and upgrades
- [Settings](dockback.example.toml): every option, explained
- [Troubleshooting](docs/guide.md#troubleshooting)
- [Security](SECURITY.md): how to report a problem and check a download

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
