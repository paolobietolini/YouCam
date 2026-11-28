PYTHON ?= /usr/bin/python3

.PHONY: run test smoke-test install uninstall clean

run:
	$(PYTHON) youcam.py

test:
	$(PYTHON) -m unittest discover -s tests -t .

smoke-test:
	$(PYTHON) youcam.py --smoke-test

install:
	$(PYTHON) youcam.py --install

uninstall:
	$(PYTHON) youcam.py --uninstall

clean:
	find . -name __pycache__ -exec rm -rf {} +
