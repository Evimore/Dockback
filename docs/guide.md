# Dockback guide

- [Install and upgrade](#install-and-upgrade)
- [Open the page from other devices](#open-the-page-from-other-devices)
- [The web page](#the-web-page)
- [Discord](#discord)
- [Telegram](#telegram)
- [Backups](#backups)
- [Versions and upgrades](#versions-and-upgrades)
- [Command line](#command-line)
- [What Dockback doesn't update](#what-dockback-doesnt-update)
- [Troubleshooting](#troubleshooting)

## Install and upgrade

```sh
curl -fsSL https://raw.githubusercontent.com/Evimore/Dockback/main/install.sh | sh
```

The [script](../install.sh) downloads the latest release, checks it against its checksum and asks for your password through
`sudo`. The first time, it:

- installs `rsync` and Python with your package manager if they are missing;
- finds the folders of the apps that are running now;
- starts the web page, which only the server itself can open;
- makes sure that an update interrupted by a power cut is rolled back at the next start.

Run it again to upgrade. Settings and restore points stay, and the web page restarts by itself.

Dockback runs on the server itself, not in a container, because it stops and replaces containers and must keep running
meanwhile.

### Install by hand

Download the archive of a [release](https://github.com/Evimore/Dockback/releases), and
[check it](../SECURITY.md#checking-a-download) if you like. Then unpack it and run the installer inside, here for version
0.1.0:

```sh
tar -xzf dockback-0.1.0.tar.gz
sudo sh dockback-0.1.0/install.sh
```

### First steps

1. Open the link that the installer printed, and choose a password. For a new link, run `sudo dockback-web setup-link`. A
   link works once, for an hour.
2. Look for your apps on the page. If some are missing, set `stacks_dir` in `/etc/dockback.toml` to the folder that holds
   one folder for each app. It can be a list of several.
3. Run `sudo dockback check` to see what would be copied for each app. It changes nothing.
4. Update one app and see that it works.
5. Turn on automatic updates in Settings.

### Remove

```sh
curl -fsSL https://raw.githubusercontent.com/Evimore/Dockback/main/install.sh | sh -s -- --uninstall
```

Settings stay in `/etc/dockback.toml`, and restore points in `/var/lib/dockback`. Delete them yourself if you don't need
them.

## Open the page from other devices

At first only the server itself can open the page. From another computer, connect over SSH and keep the connection
open. Then open <http://localhost:8099> there:

```sh
ssh -L 8099:localhost:8099 alice@server.example.com
```

To open it at an address of its own:

1. Point a reverse proxy or tunnel at `127.0.0.1:8099`. Use HTTPS, and pass the original `Host` on.
2. Set `url` under `[web]` in `/etc/dockback.toml` to the exact address, such as `https://dockback.example.com`.
3. Run `sudo systemctl restart dockback-web`.

> [!WARNING]
> The page can change every app on the server, so don't put it on the open internet with only its password. Keep it on your
> own network or VPN, or put a login such as Cloudflare Access or Authelia in front of it. Otherwise strangers can ask for
> setup links, and lock you out for five minutes with wrong passwords.

If you only want the command line, turn the page off with `sudo systemctl disable --now dockback-web`.

## The web page

**Apps.** The badges at the top count the apps: press one to see only those, and again to see all. The badges beside
each app say how many of its containers have an update or a major upgrade. Point at a badge, tap it or reach it with the
keyboard to read what is new. Dockback checks for updates once a day.

**Names** come from Docker. An app is called what its folder is called, until you give it another name in its settings. Each
service has the name of its container.

**Notifications.** The bell counts what you have not marked as read: updates, failures, rollbacks, apps that could not be
checked and new passwords.

**All activity** also shows every check, automatic run, login and changed setting. Entries are never deleted. Only when the
log passes 5 MB, checks that found nothing new lose their details after a month.

**Export log** gives you everything in one zip file. Passwords, tokens and webhook addresses in it are replaced by `***`, as
far as Dockback recognizes them, so look through it before you share it.

**Settings** hold the schedule, backup time, restore points, Discord, Telegram, and each app's name, address and icon. They
are kept in `settings.json` in `copies_dir` and win over `/etc/dockback.toml`. Folders, commands and the page's own address
can only be set in the file. All options are explained in [dockback.example.toml](../dockback.example.toml).

## Discord

Add webhooks in Settings and press "Send test". Problems and results can go to the same channel or to two. Only problems, and
results that wait for you, notify you.

A message is one sentence, which is what a phone shows, and a box with the details. When the page has an `https://` address,
the title of the box opens it. An app's icon is shown when it has an address of its own, not when you uploaded it.

Links to choose a new password go to the channel for problems, so **whoever can read that channel can take over the page**. Keep
it to yourself, or leave `alerts_file` out and use `sudo dockback-web setup-link`.

## Telegram

Telegram can be used next to Discord or instead of it. It gets the same messages. Failures, and results that wait for you,
arrive with a sound, and the rest silently.

1. Send `/newbot` to [@BotFather](https://t.me/BotFather). It gives you the bot's token.
2. Open the chat with your new bot and press Start. A bot can't write to you before that.
3. Find your chat ID. For a chat with yourself it is your own user ID, which a bot such as
   [@userinfobot](https://t.me/userinfobot) tells you.
4. Enter both in Settings, and press "Send test".

Links to choose a new password go to this chat too, so **don't use a group that others can read**. To turn Telegram off,
empty the chat ID.

## Backups

Restore points are on the same machine, so they don't replace a backup.

A backup that reads an app's files during an update can hold a mix of old and new ones. Set "Backup time" in Settings,
such as 02:00 to 04:30, and no update starts then. One that is already running finishes, and the rest of the run goes on
afterwards. Rolling back always works.

Restore points contain whatever passwords the app stores. Only root can open their folder.

## Versions and upgrades

Dockback follows the tag in your compose file:

| Tag | What you get |
|---|---|
| `postgres:16` | Every new 16, never 17 |
| `app:3.6` | Every 3.6 fix |
| `app:1.2.3` | No updates, because the version is exact |
| `app:latest` | Every new version, major ones included |

Use a tag like `postgres:16` when a major upgrade needs your attention, and add a `watch` line to the app's settings to
hear when one is out. For an app that only works with certain versions of its helpers, use a tag like `app:3.6` until you
change them together.

**Major upgrades** are never installed by themselves for such tags. Some you approve on the page. Others are left to you, such as
PostgreSQL, whose data has to be moved by hand. The badge says how long your version still gets security fixes.

**Version numbers** come from the image. When it doesn't say one, Dockback looks for the version tag of the same image in
its registry. If there is none, you see the image's tag and date, such as "latest (2030-01-02)".

**When a registry doesn't answer** or limits requests, as Docker Hub does, the scheduled run tries those apps again for up to
six hours. After that they show as "Not checked", never as up to date.

## Command line

```sh
sudo dockback check               # what would be copied and checked; changes nothing
sudo dockback look                # check for updates, without installing them
sudo dockback update some-app     # update one app, or all of them without a name
sudo dockback list                # the restore points
sudo dockback undo some-app       # roll back to the newest one, before the last update
sudo dockback undo some-app 2030-01-06_050012
```

`sudo dockback` lists the other commands.

`undo` restores everything in the app's folder, so newer changes are replaced. It saves the current state first and prints
the command that reverses the rollback.

Automatic updates run on Sundays at 05:00 unless you choose another time. To turn them on without the page:

```sh
sudo systemctl enable --now dockback.timer
```

## What Dockback doesn't update

- Containers started without Compose
- Services that build their own image

Settings lists everything that Dockback can't manage, with the reason.

## Troubleshooting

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
