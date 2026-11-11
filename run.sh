#!/bin/bash
# Run the watcher; caffeinate keeps the Mac awake while it runs.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/playwright install chromium; }
exec caffeinate -i .venv/bin/python watcher.py 2>&1 | tee -a watcher.log
