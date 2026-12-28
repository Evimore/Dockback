VERSION ?= dev
PREFIX ?= /usr/local
DIST = build/dockback-$(VERSION)

.PHONY: check test install dist

check:
	ruff check
	python3 -B -m unittest tests.test_messages

# Needs Docker and root; runs the independent tests side by side.
test:
	printf '%s\n' Good Broken SharedImage CrashLoop PowerCut Database | \
		DOCKBACK_E2E=1 xargs -P 6 -I{} python3 -B -m unittest tests.test_e2e.{}

# Installs or upgrades. Settings are never overwritten, and nothing is switched on.
install:
	install -Dm755 dockback $(DESTDIR)$(PREFIX)/sbin/dockback
	install -Dm644 -t $(DESTDIR)/etc/systemd/system systemd/dockback.service systemd/dockback.timer systemd/dockback-recover.service
	[ -e $(DESTDIR)/etc/dockback.toml ] || install -m600 dockback.example.toml $(DESTDIR)/etc/dockback.toml

dist:
	mkdir -p $(DIST)/systemd
	sed "s/^VERSION = 'dev'/VERSION = '$(VERSION)'/" dockback >$(DIST)/dockback
	chmod 755 $(DIST)/dockback
	cp Makefile README.md LICENSE dockback.example.toml $(DIST)/
	cp systemd/* $(DIST)/systemd/
	tar -C build -czf build/dockback-$(VERSION).tar.gz dockback-$(VERSION)
	cd build && sha256sum *.tar.gz >SHA256SUMS
