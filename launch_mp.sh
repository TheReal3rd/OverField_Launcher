#!/usr/bin/env bash
# Local multiplayer test launcher (separate from ./launch.sh / ./launcher.sh).
# Starts of-ps once and opens N Wine clients in isolated prefixes under
# ~/.wine-of-mp/clientN so you can test multiplayer on one machine.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$ROOT/launcher_mp_gui.py" "$@"
