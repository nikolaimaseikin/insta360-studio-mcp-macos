#!/bin/zsh
set -euo pipefail
cd "${0:A:h}"
umask 077
uv sync --frozen --python 3.12
mkdir -p .bin
swiftc -module-cache-path "$PWD/.bin/SwiftModules" Studio.swift -o .bin/studio
.venv/bin/python -m unittest -q
.venv/bin/python smoke.py
