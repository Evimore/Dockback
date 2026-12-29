#!/bin/sh
# Installs, upgrades or removes Dockback.
#
#   curl -fsSL https://raw.githubusercontent.com/Evimore/Dockback/main/install.sh | sh
#
# That downloads the latest release, checks it against its checksum and runs the install.sh inside it. In an unpacked
# release or a clone, this file installs what is beside it:
#
#   sudo sh install.sh               install, or upgrade when it is there already
#   sudo sh install.sh --uninstall   remove the programs; settings and restore points stay
#
# Settings are never overwritten, and no app is updated until you ask for it. The first installation starts the web page,
# which only this machine can open. DESTDIR installs into another folder, for packages and tests, and starts nothing.
# DOCKBACK_RELEASE downloads another release, such as https://github.com/Evimore/Dockback/releases/download/v0.1.0
set -eu

# Everything is in functions, and the last line starts it, so that half a download does nothing.

fail() { echo "install: $*" >&2; exit 1; }
has() { command -v "$1" >/dev/null 2>&1; }

fetch() {
	if has curl; then
		curl -fsSL -o "$2" "$1"
	elif has wget; then
		wget -qO "$2" "$1"
	else
		fail "curl or wget is needed"
	fi
}

from_the_web() {
	release=${DOCKBACK_RELEASE:-https://github.com/Evimore/Dockback/releases/latest/download}
	root=
	if [ -z "${DESTDIR:-}" ] && [ "$(id -u)" != 0 ]; then
		has sudo || fail "run it as root"
		root=sudo
	fi
	tmp=$(mktemp -d)
	trap 'rm -rf "$tmp"' EXIT
	trap 'exit 1' HUP INT TERM
	echo "Downloading Dockback..."
	fetch "$release/SHA256SUMS" "$tmp/SHA256SUMS" || fail "could not download $release/SHA256SUMS"
	archive=$(sed -n 's/^[0-9a-f]\{64\} [ *]\(dockback-[0-9A-Za-z.-]*\.tar\.gz\)$/\1/p' "$tmp/SHA256SUMS")
	[ "$(echo "$archive" | wc -w)" = 1 ] || fail "$release/SHA256SUMS does not name one archive"
	fetch "$release/$archive" "$tmp/$archive" || fail "could not download $release/$archive"
	(cd "$tmp" && sha256sum -c SHA256SUMS >/dev/null 2>&1) || fail "$archive does not match its checksum. Nothing was installed. Try again"
	mkdir "$tmp/unpacked"
	tar -xzf "$tmp/$archive" -C "$tmp/unpacked" --strip-components=1
	$root sh "$tmp/unpacked/install.sh" "$@"
}

# Installs a missing program with the package manager of this system.
get() {
	echo "Installing $1..."
	if has apt-get; then
		apt-get -qq update && DEBIAN_FRONTEND=noninteractive apt-get -qq install "$1"
	elif has dnf; then
		dnf -qy install "$1"
	elif has zypper; then
		zypper -qn install "$1"
	elif has pacman; then
		pacman -S --noconfirm --needed "$1"
	else
		false
	fi </dev/null >/dev/null || fail "$1 is needed and could not be installed. Install it with your package manager"
}

# Each file is written beside the old one and then takes its place, so a running update is not disturbed.
put() {
	mkdir -p "$(dirname "$2")"
	cp "$1" "$2.new"
	chmod "$3" "$2.new"
	mv -f "$2.new" "$2"
}

page_answers() {
	python3 - <<'PY'
import sys, time, urllib.request
for _ in range(20):
    try:
        urllib.request.urlopen('http://127.0.0.1:8099/healthz', timeout=2)
        sys.exit()
    except OSError:
        time.sleep(0.5)
sys.exit(1)
PY
}

from_this_folder() {
	dest=${DESTDIR:-}
	bin=$dest/usr/local/sbin
	units=$dest/etc/systemd/system
	conf=$dest/etc/dockback.toml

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

	if [ -z "$dest" ]; then
		docker compose version >/dev/null 2>&1 ||
			fail "Docker with Compose is needed: https://docs.docker.com/engine/install"
		has rsync || get rsync
		has python3 || get python3
	fi
	if ! has python3 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
		fail "Python 3.11 or newer is needed"
	fi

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

	echo "Installed $version."
	if [ -n "$folders" ]; then
		echo "Your apps are in:"
		echo "$folders" | sed 's/^/  /'
		echo "If that is wrong, change stacks_dir in $conf."
	else
		echo "No running apps were found. Set stacks_dir in $conf to the folder that holds your apps."
	fi
	[ -z "$dest" ] || exit 0

	systemctl daemon-reload
	systemctl enable -q dockback-recover.service
	systemctl enable -q --now dockback-web.service
	if ! page_answers; then
		echo
		echo "The web page did not start. See why: sudo journalctl -u dockback-web"
		echo "Once it runs, get the link to choose a password: sudo dockback-web setup-link"
		exit 1
	fi
	cat <<TEXT

Open this link to choose a password. It works once, for an hour:

  $("$bin/dockback-web" setup-link)

If your browser is on another computer, run this there first, and keep it open:

  ssh -L 8099:localhost:8099 ${SUDO_USER:-root}@$(uname -n)

No app is updated until you press Update or turn on automatic updates in Settings.
TEXT
}

here=$(dirname "$0")
if [ "${0##*/}" = install.sh ] && [ -f "$here/dockback" ]; then
	cd "$here"
	from_this_folder "$@"
else
	from_the_web "$@"
fi
