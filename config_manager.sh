#!/usr/bin/env bash
# Launch the OverField config manager GUI (gacha, wish trees, players, flags).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER="$ROOT/of-ps-main"
PY="${OF_PYTHON:-$SERVER/venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3)"
fi
cd "$SERVER"
exec "$PY" "$SERVER/tools/config_manager_gui.py" "$@"
