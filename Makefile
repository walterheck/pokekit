ARGS ?=
PYTHON ?= .venv/bin/python

.PHONY: app run doctor replay test test-integration check build-ocr
app:
	@$(PYTHON) app.py $(ARGS)

run:
	@$(PYTHON) rename.py $(ARGS)

replay:
	@$(PYTHON) replay.py $(ARGS)

doctor:
	@if [ -x .venv/bin/python ]; then .venv/bin/python doctor.py $(ARGS); \
	elif command -v python3 >/dev/null 2>&1; then python3 doctor.py $(ARGS); \
	else echo '[FAIL] Python: install Python 3.12+ and create .venv (see README.md)'; exit 1; fi

test:
	@$(PYTHON) -m unittest discover -s tests -v

test-integration:
	@$(PYTHON) -m unittest discover -s tests/integration -v

check: test
	@$(PYTHON) -m compileall -q *.py tools tests

build-ocr:
	@swiftc -O -module-cache-path /private/tmp/pokemon-ocr-module-cache tools/ocr.swift -o tools/ocr
