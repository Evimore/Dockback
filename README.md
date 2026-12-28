# Dockback

Updates your Docker Compose apps, and puts back the old version **and the old data** when an update fails.

Most updaters can only go back to the old image. That's not enough for apps that upgrade their
database when they start: the old version can't read the new data. Dockback copies the data first, with
the app stopped, so going back really works.

## What it does

For each app that has something new:

1. Saves the current images and downloads the new ones. The app keeps running.
2. Stops the whole app, its database included, and copies its data.
3. Starts the new version and waits until it's healthy.
4. If that fails, puts the old data and the old version back, and tells you.

A version that failed is skipped until a newer one comes out. The last three copies of each app are kept,
so you can also go back later. If the power goes out halfway, the old version is put back at the next
start. Files that didn't change take no extra space from one copy to the next.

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

It runs on Sundays at 05:00. Change that with `sudo systemctl edit dockback.timer`.
For messages on Discord, fill in `[notify]` and see how they look with `sudo dockback test-message`. Turn off any other
automatic updater first, so that they don't work against each other.

## Use

```sh
sudo dockback list                # the copies you can go back to
sudo dockback undo some-app       # back to the newest copy, before the last update
sudo dockback undo some-app 2030-01-06_050012
```

`undo` puts back everything in the app's folder, so what the app saved since then is replaced. It copies
the current state first and prints the command that reverses the undo.

## Which versions it installs

Dockback follows the tag in your compose file. `image: postgres:16` gets every new 16 and never 17. For
apps where a big jump needs your attention, use a tag like that, and add a `watch` line so that you hear
when a bigger version is out. An app with an exact version, such as `app:1.2.3`, stays where it is.

## Good to know

- **It's only as good as the health check.** For an app without one, Dockback can only see that it stays up.
- The app is down while its data is copied: seconds for most, minutes for many gigabytes.
- **Copies are on the same machine, so they aren't a backup.**
- Copies contain whatever passwords the app stores. Only root can open the folder.
- Apps in `stacks_dir` must be started under their folder's name, which is what Compose does by itself.
- Services that build their own image aren't updated.

All settings are explained in [dockback.example.toml](dockback.example.toml).
