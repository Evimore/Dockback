VERSION ?= dev
PREFIX ?= /usr/local
DIST = build/dockback-$(VERSION)

.PHONY: check test test-apart install dist

check:
	ruff check
	python3 -B -m unittest tests.test_messages tests.test_web tests.test_retry

# Needs Docker and root; runs the independent tests side by side.
test:
	printf '%s\n' Good Broken BigVersion LookAndPause SharedImage CrashLoop PowerCut Database | \
		DOCKBACK_E2E=1 xargs -P 6 -I{} python3 -B -m unittest tests.test_e2e.{}

# The same in a Docker of its own, so that whatever watches this machine's containers doesn't raise alarms.
test-apart:
	docker run -d --rm --privileged --name cu-test-docker -v $(CURDIR):/w:ro -w /w docker:dind >/dev/null
	docker exec cu-test-docker sh -c 'apk add -q python3 rsync coreutils make findutils && until docker info; do sleep 1; done' >/dev/null 2>&1; \
		docker exec cu-test-docker make test; code=$$?; docker stop cu-test-docker >/dev/null; exit $$code

# Installs or upgrades. Settings are never overwritten, and nothing is switched on.
install:
	install -Dm755 -t $(DESTDIR)$(PREFIX)/sbin dockback dockback-web
	install -Dm644 -t $(DESTDIR)/etc/systemd/system systemd/dockback.service systemd/dockback.timer systemd/dockback-recover.service systemd/dockback-web.service
	[ -e $(DESTDIR)/etc/dockback.toml ] || install -m600 dockback.example.toml $(DESTDIR)/etc/dockback.toml

dist:
	mkdir -p $(DIST)/systemd
	sed "s/^VERSION = 'dev'/VERSION = '$(VERSION)'/" dockback >$(DIST)/dockback
	cp dockback-web $(DIST)/
	chmod 755 $(DIST)/dockback $(DIST)/dockback-web
	cp Makefile README.md LICENSE dockback.example.toml $(DIST)/
	cp systemd/* $(DIST)/systemd/
	tar -C build -czf build/dockback-$(VERSION).tar.gz dockback-$(VERSION)
	cd build && sha256sum *.tar.gz >SHA256SUMS
