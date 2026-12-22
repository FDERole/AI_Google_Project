#!/bin/sh
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || { echo "Run ./setup.sh first."; exit 1; }
exec .venv/bin/python -m dsa_tutor "$@"
