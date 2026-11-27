#!/usr/bin/env bash
# Alias for the GUI launcher (same as ./launch.sh with no args).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$ROOT/launch.sh" --gui
