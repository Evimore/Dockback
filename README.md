<img src="docs/icon.svg" width="72" alt="">

# Dockback

[![CI](https://github.com/Evimore/Dockback/actions/workflows/ci.yml/badge.svg)](https://github.com/Evimore/Dockback/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Evimore/Dockback/actions/workflows/codeql.yml/badge.svg)](https://github.com/Evimore/Dockback/actions/workflows/codeql.yml)
[![Latest release](https://img.shields.io/github/v/release/Evimore/Dockback?sort=semver)](https://github.com/Evimore/Dockback/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Updates your Docker Compose apps, and rolls back the version **and the data** when an update fails.

Most updaters can only roll back the image. That's not enough for apps that upgrade their
database when they start: the old version can't read the new data. Dockback copies the data first, with
the app stopped, so rolling back really works.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/desktop-dark-home.png">
  <img src="docs/desktop-light-home.png" alt="The Dockback page: two updates available, a major upgrade, and every app with its version">
</picture>

<p>
  <img src="docs/phone-light-home.png" width="30%" alt="The same page on a phone">
  <img src="docs/phone-light-app.png" width="30%" alt="One app, with its services, restore points and activity">
  <img src="docs/phone-light-upgrade.png" width="30%" alt="The question before a major upgrade">
</p>

Want to look around first? `python3 tests/demo.py` opens this page with made-up apps, and touches nothing.

## What it does

For each app that has something new:

1. Saves the current images and downloads the new ones. The app keeps running.
2. Stops the whole app, its database included, and copies its data.
3. Starts the new version and waits until it's healthy.
4. If that fails, rolls back the version and the data, and tells you.

A version that failed is skipped until a newer one comes out. The last three restore points of each app are kept,
so you can also roll back later. If the power goes out halfway, the update is rolled back at the next
start. Files that didn't change take no extra space from one restore point to the next.

**Backups** that read an app's files while it is updated can hold a mix of old and new ones. Set "Backup time" in the
settings, such as 02:00 to 04:30, and no update starts then. One that is already running finishes, and the rest of the
run waits and goes on afterwards. Rolling back always works.

When a registry doesn't answer or limits requests, as Docker Hub does, the scheduled run tries those apps again
for up to six hours. After that they show as "Not checked", never as up to date.

**Your media is not copied**, only the app's own folder and its Docker volumes. `dockback check` lists
what each app writes to that isn't copied.

## Install

You need Linux with systemd, Docker with Compose, Python 3.11 or newer, and rsync. Every app needs its own folder with
its compose file. Dockback runs on the server itself, not in a container, because it stops
and replaces containers and must keep running meanwhile.

1. Download the archive of the [latest release](https://github.com/Evimore/Dockback/releases) and unpack it, or clone
   this repository.
2. `sudo sh install.sh`. It finds the folders of the apps that are running now, says what to do next, and switches nothing on.
3. Look at `/etc/dockback.toml`: `stacks_dir` must hold one folder for each app. It can be a list of several.
4. Try it on one app:

```sh
sudo dockback check               # what would be copied and checked; changes nothing
sudo dockback update some-app
```

5. Switch it on:

```sh
sudo systemctl enable dockback-recover.service     # rolls back an update that a power cut interrupted
sudo systemctl enable --now dockback.timer         # updates on Sundays at 05:00
```

Turn off any other automatic updater first, so that they don't work against each other.

**Upgrade** Dockback the same way: unpack the new release and run `sudo sh install.sh`. Settings and restore points
stay, and the web page restarts by itself. **Remove** it with `sudo sh install.sh --uninstall`, which also leaves them.

## The web page

It shows every app with its version. The badges on top count them: press one to see only those apps, and again to see all. Small badges say how many of its containers have an update or a major upgrade. On
the page of an app they are beside each container. Point at a badge, tap it or reach it with the keyboard to read what is new.
You can install updates, approve upgrades, roll back to a restore point, and pause an app. The settings hold the schedule,
backup time, restore points, Discord, and each app's name, address and icon. It also checks for updates once a day. The page is optional:
everything works from the command line too.

**The bell** counts what you have not marked as read: updates, failures, rollbacks, apps that could not be checked and new passwords.
Everything else is in the log too, under **All activity**: every check with what it found, automatic runs, logins and changed settings.
Entries are never deleted. Only when the log passes 5 MB, checks that found nothing new lose their details after a month.
**Export log** gives you all of it in one zip file. Passwords, tokens and webhook addresses in it are replaced by `***`, as far as
Dockback recognizes them, so look through it before you share it.

1. Fill in `[web]` in `/etc/dockback.toml`. `url` is the exact address you'll open.
2. To open it from other devices, point a reverse proxy or tunnel at `127.0.0.1:8099`. Use HTTPS, and pass the original `Host` on.
3. `sudo systemctl enable --now dockback-web.service`
4. Set a password with the link from `sudo dockback-web setup-link`. A link works once, for an hour.
5. For messages, add Discord webhooks on the Settings page and press "Send test". Problems go to one channel, and routine results to
   another that you can set to "Only @mentions".

**The page can change every app on the server, so don't put it on the open internet with only its password.** Keep it
on your own network or VPN, or put a login such as Cloudflare Access or Authelia in front of it. Otherwise strangers can
ask for setup links and lock you out for five minutes with wrong passwords.

Settings changed on the page are kept in `settings.json` in `copies_dir` and win over `/etc/dockback.toml`. Folders, commands and
the page's own address can only be set in the file.

**Names** come from Docker. An app is called what its folder is called, until you give it another name in its settings. Inside,
each service has the name of its container.

**Versions** come from the image. When it doesn't say one, Dockback looks for the version tag of the same image in its registry.
If there is none, you see the image's tag and date, such as "latest (2030-01-02)".

**Upgrades** are newer major versions. Some you approve on the page. Others Dockback leaves to you, such as PostgreSQL,
whose data has to be moved by hand; the badge says how long your version still gets security fixes.

**Whoever can read the Discord channel for alerts can choose a new password**, because the links go there. Keep that
channel to yourself, or leave `alerts_file` out and use `setup-link`.

## Use from the command line

```sh
sudo dockback look                # check for updates, without installing them
sudo dockback list                # the restore points
sudo dockback undo some-app       # roll back to the newest one, before the last update
sudo dockback undo some-app 2030-01-06_050012
```

`sudo dockback` lists the other commands. `undo` restores everything in the app's folder, so newer changes are replaced. It saves
the current state first and prints the command that reverses the rollback.

## Which versions it installs

Dockback follows the tag in your compose file. `image: postgres:16` gets every new 16 and never 17. For
apps where a major upgrade needs your attention, use a tag like that, and add a `watch` line so that you hear
when one is out. The same goes for an app that only works with certain versions of its helpers: keep it on
`app:3.6`, which still gets every 3.6 fix, until you change them together. An app with an exact version, such as `app:1.2.3`, stays where it is.

## Good to know

- **It's only as good as the health check.** For an app without one, Dockback can only see that it stays up.
- The app is down while its data is copied: seconds for most, minutes for many gigabytes.
- **Restore points are on the same machine, so they aren't a backup.**
- Restore points contain whatever passwords the app stores. Only root can open the folder.
- Containers started without Compose aren't updated. Settings lists them, and everything else Dockback can't manage, with the reason.
- Services that build their own image aren't updated.

## When something is wrong

| You see | Do this |
|---|---|
| An app is missing | Look under "Not managed" in Settings. Its folder may not be in `stacks_dir`, or it runs under another name: set `project` for it |
| "Wrong address" | Open exactly the `url` from `[web]`, and let the reverse proxy pass the original `Host` on |
| An update button is gray | It is backup time. Point at the button or tap it to see until when |
| An app "is in several folders" | Two folders in `stacks_dir` hold an app with the same name. Rename one, or Dockback can't tell which is meant |
| "Not checked" | The registry limits requests or did not answer. It is tried again every hour |
| An update fails each time | `sudo dockback --again update some-app` shows why. A slow app may need more "Minutes to become healthy" |
| "Needs attention" | The old version did not start either. Repair the app, then press "Retry rollback" or run `sudo dockback recover` |
| Forgotten password | `sudo dockback-web setup-link` |
| The page does not open | `sudo systemctl status dockback-web` and `sudo journalctl -u dockback-web` |

All settings are explained in [dockback.example.toml](dockback.example.toml).

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately, as
[SECURITY.md](SECURITY.md) says. Dockback has the [MIT License](LICENSE).
