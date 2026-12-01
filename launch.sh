#!/usr/bin/env bash
# OverField Linux launcher.
# Default (no args): open the settings GUI.
# Headless / scripted: ./launch.sh --cli [options]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# --- Clear certificates and exit --------------------------------------------
# Removes relay pins and the relay/login certs so they regenerate next start.
if [[ "${1:-}" == "--clear-certs" || "${1:-}" == "--clear-certificates" ]]; then
  exec python3 "$ROOT/launcher_gui.py" --clear-certs
fi
if [[ "${1:-}" == "--restore-content" ]]; then
  exec python3 "$ROOT/launcher_gui.py" --restore-content
fi

# --- GUI is the default entrypoint ------------------------------------------
# With no arguments (or only --gui), open the configure-then-launch window.
# Pass --cli to use the old non-interactive flow.
if [[ $# -eq 0 ]] || [[ "${1:-}" == "--gui" ]]; then
  exec python3 "$ROOT/launcher_gui.py"
fi
if [[ "${1:-}" != "--cli" && "${1:-}" != "-h" && "${1:-}" != "--help" ]]; then
  # Unknown bare invocation that isn't --cli: still prefer GUI so users
  # don't accidentally fire the game with no settings window.
  case "${1:-}" in
    --game-only|--no-patch|--no-game|--mitm|--skip-deps|--check|--wine|--wineprefix)
      set -- --cli "$@"
      ;;
    *)
      exec python3 "$ROOT/launcher_gui.py" "$@"
      ;;
  esac
fi
if [[ "${1:-}" == "--cli" ]]; then
  shift
fi

SERVER_DIR="$ROOT/of-ps-main"
GAME_DIR="$ROOT/OverField"
GAME_EXE="$GAME_DIR/launcher.exe"
PATCHER="$ROOT/patch_client.py"
REDIR_SRC="$ROOT/redir_connect.c"
REDIR_SO=""  # set by build_redir() to a space-free path under $XDG_RUNTIME_DIR
VENV_DIR="${OF_VENV:-$SERVER_DIR/venv}"
WINE="${WINE:-wine}"

# If launched via sudo, keep using the invoking user's Wine prefix/home.
if [[ "${EUID}" -eq 0 && -n "${SUDO_USER:-}" ]]; then
  REAL_HOME="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
  REAL_USER="$SUDO_USER"
  warn_root=1
else
  REAL_HOME="${HOME}"
  REAL_USER="${USER:-$(id -un)}"
  warn_root=0
fi
WINEPREFIX="${WINEPREFIX:-$REAL_HOME/.wine}"
export WINEPREFIX HOME="$REAL_HOME"

SERVER_HTTP_PORT="${OF_HTTP_PORT:-21000}"
GAME_PORT="${OF_GAME_PORT:-11033}"

pick_log_dir() {
  local candidates=(
    "$ROOT/.of-launch-logs"
    "${XDG_RUNTIME_DIR:-/tmp}/of-launch-$REAL_USER"
    "/tmp/of-launch-$REAL_USER"
  )
  local d
  for d in "${candidates[@]}"; do
    mkdir -p "$d" 2>/dev/null || true
    if [[ -d "$d" && -w "$d" ]]; then
      # Ensure log files themselves are writable (root-owned leftovers break redirects).
      if [[ -e "$d/server.log" && ! -w "$d/server.log" ]]; then
        continue
      fi
      printf '%s' "$d"
      return 0
    fi
  done
  return 1
}

LOG_DIR="$(pick_log_dir)" || {
  echo "[of-launch] ERROR: no writable log directory (try: sudo chown -R \$USER:\$USER \"$ROOT/.of-launch-logs\")" >&2
  exit 1
}
SERVER_LOG="$LOG_DIR/server.log"

START_SERVER=1
RUN_PATCH=1
SKIP_DEPS=0
CHECK_ONLY=0
START_MITM=0
NO_GAME=0

SERVER_PID=""

usage() {
  cat <<'EOF'
Usage: ./launch.sh                 # GUI (configure IP, then Launch)
       ./launch.sh --gui           # same
       ./launch.sh --cli [options] # non-interactive (old behavior)

GUI lets you host a local of-ps or join an external server IP, then
patches the client on the fly and starts the game under Wine.

CLI options (require --cli):
  --game-only         Do not start the private server
  --no-patch          Skip client binary/config patch
  --no-game           Start server/patch only (for testing)
  --mitm              Also start mitmproxy (optional fallback)
  --skip-deps         Skip venv / dependency checks
  --check             Validate paths/deps only, then exit
  --wine BIN          Wine binary (default: wine)
  --wineprefix PATH   Wine prefix (default: ~/.wine)
  -h, --help          Show this help
EOF
}

log()  { printf '[of-launch] %s\n' "$*"; }
warn() { printf '[of-launch] WARNING: %s\n' "$*" >&2; }
die()  { printf '[of-launch] ERROR: %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --game-only) START_SERVER=0; shift ;;
    --no-patch) RUN_PATCH=0; shift ;;
    --no-game) NO_GAME=1; shift ;;
    --mitm) START_MITM=1; shift ;;
    --skip-deps) SKIP_DEPS=1; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    --wine) WINE="${2:?}"; shift 2 ;;
    --wineprefix) WINEPREFIX="${2:?}"; export WINEPREFIX; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (try --help)" ;;
  esac
done

cleanup() {
  local ec=$?
  trap - EXIT INT TERM
  if [[ "${CHECK_ONLY:-0}" -eq 1 ]]; then
    exit "$ec"
  fi
  # Keep server alive for --no-game test mode unless we started it and user Ctrl-C'd.
  if [[ "${NO_GAME:-0}" -eq 1 && "${ec}" -eq 0 ]]; then
    log "server left running on :$SERVER_HTTP_PORT (pid ${SERVER_PID:-unknown})"
    exit 0
  fi
  log "shutting down..."
  if [[ -n "${SERVER_PID:-}" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -INT "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  pkill -f "mitmdump.*Redirect.py" 2>/dev/null || true
  exit "$ec"
}
trap cleanup EXIT INT TERM

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

port_open() {
  local port="$1"
  python3 - "$port" <<'PY'
import socket, sys
port = int(sys.argv[1])
s = socket.socket()
s.settimeout(0.4)
try:
    s.connect(("127.0.0.1", port))
except OSError:
    sys.exit(1)
finally:
    s.close()
PY
}

wait_for_port() {
  local port="$1" label="$2" tries="${3:-120}"
  local i
  for ((i = 1; i <= tries; i++)); do
    if port_open "$port"; then
      log "$label is up on :$port"
      return 0
    fi
    # Bail early if the process died.
    if [[ -n "${SERVER_PID:-}" ]] && ! kill -0 "$SERVER_PID" 2>/dev/null; then
      return 1
    fi
    sleep 0.25
  done
  return 1
}

check_paths() {
  [[ -f "$GAME_EXE" ]] || die "game not found: $GAME_EXE"
  [[ -f "$SERVER_DIR/main.py" ]] || die "private server not found"
  [[ -f "$PATCHER" ]] || die "patcher not found: $PATCHER"
  [[ -f "$SERVER_DIR/proto/net_pb2.py" ]] || warn "proto/net_pb2.py missing"
  [[ -d "$SERVER_DIR/resources/data" ]] || warn "resources/data missing"
}

ensure_proto() {
  [[ -f "$SERVER_DIR/proto/net_pb2.py" ]] && return
  command -v protoc >/dev/null 2>&1 || return
  log "compiling proto/net.proto"
  (cd "$SERVER_DIR/proto" && protoc net.proto --python_out .)
}

ensure_resources() {
  local data_dir="$SERVER_DIR/resources/data"
  if [[ -d "$data_dir" ]] && [[ -n "$(ls -A "$data_dir" 2>/dev/null || true)" ]]; then
    return
  fi
  local url="${OF_RESOURCES_URL:-https://github.com/byzp/of-ps/releases/download/v3.0/resources.zip}"
  local zip="/tmp/of-ps-resources-$$.zip"
  mkdir -p "$SERVER_DIR/resources"
  log "downloading server resources"
  curl -fL --progress-bar -o "$zip" "$url"
  unzip -o "$zip" -d "$SERVER_DIR/resources" >/dev/null
  rm -f "$zip"
}

ensure_venv() {
  if [[ "$SKIP_DEPS" -eq 1 ]]; then
    [[ -x "$VENV_DIR/bin/python" ]] || die "venv missing at $VENV_DIR"
    return
  fi
  need_cmd python3
  if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    log "creating venv at $VENV_DIR"
    python3 -m venv "$VENV_DIR"
  fi
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"
  if ! python -c "import fastapi, uvicorn, google.protobuf" 2>/dev/null; then
    log "installing server dependencies"
    pip install -U pip wheel >/dev/null
    pip install -r "$SERVER_DIR/requirements-server.txt"
  fi
  if [[ "$START_MITM" -eq 1 ]]; then
    if ! python -c "from importlib.metadata import version; v=version('mitmproxy'); exit(0 if int(v.split('.')[0])>=10 else 1)" 2>/dev/null; then
      pip install 'mitmproxy>=10'
    fi
  fi
  ensure_proto
  ensure_resources
}

build_redir() {
  # ld.so splits LD_PRELOAD on spaces; never load from a path that contains them.
  local so_dir="${XDG_RUNTIME_DIR:-/tmp}/of-launch-$REAL_USER"
  mkdir -p "$so_dir"
  REDIR_SO="$so_dir/redir_connect.so"
  if [[ -f "$REDIR_SO" && "$REDIR_SO" -nt "$REDIR_SRC" ]]; then
    return 0
  fi
  need_cmd gcc
  log "building connect() redirect helper: $REDIR_SO"
  gcc -shared -fPIC -O2 \
    -DOF_HTTP_PORT="$SERVER_HTTP_PORT" \
    -DOF_GAME_PORT="$GAME_PORT" \
    -o "$REDIR_SO" "$REDIR_SRC" -ldl
}

patch_client() {
  [[ "$RUN_PATCH" -eq 1 ]] || { log "skipping client patch"; return; }
  log "patching client to 127.0.0.1:${SERVER_HTTP_PORT}"
  python3 "$PATCHER" --wineprefix "$WINEPREFIX"
  build_redir
}

stop_existing_server() {
  # Free ports so a relaunch picks up handler/code changes (old process keeps stale modules).
  local pids
  pids="$(ss -ltnp 2>/dev/null | awk -v hp=":$SERVER_HTTP_PORT" -v gp=":$GAME_PORT" '
    index($4, hp) || index($4, gp) {
      if (match($0, /pid=[0-9]+/)) {
        print substr($0, RSTART+4, RLENGTH-4)
      }
    }' | sort -u)"
  if [[ -z "$pids" ]]; then
    # Fallback: of-ps main.py in this tree
    pids="$(pgrep -f "$SERVER_DIR/main.py" 2>/dev/null || true)"
  fi
  if [[ -n "$pids" ]]; then
    log "stopping existing private server (pids: $(echo $pids | tr '\n' ' '))"
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    sleep 1
    # shellcheck disable=SC2086
    kill -9 $pids 2>/dev/null || true
    sleep 0.5
  fi
}

start_server() {
  [[ "$START_SERVER" -eq 1 ]] || {
    if port_open "$SERVER_HTTP_PORT"; then
      log "private server already listening on :$SERVER_HTTP_PORT"
      return 0
    fi
    die "private server not running on :$SERVER_HTTP_PORT"
  }
  stop_existing_server
  if port_open "$SERVER_HTTP_PORT"; then
    die "port :$SERVER_HTTP_PORT still in use after stop"
  fi

  if [[ -f "$SERVER_DIR/player.db" && ! -w "$SERVER_DIR/player.db" ]]; then
    die "player.db is not writable. Run: sudo chown $REAL_USER:$REAL_USER \"$SERVER_DIR/player.db\""
  fi

  # Ensure DB path is usable even if a root-owned leftover exists beside it.
  if [[ -d "$SERVER_DIR/__pycache__" && ! -w "$SERVER_DIR/__pycache__" ]]; then
    warn "of-ps-main/__pycache__ not writable (sudo leftover); continuing"
  fi

  : >"$SERVER_LOG" || die "cannot write server log: $SERVER_LOG"
  log "starting private server (logs: $SERVER_LOG)"
  (
    cd "$SERVER_DIR"
    # shellcheck disable=SC1091
    source "$VENV_DIR/bin/activate"
    # Avoid writing into root-owned __pycache__ leftovers from sudo runs.
    export PYTHONDONTWRITEBYTECODE=1
    # Keep stdin open: prompt_toolkit EOF would stop the whole server.
    exec python main.py < <(sleep infinity)
  ) >>"$SERVER_LOG" 2>&1 &
  SERVER_PID=$!

  if ! wait_for_port "$SERVER_HTTP_PORT" "private server" 120; then
    warn "server failed; last log lines:"
    tail -n 80 "$SERVER_LOG" >&2 || true
    die "private server failed to start on :$SERVER_HTTP_PORT"
  fi
  if ! port_open "$GAME_PORT"; then
    warn "HTTP is up but game port :$GAME_PORT not open yet (continuing)"
  else
    log "game server is up on :$GAME_PORT"
  fi
}

start_mitm_optional() {
  [[ "$START_MITM" -eq 1 ]] || return 0
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"
  log "starting optional mitmproxy local capture"
  if [[ "${EUID}" -ne 0 ]] && command -v sudo >/dev/null 2>&1; then
    sudo -E env "PATH=$VENV_DIR/bin:$PATH" "HOME=$REAL_HOME" \
      "$VENV_DIR/bin/mitmdump" --mode local:launcher.exe,wine64-preloader,wine-preloader \
      -s "$SERVER_DIR/Redirect.py" --set confdir="$REAL_HOME/.mitmproxy" \
      >"$LOG_DIR/mitm.log" 2>&1 &
  else
    mitmdump --mode local:launcher.exe,wine64-preloader,wine-preloader \
      -s "$SERVER_DIR/Redirect.py" --set confdir="$REAL_HOME/.mitmproxy" \
      >"$LOG_DIR/mitm.log" 2>&1 &
  fi
}

verify_http() {
  log "verifying private server HTTP endpoints"
  python3 - <<PY
import json, sys, urllib.request
base = "http://127.0.0.1:${SERVER_HTTP_PORT}"
game_port = ${GAME_PORT}

def call(method, path, body=None, headers=None):
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    if body is not None and "Content-Type" not in (headers or {}):
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=5) as r:
        raw = r.read()
        return r.status, raw

status, raw = call("GET", "/")
assert status == 200 and raw == b"hello, World", (status, raw)
print(f"  OK GET / -> {status}")

status, raw = call("POST", "/dispatch/client_hot_update", b"{}")
j = json.loads(raw)
assert status == 200 and j.get("status") is True, j
print(f"  OK POST /dispatch/client_hot_update")

status, raw = call("POST", "/dispatch/region_info", b"{}")
j = json.loads(raw)
assert status == 200, j
assert j.get("gate_tcp_ip") == "127.0.0.1", j
assert int(j.get("gate_tcp_port")) == game_port, j
print(f"  OK POST /dispatch/region_info gate={j['gate_tcp_ip']}:{j['gate_tcp_port']}")

status, raw = call(
    "POST",
    "/api/login",
    json.dumps({"username": "e2e_test", "password": "local"}).encode(),
)
j = json.loads(raw)
assert status == 200 and j.get("success") is True, j
print(f"  OK POST /api/login")

status, raw = call(
    "POST",
    "/dispatch/region_info",
    b"{}",
    headers={"Host": "dsp-global-of.inutan.com", "Content-Type": "application/json"},
)
assert status == 200, raw
print("  OK Host: dsp-global-of.inutan.com")
print("  HTTP verification passed")
PY
}

launch_game() {
  need_cmd "$WINE"
  build_redir
  log "launching Wine client: $GAME_EXE"
  log "Wine prefix: $WINEPREFIX"
  log "LD_PRELOAD connect redirect: $REDIR_SO"
  cd "$GAME_DIR"
  # Wine ignores its hosts file for getaddrinfo; HttpDNS also returns public
  # dispatch/gate IPs. Hook connect() so those still land on local of-ps.
  export LD_PRELOAD="$REDIR_SO${LD_PRELOAD:+:$LD_PRELOAD}"
  # MelonLoader is version.dll next to the game. Wine's builtin copy hides it.
  case ";${WINEDLLOVERRIDES:-};" in
    *";version="*) ;;
    *) export WINEDLLOVERRIDES="${WINEDLLOVERRIDES:+$WINEDLLOVERRIDES;}version=n,b" ;;
  esac
  "$WINE" "$GAME_EXE"
}

main() {
  need_cmd "$WINE"
  need_cmd python3
  if [[ "$warn_root" -eq 1 ]]; then
    warn "running as root via sudo; using $REAL_USER home/Wine prefix: $WINEPREFIX"
    warn "prefer: ./launch.sh  (no sudo)"
  fi
  check_paths
  ensure_venv
  # shellcheck disable=SC1091
  source "$VENV_DIR/bin/activate"

  if [[ "$CHECK_ONLY" -eq 1 ]]; then
    log "wine: $("$WINE" --version 2>/dev/null || echo "$WINE")"
    log "python: $(python --version 2>&1)"
    log "log dir: $LOG_DIR"
    log "game: $GAME_EXE"
    log "check OK"
    exit 0
  fi

  patch_client
  start_server
  verify_http
  start_mitm_optional

  if [[ "$NO_GAME" -eq 1 ]]; then
    log "smoke test OK (server + patch + HTTP)"
    exit 0
  fi
  launch_game
}

main "$@"
