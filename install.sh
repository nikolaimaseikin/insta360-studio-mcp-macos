#!/bin/zsh
# Install an isolated copy. Never replace an unrelated installation.
set -euo pipefail
cd "${0:A:h}"
umask 077
for tool in codex uv swiftc; do
    if ! command -v "$tool" >/dev/null; then
        echo "Missing dependency: $tool. See README.md." >&2
        exit 1
    fi
done
target="$HOME/.insta360-studio-bridge"
if [[ -e "$target" || -L "$target" ]]; then
    echo "Installation already exists at $target. No changes made." >&2
    exit 1
fi
if codex mcp get insta360-studio >/dev/null 2>&1; then
    echo "Codex already has an insta360-studio entry." >&2
    exit 1
fi
mkdir "$target"
cp media.py projects.py server.py smoke.py test_bridge.py Studio.swift setup.sh pyproject.toml uv.lock LICENSE README.md README.ru.md "$target/"
cd "$target"
zsh setup.sh
codex mcp add insta360-studio -- "$target/.venv/bin/python" "$target/server.py"
codex mcp get insta360-studio
