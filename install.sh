#!/bin/sh
# Install proactive-harness from this folder into ~/.proactive-harness/venv and link the command into ~/.local/bin.
# Uses uv when present (uv tool install), else a system Python 3.9+. Installs nothing else and changes nothing else.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
if command -v uv >/dev/null 2>&1; then
  uv tool install --force "$HERE"
  echo "Installed with uv. Run: proactive-harness init"
  exit 0
fi
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Python 3.9+ or uv is needed: https://docs.astral.sh/uv/"; exit 1; }
"$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)' || { echo "Python 3.9+ is needed"; exit 1; }
"$PY" -m venv "$HOME/.proactive-harness/venv"
"$HOME/.proactive-harness/venv/bin/python" -m pip install --quiet "$HERE"
mkdir -p "$HOME/.local/bin"
ln -sf "$HOME/.proactive-harness/venv/bin/proactive-harness" "$HOME/.local/bin/proactive-harness"
echo "Installed. Make sure ~/.local/bin is on PATH, then run: proactive-harness init"
