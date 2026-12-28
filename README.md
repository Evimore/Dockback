<img src="docs/icon.svg" width="72" alt="">

# Dockback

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

When a registry doesn't answer or limits requests, as Docker Hub does, the scheduled run tries those apps again
for up to six hours. After that they show as "Not checked", never as up to date.

**Your media is not copied**, only the app's own folder and its Docker volumes. `dockback check` lists
what each app writes to that isn't copied.

## Install

You need Linux with systemd, Docker with Compose, Python 3.11 or newer, rsync and make.

```sh
sudo make install                 # the command, its settings file and the timer
sudoedit /etc/dockback.toml       # at least stacks_dir
sudo dockback check               # what would be copied and checked; changes nothing
sudo dockback update some-app     # try it on one app
sudo systemctl enable dockback-recover.service
sudo systemctl enable --now dockback.timer
```

It runs on Sundays at 05:00. Change that in the settings of the web page, or with `sudo systemctl edit dockback.timer`.
For messages on Discord, fill in `[notify]` and see how they look with `sudo dockback test-message`:
failures go to one channel, and routine results to another that you can set to "Only @mentions". Turn off any other
automatic updater first, so that they don't work against each other.

## The web page

From the page you can see every app and its version, check for updates (it also checks once a day), install them, approve major upgrades, roll back
to a restore point, and pause an app. Its settings hold the schedule, restore points, Discord, and each app's name, address and icon. It's optional: everything also works from the command line.

1. Fill in `[web]` in `/etc/dockback.toml`. `url` is the exact address you'll open.
2. Point your reverse proxy or tunnel at `127.0.0.1:8099`. Use HTTPS, and pass the original `Host` on.
3. `sudo systemctl enable --now dockback-web.service`
4. Open the address and set a password with the link it sends to Discord, or with the one from
   `sudo dockback-web setup-link`. A link works once, for an hour.

**The page can change every app on the server, so don't put it on the open internet with only its password.** Keep it
on your own network or VPN, or put a login such as Cloudflare Access or Authelia in front of it. Otherwise strangers can
ask for setup links and lock you out for five minutes with wrong passwords.

Settings changed on the page are kept in `settings.json` in `copies_dir` and win over `/etc/dockback.toml`. Folders, commands and
the page's own address can only be set in the file.

**Upgrades** lists every newer major version: those you approve on the page, and those that Dockback leaves to you, such as
PostgreSQL, whose data has to be moved by hand. For PostgreSQL it also says how long your version gets security fixes.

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
when one is out. An app with an exact version, such as `app:1.2.3`, stays where it is.

## Good to know

- **It's only as good as the health check.** For an app without one, Dockback can only see that it stays up.
- The app is down while its data is copied: seconds for most, minutes for many gigabytes.
- **Restore points are on the same machine, so they aren't a backup.**
- Restore points contain whatever passwords the app stores. Only root can open the folder.
- Apps in `stacks_dir` must be started under their folder's name, which is what Compose does by itself.
- Services that build their own image aren't updated.

All settings are explained in [dockback.example.toml](dockback.example.toml).
