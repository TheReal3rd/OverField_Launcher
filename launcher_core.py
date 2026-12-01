#!/usr/bin/env python3
"""Shared launch helpers for the OverField GUI / scripts."""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent
SERVER_DIR = ROOT / "of-ps-main"
LAUNCHER_CONFIG = Path.home() / ".config" / "of-ps" / "launcher.json"
GAME_DIR = ROOT / "OverField"
GAME_EXE = GAME_DIR / "launcher.exe"
PATCHER = ROOT / "patch_client.py"
REDIR_SRC = ROOT / "redir_connect.c"
VENV_DIR = Path(os.environ.get("OF_VENV", str(SERVER_DIR / "venv")))
VENV_PYTHON = VENV_DIR / "bin" / "python"

LogFn = Callable[[str], None]


def load_launcher_settings() -> dict:
    """Last GUI settings. Missing or unreadable file returns an empty dict."""
    if not LAUNCHER_CONFIG.is_file():
        return {}
    try:
        data = json.loads(LAUNCHER_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_launcher_settings(data: dict) -> None:
    LAUNCHER_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER_CONFIG.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _default_log(msg: str) -> None:
    print(msg, flush=True)


def certificate_paths() -> list[Path]:
    """Files the launcher regenerates: relay pins, relay cert/key, login cert/key."""
    return [
        Path.home() / ".config" / "of-ps" / "relay-pins.json",
        SERVER_DIR / "data" / "relay" / "cert.pem",
        SERVER_DIR / "data" / "relay" / "key.pem",
        SERVER_DIR / "certs" / "login.crt",
        SERVER_DIR / "certs" / "login.key",
    ]


def clear_certificates(log: LogFn = _default_log) -> int:
    """Delete relay pins and the relay/login certs so they are regenerated.

    Returns how many files were removed.
    """
    removed = 0
    for path in certificate_paths():
        try:
            if path.is_file() or path.is_symlink():
                path.unlink()
                removed += 1
                log(f"Removed {path}")
        except OSError as exc:
            log(f"WARNING: could not remove {path}: {exc}")
    if removed:
        log(f"Cleared {removed} certificate file(s). They regenerate on next start.")
    else:
        log("No certificate files to clear.")
    return removed


def log_dir_for(user: Optional[str] = None) -> Path:
    user = user or os.environ.get("USER", "user")
    for d in (
        ROOT / ".of-launch-logs",
        Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp")) / f"of-launch-{user}",
        Path(f"/tmp/of-launch-{user}"),
    ):
        try:
            d.mkdir(parents=True, exist_ok=True)
            if os.access(d, os.W_OK):
                return d
        except OSError:
            continue
    return Path("/tmp")


def guess_lan_ip() -> str:
    """Best-effort primary LAN IPv4 (not loopback)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def wait_port(host: str, port: int, label: str, timeout: float = 60, log: LogFn = _default_log) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_open(host, port):
            log(f"{label} is up on {host}:{port}")
            return True
        time.sleep(0.4)
    log(f"ERROR: timed out waiting for {label} on {host}:{port}")
    return False


def redir_so_path() -> Path:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / f"of-launch-{os.environ.get('USER', 'user')}"
    runtime.mkdir(parents=True, exist_ok=True)
    return runtime / "redir_connect.so"


def build_redir(
    host: str = "127.0.0.1",
    http_port: int = 21000,
    game_port: int = 11033,
    log: LogFn = _default_log,
) -> Path:
    so = redir_so_path()
    # Always rebuild when host/ports change (stamp file).
    stamp = so.with_suffix(".stamp")
    key = f"{host}:{http_port}:{game_port}"
    if so.exists() and stamp.exists() and stamp.read_text(encoding="utf-8") == key:
        if so.stat().st_mtime >= REDIR_SRC.stat().st_mtime:
            return so
    log(f"Building connect redirect -> {host} ({so})")
    cmd = [
        "gcc",
        "-shared",
        "-fPIC",
        "-O2",
        f"-DOF_HTTP_PORT={http_port}",
        f"-DOF_GAME_PORT={game_port}",
        f'-DOF_REDIR_HOST="{host}"',
        "-o",
        str(so),
        str(REDIR_SRC),
        "-ldl",
    ]
    subprocess.check_call(cmd)
    stamp.write_text(key, encoding="utf-8")
    return so


def patch_client(
    host: str,
    http_port: int = 21000,
    wineprefix: Optional[Path] = None,
    log: LogFn = _default_log,
) -> None:
    wineprefix = wineprefix or Path.home() / ".wine"
    log(f"Patching client -> {host}:{http_port}")
    cmd = [
        sys_executable(),
        str(PATCHER),
        "--host",
        host,
        "--http-port",
        str(http_port),
        "--wineprefix",
        str(wineprefix),
    ]
    subprocess.check_call(cmd)


def sys_executable() -> str:
    return str(VENV_PYTHON) if VENV_PYTHON.exists() else "python3"


def stop_server(http_port: int = 21000, game_port: int = 11033, log: LogFn = _default_log) -> None:
    # SIGTERM first so of-ps can db.exit() / snapshot friends & profile to disk.
    patterns = [str(SERVER_DIR / "main.py")]
    for pat in patterns:
        subprocess.run(["pkill", "-TERM", "-f", pat], check=False)
    # Wait for graceful flush (IN_MEMORY backup can take a moment on large DBs).
    deadline = time.time() + 8.0
    while time.time() < deadline:
        still = False
        try:
            out = subprocess.check_output(
                ["ss", "-ltnp"], text=True, stderr=subprocess.DEVNULL
            )
            for line in out.splitlines():
                if f":{http_port}" in line or f":{game_port}" in line:
                    still = True
                    break
        except (subprocess.CalledProcessError, FileNotFoundError):
            break
        if not still:
            return
        time.sleep(0.3)
    # Force if still listening
    try:
        out = subprocess.check_output(
            ["ss", "-ltnp"], text=True, stderr=subprocess.DEVNULL
        )
        pids = set()
        for line in out.splitlines():
            if f":{http_port}" in line or f":{game_port}" in line:
                if "pid=" in line:
                    part = line.split("pid=")[1].split(",")[0].split(")")[0]
                    if part.isdigit():
                        pids.add(int(part))
        for pid in pids:
            log(f"Stopping pid {pid}")
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        if pids:
            time.sleep(1.5)
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
    except (subprocess.CalledProcessError, FileNotFoundError):
        pass


def start_server(
    advertise_ip: str = "127.0.0.1",
    http_port: int = 21000,
    game_port: int = 11033,
    log: LogFn = _default_log,
    probe_host: str = "127.0.0.1",
    server_log: Optional[Path] = None,
    extra_env: Optional[dict] = None,
    headless: bool = False,
) -> subprocess.Popen:
    stop_server(http_port, game_port, log=log)
    logs = log_dir_for()
    server_log = Path(server_log) if server_log else logs / "server.log"
    server_log.parent.mkdir(parents=True, exist_ok=True)
    log(f"Starting of-ps (advertise {advertise_ip}:{http_port}, game :{game_port})")
    log(f"Server log: {server_log}")

    env = os.environ.copy()
    env["OF_GATE_IP"] = advertise_ip
    env["OF_HTTP_PORT"] = str(http_port)
    env["OF_GAME_PORT"] = str(game_port)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HOME"] = str(Path.home())
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})

    py = sys_executable()
    cmd = [py, "main.py"]
    if headless:
        cmd.append("--no-panel")
    # Keep stdin open for prompt_toolkit. --no-panel avoids tkinter on a headless host.
    log_fh = open(server_log, "w")
    proc = subprocess.Popen(
        cmd,
        cwd=str(SERVER_DIR),
        env=env,
        stdin=subprocess.PIPE,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    if not wait_port(probe_host, http_port, "HTTP", 90, log=log):
        _stop_process_group(proc)
        log_fh.close()
        tail = _log_tail(server_log)
        detail = f"\n{tail}" if tail else ""
        raise RuntimeError(
            f"Private server failed to start (HTTP probe {probe_host}:{http_port}){detail}"
        )
    wait_port(probe_host, game_port, "Game TCP", 30, log=log)
    return proc


def _stop_process_group(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        proc.terminate()
    deadline = time.time() + 5
    while time.time() < deadline and proc.poll() is None:
        time.sleep(0.2)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()


def _log_tail(path: Path, lines: int = 12) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    interesting = [
        line
        for line in text
        if "ERROR" in line or "Error" in line or "Traceback" in line or "SystemExit" in line or "started" in line
    ]
    picked = interesting[-lines:] or text[-lines:]
    return "\n".join(picked)


def verify_remote(host: str, http_port: int = 21000, log: LogFn = _default_log) -> bool:
    log(f"Checking remote dispatch at {host}:{http_port} …")
    if not port_open(host, http_port, timeout=2.0):
        log(f"WARNING: cannot connect to {host}:{http_port}")
        return False
    try:
        import urllib.request

        req = urllib.request.Request(
            f"http://{host}:{http_port}/dispatch/region_info",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            body = r.read()[:200]
            log(f"Remote OK ({r.status}): {body!r}")
            return True
    except Exception as exc:
        log(f"WARNING: region_info failed: {exc}")
        return False


def launch_game(
    host: str,
    http_port: int = 21000,
    game_port: int = 11033,
    wine: str = "wine",
    wineprefix: Optional[Path] = None,
    log: LogFn = _default_log,
    redir_log_path: Optional[Path] = None,
) -> subprocess.Popen:
    wineprefix = wineprefix or Path.home() / ".wine"
    if not GAME_EXE.exists():
        raise FileNotFoundError(f"missing game exe: {GAME_EXE}")
    so = build_redir(host, http_port, game_port, log=log)
    env = os.environ.copy()
    env["WINEPREFIX"] = str(wineprefix)
    env["WINEDLLOVERRIDES"] = wine_dll_overrides(env.get("WINEDLLOVERRIDES", ""))
    env["LD_PRELOAD"] = str(so) + (":" + env["LD_PRELOAD"] if env.get("LD_PRELOAD") else "")
    log(f"Launching Wine: {GAME_EXE}")
    log(f"LD_PRELOAD={so} -> {host}")
    redir_log = Path(redir_log_path) if redir_log_path else log_dir_for() / "of-redir-connect.log"
    redir_log.parent.mkdir(parents=True, exist_ok=True)
    env["OF_REDIR_LOG"] = "1"
    env["OF_REDIR_LOG_PATH"] = str(redir_log)
    log(f"Connect log: {redir_log}")
    import content_delivery

    content_delivery.deliver(
        f"http://{host}:{http_port}",
        GAME_DIR,
        log,
    )
    return subprocess.Popen(
        [wine, str(GAME_EXE)],
        cwd=str(GAME_DIR),
        env=env,
        start_new_session=True,
    )


def wine_dll_overrides(existing: str = "") -> str:
    """Load the game's version.dll instead of Wine's builtin one.

    MelonLoader installs itself as version.dll beside the executable. Wine
    prefers its builtin version.dll, so the loader never starts.
    """
    parts = [part for part in existing.split(";") if part and not part.startswith("version=")]
    parts.append("version=n,b")
    return ";".join(parts)


def which_wine() -> str:
    return shutil.which("wine") or "wine"


def mp_wineprefix_root() -> Path:
    return Path.home() / ".wine-of-mp"


def mp_wineprefix(slot: int) -> Path:
    """Isolated Wine prefix for local multiplayer client N (1-based)."""
    if slot < 1:
        raise ValueError("slot must be >= 1")
    return mp_wineprefix_root() / f"client{slot}"


def ensure_wineprefix(
    prefix: Path,
    wine: str = "wine",
    log: LogFn = _default_log,
) -> Path:
    """Create a minimal Wine prefix if missing (for a second local client)."""
    prefix = Path(prefix)
    system_reg = prefix / "system.reg"
    if system_reg.exists():
        return prefix
    log(f"Creating Wine prefix {prefix} (first run can take ~1 min)…")
    prefix.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["WINEPREFIX"] = str(prefix)
    env["WINEDLLOVERRIDES"] = "mscoree,mshtml="
    env["DISPLAY"] = env.get("DISPLAY") or ":0"
    try:
        subprocess.run(
            [wine, "wineboot", "--init"],
            env=env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
        )
    except subprocess.TimeoutExpired:
        log(f"WARNING: wineboot timed out for {prefix}; continuing anyway")
    if not system_reg.exists():
        # Soft-fail: hosts file can still be written; Wine may finish on first launch.
        log(f"WARNING: {system_reg} not ready yet — first game launch may finish setup")
    return prefix


def prepare_mp_client_prefix(
    slot: int,
    host: str = "127.0.0.1",
    http_port: int = 21000,
    wine: Optional[str] = None,
    log: LogFn = _default_log,
) -> Path:
    """Ensure Wine prefix + hosts redirect for multiplayer client slot."""
    wine = wine or which_wine()
    prefix = ensure_wineprefix(mp_wineprefix(slot), wine=wine, log=log)
    # Patch only Wine hosts for this prefix (game binaries are shared).
    from patch_client import WINE_DOMAINS, write_wine_hosts

    write_wine_hosts(prefix, WINE_DOMAINS, ip=host)
    log(f"MP client {slot} prefix ready: {prefix}")
    return prefix


def launch_mp_game(
    slot: int,
    host: str = "127.0.0.1",
    http_port: int = 21000,
    game_port: int = 11033,
    wine: Optional[str] = None,
    log: LogFn = _default_log,
) -> subprocess.Popen:
    """Launch one local multiplayer Wine client in its own prefix."""
    wine = wine or which_wine()
    prefix = prepare_mp_client_prefix(
        slot, host=host, http_port=http_port, wine=wine, log=log
    )
    return launch_game(
        host=host,
        http_port=http_port,
        game_port=game_port,
        wine=wine,
        wineprefix=prefix,
        log=log,
    )


# --- Game-only tunnel (WireGuard split + localhost hop) ---------------------

_hop_proc: Optional[subprocess.Popen] = None
_relay_proc: Optional[subprocess.Popen] = None
_wg_conf_started: Optional[Path] = None
_server_wg_suspended: Optional[Path] = None


def _import_tunnel():
    if str(SERVER_DIR) not in sys.path:
        sys.path.insert(0, str(SERVER_DIR))
    from utils import game_tunnel

    return game_tunnel


def tunnel_saved_enabled() -> bool:
    try:
        return bool(_import_tunnel().enabled())
    except Exception:
        return False


def _wg_quick_bin() -> str:
    for cand in ("/usr/bin/wg-quick", "/usr/local/bin/wg-quick"):
        if Path(cand).is_file():
            return cand
    found = shutil.which("wg-quick")
    if not found:
        raise RuntimeError(
            "wireguard-tools is not installed (wg-quick missing). "
            "The game tunnel cannot start."
        )
    return found


def _iface_up(conf: Path) -> bool:
    name = conf.stem
    try:
        out = subprocess.run(
            ["ip", "link", "show", name],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return False
    return out.returncode == 0


def wg_quick(action: str, conf: Path, log: LogFn = _default_log) -> None:
    """Bring a split-tunnel config up or down. Does not change the default route."""
    conf = Path(conf)
    if action == "up" and _iface_up(conf):
        log(f"Tunnel interface {conf.stem} is already up.")
        return
    if action == "down" and not _iface_up(conf):
        return
    bin_path = _wg_quick_bin()
    cmd = [bin_path, action, str(conf)]
    log(f"wg-quick {action} {conf.name} (game address only)")
    if os.geteuid() == 0:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    else:
        proc = subprocess.run(
            ["sudo", "-n", *cmd], capture_output=True, text=True, check=False
        )
        if proc.returncode != 0 and shutil.which("pkexec"):
            log("Asking for permission to change the game tunnel interface.")
            proc = subprocess.run(
                ["pkexec", *cmd], capture_output=True, text=True, check=False
            )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"wg-quick {action} failed for {conf.name}. {detail}".strip()
        )
    global _wg_conf_started
    if action == "up":
        _wg_conf_started = conf
    elif _wg_conf_started == conf:
        _wg_conf_started = None


def prepare_host_tunnel(endpoint: str, log: LogFn = _default_log) -> str:
    """Enable the server tunnel and bring up wg0. Returns the listen address."""
    tunnel = _import_tunnel()
    endpoint = str(endpoint or "").strip()
    if not endpoint or endpoint.startswith("127."):
        raise RuntimeError(
            "Game tunnel needs a public address in Advertise IP, not 127.0.0.1."
        )
    tunnel.set_endpoint(endpoint)
    tunnel.init_server()
    tunnel.set_enabled(True)
    listen = str(tunnel.settings().get("listen_ip") or "10.66.0.1")
    wg_quick("up", tunnel.SERVER_CONF_PATH, log=log)
    log(f"Game tunnel on. Server listens on {listen}. Players dial 127.0.0.1.")
    return listen


def disable_host_tunnel(log: LogFn = _default_log) -> None:
    try:
        tunnel = _import_tunnel()
        if tunnel.enabled():
            tunnel.set_enabled(False)
            log("Game tunnel off. Server will listen on all interfaces.")
    except Exception as exc:
        log(f"WARNING: could not turn the tunnel flag off: {exc}")


def write_hop_config(
    path: Path,
    target_ip: str,
    http_port: int,
    game_port: int,
    enabled: bool = True,
) -> Path:
    import json

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "enabled": enabled,
                "listen_ip": "127.0.0.1",
                "http_port": int(http_port),
                "game_port": int(game_port),
                "target_ip": target_ip,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def start_hop(config: Path, log: LogFn = _default_log) -> subprocess.Popen:
    """Forward only 127.0.0.1 game ports. Other programs are unchanged."""
    global _hop_proc
    stop_hop(log=log)
    config = Path(config)
    py = sys_executable()
    hop_py = SERVER_DIR / "tools" / "game_tunnel_hop.py"
    logs = log_dir_for()
    hop_log = logs / "hop.log"
    log(f"Starting game hop ({config})")
    proc = subprocess.Popen(
        [py, str(hop_py), "--config", str(config), "--on"],
        cwd=str(config.parent),
        stdout=open(hop_log, "w"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _hop_proc = proc
    return proc


def start_game_relay(
    host: str,
    http_port: int = 21000,
    game_port: int = 11033,
    relay_port: int = 21011,
    log: LogFn = _default_log,
) -> subprocess.Popen:
    """Land the game on 127.0.0.1 and encrypt the path to the real server."""
    global _relay_proc
    stop_game_relay(log=log)
    host = str(host or "").strip()
    if not host:
        raise RuntimeError("Enter the dedicated server address.")
    py = sys_executable()
    hop_py = ROOT / "tools" / "game_relay_hop.py"
    if not hop_py.is_file():
        hop_py = SERVER_DIR / "tools" / "game_relay_hop.py"
    logs = log_dir_for()
    hop_log = logs / "relay-hop.log"
    log(f"Checking encrypted landing at {host}:{relay_port}")
    probe = subprocess.run(
        [py, str(hop_py), "--host", host, "--relay-port", str(relay_port), "--probe"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout or "").strip()
        raise RuntimeError(
            f"The server at {host}:{relay_port} did not accept the encrypted landing. "
            "Update that server and open TCP 21011. "
            + detail
        )
    log(f"Starting local landing -> {host}:{relay_port}")
    proc = subprocess.Popen(
        [
            py,
            str(hop_py),
            "--host",
            host,
            "--relay-port",
            str(relay_port),
            "--http-port",
            str(http_port),
            "--game-port",
            str(game_port),
        ],
        stdout=open(hop_log, "w"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _relay_proc = proc
    if not wait_port("127.0.0.1", http_port, "Local landing", 15, log=log):
        stop_game_relay(log=log)
        raise RuntimeError("Local landing did not open 127.0.0.1")
    log("Game uses 127.0.0.1. This PC encrypts the link to the server.")
    return proc


def stop_game_relay(log: LogFn = _default_log) -> None:
    global _relay_proc
    proc = _relay_proc
    _relay_proc = None
    if proc is None or proc.poll() is not None:
        return
    log("Stopping local landing.")
    _stop_process_group(proc)


def stop_hop(log: LogFn = _default_log) -> None:
    global _hop_proc
    proc = _hop_proc
    _hop_proc = None
    if proc is None or proc.poll() is not None:
        return
    log("Stopping game hop.")
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass


def _iface_for_address(ip: str) -> str:
    try:
        out = subprocess.run(
            ["ip", "-o", "addr", "show"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return ""
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "inet" and parts[3].split("/")[0] == ip:
            return parts[1]
    return ""


def _address_is_this_pc(host: str) -> bool:
    import socket

    try:
        ip = socket.gethostbyname(host)
    except OSError:
        return False
    try:
        return bool(_import_tunnel()._address_is_local(ip))
    except Exception:
        return False


def suspend_conflicting_tunnel(target_ip: str, client_conf: Path, log: LogFn = _default_log) -> None:
    """Move this PC off the dedicated server’s tunnel address.

    A local wg0 on 10.66.0.1 keeps packets on this machine. Joining the
    dedicated server needs that address to leave through the client tunnel.
    """
    global _server_wg_suspended
    iface = _iface_for_address(target_ip)
    if not iface or iface == Path(client_conf).stem:
        return
    conf = SERVER_DIR / "data" / "tunnel" / f"{iface}.conf"
    if not conf.is_file():
        raise RuntimeError(
            f"{target_ip} is already on {iface} on this PC. "
            "Stop that interface before joining the dedicated server."
        )
    log(f"{target_ip} is this PC ({iface}). Stopping it so {target_ip} can reach the dedicated server.")
    wg_quick("down", conf, log=log)
    _server_wg_suspended = conf


def stop_game_tunnel(log: LogFn = _default_log) -> None:
    """Stop the hop and the WireGuard interface this launcher brought up."""
    global _server_wg_suspended
    stop_hop(log=log)
    conf = _wg_conf_started
    if conf is not None:
        try:
            wg_quick("down", conf, log=log)
        except Exception as exc:
            log(f"WARNING: could not bring the tunnel down: {exc}")
    suspended = _server_wg_suspended
    _server_wg_suspended = None
    if suspended is not None:
        try:
            wg_quick("up", suspended, log=log)
            log(f"Restored local tunnel {suspended.name}.")
        except Exception as exc:
            log(f"WARNING: could not restore {suspended.name}: {exc}")


def create_player_pack(name: str, endpoint: str, log: LogFn = _default_log) -> Path:
    tunnel = _import_tunnel()
    tunnel.set_endpoint(endpoint)
    tunnel.init_server()
    try:
        folder = tunnel.add_player(name)
    except ValueError:
        folder = tunnel.export_player(name)
        log(f"Player '{name}' already exists. Rewrote the pack.")
    else:
        log(f"Created player pack for {name}.")
    log(f"Give this folder to that player: {folder}")
    return folder


def fetch_tunnel_on_join(
    host: str,
    http_port: int,
    game_port: int,
    log: LogFn = _default_log,
) -> None:
    """Ask the server for a tunnel. The private key is created on this PC and stays here."""
    import json
    import urllib.error
    import urllib.request

    host = str(host or "").strip()
    if not host:
        raise RuntimeError("Enter the dedicated server address.")
    tunnel = _import_tunnel()
    state_dir = Path.home() / ".config" / "of-ps"
    state_dir.mkdir(parents=True, exist_ok=True)
    key_path = state_dir / "tunnel-key.json"
    private = public = ""
    if key_path.is_file():
        try:
            saved = json.loads(key_path.read_text(encoding="utf-8"))
            private = str(saved.get("private_key") or "")
            public = str(saved.get("public_key") or "")
        except (OSError, ValueError):
            private = public = ""
    if not private or not public:
        private, public = tunnel.wg_keypair()
        key_path.write_text(
            json.dumps({"private_key": private, "public_key": public}, indent=2) + "\n",
            encoding="utf-8",
        )
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    url = f"http://{host}:{tunnel.ENROLL_PORT}/api/tunnel/enroll"
    log(f"Fetching a game tunnel from {host}:{tunnel.ENROLL_PORT}")
    req = urllib.request.Request(
        url,
        data=json.dumps({"public_key": public}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            info = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = str(payload.get("error") or "")
        except Exception:
            detail = ""
        raise RuntimeError(detail or f"Tunnel request failed ({exc.code})") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not fetch a game tunnel from {host}:{tunnel.ENROLL_PORT}. "
            "The host tunnel must be on and that port must be open."
        ) from exc
    if not info.get("ok"):
        raise RuntimeError(str(info.get("error") or "The server refused the tunnel request"))
    advertised = str(info.get("endpoint") or "").strip()
    if advertised and advertised != host and _address_is_this_pc(advertised):
        log(f"Server told this PC to dial {advertised}, which is this PC. Using {host} instead.")
        info["endpoint"] = host
    folder = state_dir / "tunnel-client"
    folder.mkdir(parents=True, exist_ok=True)
    conf = tunnel.client_conf_for_enrollment(private, info)
    (folder / "wg.conf").write_text(conf, encoding="utf-8")
    try:
        os.chmod(folder / "wg.conf", 0o600)
    except OSError:
        pass
    target = str(info.get("server_tunnel_ip") or "")
    write_hop_config(folder / "client_tunnel.json", target, http_port, game_port)
    log("Game tunnel is ready on this PC. Other programs are unchanged.")
    prepare_join_tunnel(folder, http_port, game_port, log=log)


def prepare_join_tunnel(
    pack_dir: Path,
    http_port: int,
    game_port: int,
    log: LogFn = _default_log,
) -> None:
    pack_dir = Path(pack_dir)
    conf = pack_dir / "wg.conf"
    hop_cfg = pack_dir / "client_tunnel.json"
    if not conf.is_file() or not hop_cfg.is_file():
        raise RuntimeError(
            f"{pack_dir} needs wg.conf and client_tunnel.json from the host."
        )
    import json

    data = json.loads(hop_cfg.read_text(encoding="utf-8"))
    target = str(data.get("target_ip") or "").strip()
    if not target:
        raise RuntimeError("client_tunnel.json has no target_ip")
    write_hop_config(hop_cfg, target, http_port, game_port, enabled=True)
    suspend_conflicting_tunnel(target, conf, log=log)
    # Reload so a new Endpoint replaces an interface that is already up.
    wg_quick("down", conf, log=log)
    wg_quick("up", conf, log=log)
    start_hop(hop_cfg, log=log)
    if not wait_port("127.0.0.1", http_port, "Game hop", 20, log=log):
        raise RuntimeError("Game hop did not open 127.0.0.1. Is the host tunnel up?")
