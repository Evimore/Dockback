VERSION ?= dev
DIST = build/dockback-$(VERSION)

.PHONY: check test test-apart install dist

check:
	ruff check
	python3 -B -m unittest tests.test_messages tests.test_web tests.test_retry tests.test_log tests.test_install

# Needs Docker and root; runs the independent tests side by side.
test:
	printf '%s\n' Good Broken BigVersion FullDisk LookAndPause SharedImage CrashLoop PowerCut Database | \
		DOCKBACK_E2E=1 xargs -P 6 -I{} python3 -B -m unittest tests.test_e2e.{}

# The same in a Docker of its own, so that whatever watches this machine's containers doesn't raise alarms.
test-apart:
	docker run -d --rm --privileged --name cu-test-docker -v $(CURDIR):/w:ro -w /w docker:dind >/dev/null
	docker exec cu-test-docker sh -c 'apk add -q python3 rsync coreutils make findutils && until docker info; do sleep 1; done' >/dev/null 2>&1; \
		docker exec cu-test-docker make test; code=$$?; docker stop cu-test-docker >/dev/null; exit $$code

install:
	sh install.sh

dist:
	mkdir -p $(DIST)/systemd $(DIST)/docs
	sed "s/^VERSION = 'dev'/VERSION = '$(VERSION)'/" dockback >$(DIST)/dockback
	cp dockback-web install.sh $(DIST)/
	chmod 755 $(DIST)/dockback $(DIST)/dockback-web
	cp README.md LICENSE dockback.example.toml $(DIST)/
	cp docs/guide.md $(DIST)/docs/
	cp systemd/* $(DIST)/systemd/
	tar -C build -czf build/dockback-$(VERSION).tar.gz dockback-$(VERSION)
	cd build && sha256sum *.tar.gz >SHA256SUMS
