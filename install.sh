#!/bin/sh
# Installs or upgrades Dockback from this folder. Run it as root: sudo sh install.sh
#
#   sudo sh install.sh               install, or upgrade when it is there already
#   sudo sh install.sh --uninstall   remove the programs; settings and restore points stay
#
# Settings are never overwritten, and nothing is switched on. DESTDIR installs into another folder, for packages and tests.
set -eu
cd "$(dirname "$0")"

dest=${DESTDIR:-}
bin=$dest/usr/local/sbin
units=$dest/etc/systemd/system
conf=$dest/etc/dockback.toml

fail() { echo "install: $*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

if [ -z "$dest" ]; then
	[ "$(id -u)" = 0 ] || fail "run it as root: sudo sh install.sh"
	[ -d /run/systemd/system ] || fail "Dockback needs Linux with systemd"
fi

# Where the restore points are: copies_dir in the settings.
state=$(python3 -c 'import sys, tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["copies_dir"])' "$conf" 2>/dev/null) || state=/var/lib/dockback
! [ -e "$dest$state/in-progress.json" ] || fail "an update is running or was interrupted. Finish it first: dockback recover"

if [ "${1:-}" = --uninstall ]; then
	[ -n "$dest" ] || systemctl disable --now dockback.timer dockback-web.service dockback-recover.service 2>/dev/null || true
	rm -f "$bin/dockback" "$bin/dockback-web" "$units/dockback.service" "$units/dockback.timer" \
		"$units/dockback-web.service" "$units/dockback-recover.service" "$units/dockback.timer.d/zz-page.conf"
	[ -n "$dest" ] || systemctl daemon-reload
	echo "Dockback is removed. These are still there: $conf and $state, which holds the restore points."
	exit 0
fi
[ $# = 0 ] || fail "unknown option $1"

if ! has python3 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
	fail "Python 3.11 or newer is needed"
fi
if [ -z "$dest" ]; then
	docker compose version >/dev/null 2>&1 || fail "Docker with Compose is needed: \"docker compose version\" must work"
	has rsync || fail "rsync is needed: install it with your package manager, such as apt install rsync"
fi

# Each file is written beside the old one and then takes its place, so a running update is not disturbed.
put() {
	mkdir -p "$(dirname "$2")"
	cp "$1" "$2.new"
	chmod "$3" "$2.new"
	mv -f "$2.new" "$2"
}
put dockback "$bin/dockback" 755
put dockback-web "$bin/dockback-web" 755
for unit in dockback.service dockback.timer dockback-recover.service dockback-web.service; do
	put "systemd/$unit" "$units/$unit" 644
done

version=$(python3 "$bin/dockback" --version)
if [ -e "$conf" ]; then
	if [ -z "$dest" ]; then
		systemctl daemon-reload
		systemctl try-restart dockback-web.service
	fi
	echo "Upgraded to $version. Your settings and restore points were not touched."
	exit 0
fi

# First time: look where the apps that are running now have their folders.
folders=$(docker ps -q 2>/dev/null | xargs -r docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' 2>/dev/null |
	while read -r d; do
		if [ -n "$d" ] && [ -d "$d" ]; then dirname "$d"; fi
	done | grep -v -e '["\\]' -e '^/$' | sort | uniq -c | sort -rn | awk '{$1 = ""; print substr($0, 2)}') || folders=
mkdir -p "$(dirname "$conf")"
(umask 077 && cp dockback.example.toml "$conf.new")
if [ -n "$folders" ]; then
	list=$(echo "$folders" | sed 's/.*/"&"/' | paste -sd, - | sed 's/","/", "/g')
	FOLDERS=$list python3 - "$conf.new" <<'PY'
import os, re, sys
text = open(sys.argv[1]).read()
line = f'stacks_dir = [{os.environ["FOLDERS"]}]   # found from the running apps: each holds one folder for each app'
open(sys.argv[1], 'w').write(re.sub(r'^stacks_dir = .*$', lambda m: line, text, count=1, flags=re.M))
PY
fi
mv -f "$conf.new" "$conf"
[ -n "$dest" ] || systemctl daemon-reload

echo "Installed $version."
if [ -n "$folders" ]; then
	echo "Your apps are in:"
	echo "$folders" | sed 's/^/  /'
else
	echo "No running apps were found. Set stacks_dir to the folder that holds your apps."
fi
cat <<TEXT

Next:
  1. Check stacks_dir, and url under [web]:  sudoedit $conf
  2. See what would be copied. Changes nothing:  sudo dockback check
  3. Roll back after a power cut, at boot:  sudo systemctl enable dockback-recover.service
  4. Start the web page:  sudo systemctl enable --now dockback-web.service
  5. Choose its password with this link:  sudo dockback-web setup-link
  6. Update automatically, Sundays at 05:00:  sudo systemctl enable --now dockback.timer
TEXT
