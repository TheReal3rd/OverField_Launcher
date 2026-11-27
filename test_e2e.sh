#!/usr/bin/env bash
# End-to-end smoke test for patched client + of-ps on Linux.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "=== 1) launch.sh smoke (patch + server + HTTP) ==="
./launch.sh --no-game --skip-deps

echo
echo "=== 2) confirm ports ==="
ss -ltn | grep -E '21000|11033' || true

echo
echo "=== 3) client binary patch assertions ==="
python3 - <<'PY'
from pathlib import Path
m = Path("OverField/launcher_Data/il2cpp_data/Metadata/global-metadata.dat").read_bytes()
u = Path("OverField/launcher_Data/data.unity3d").read_bytes()
assert b"https://sdkapi-of-global.inutan.com" not in m
assert b"http://xxxxxxxxxxxx@127.0.0.1:21000" not in m
assert b"http://127.0.0.1:21000" + b"/" * 13 in m
assert b"http://127.0.0.1:21000" + b"/" * 5 in m
assert b"http://192.168.18.178:18881" not in m
assert b":18881" not in u
assert b":21000" in u
assert b"dsp-global-of.inutan.com" in u
cfg = Path("OverField/launcher_Data/StreamingAssets/Config.txt").read_text(encoding="utf-8")
assert "UseLocalServer = TRUE" in cfg
assert "127.0.0.1" in cfg
print("patch assertions OK")
PY

echo
echo "=== 4) Wine hosts ==="
grep -A20 'BEGIN of-ps' "$HOME/.wine/drive_c/windows/system32/drivers/etc/hosts"

echo
echo "=== 5) stop smoke-test server ==="
pkill -f "$ROOT/of-ps-main/venv/bin/python main.py" 2>/dev/null || pkill -f "python main.py" 2>/dev/null || true
sleep 1
echo "ALL E2E CHECKS PASSED"
