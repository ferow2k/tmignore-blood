BLOOD ?= blood
PYTHON ?= python3

.PHONY: build check test test-live

build:
	$(BLOOD) build --release -o tmignore-blood

check:
	$(BLOOD) check
	$(BLOOD) lint

test: check build
	$(BLOOD) test
	TMIGNORE_LIVE_TESTS=0 $(PYTHON) -m unittest discover -s tests -v

test-live: check build
	@/usr/bin/tmutil status | grep -q 'Running = 0' || { echo "Time Machine must be idle"; exit 1; }
	$(BLOOD) test
	TMIGNORE_LIVE_TESTS=1 $(PYTHON) -m unittest discover -s tests -v
