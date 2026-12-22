#!/bin/sh
cd "$(dirname "$0")" || exit 1
command -v python3 >/dev/null || { echo "Python 3.10 or newer is needed: https://www.python.org/downloads/"; exit 1; }
exec python3 scripts/setup.py
