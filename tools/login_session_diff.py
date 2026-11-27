#!/usr/bin/env python3
"""Launch the game against local, then external, and diff the packets.

Each run lasts about five minutes so the client can reach the login screen.
The game is then killed and the other target is started. Client DNS/connect
lines and, for the local server, game packet names are written under
.of-session-diff/<label>/.

  python3 tools/login_session_diff.py --external 203.0.113.10
  python3 tools/login_session_diff.py --external 203.0.113.10 --wait 300
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import launcher_core as core  # noqa: E402

OUT = ROOT / ".of-session-diff"
DNS_RE = re.compile(r"DNS\s+(\S+)")
CONNECT_RE = re.compile(r"CONNECT\s+\S+:\d+\s+->\s+(\S+:\d+)")
HTTP_RE = re.compile(r"(GET|POST)\s+(\S+)")
UPDATE_RE = re.compile(r"update request\s+\S+\s+(\S+)")


def _kill_group(proc, log) -> None:
    if proc is None or proc.poll() is not None:
        return
    log(f"Stopping pid {proc.pid}")
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        proc.terminate()
    deadline = time.time() + 8
    while time.time() < deadline and proc.poll() is None:
        time.sleep(0.2)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()


def _stop_wine(prefix: Path, log) -> None:
    env = os.environ.copy()
    env["WINEPREFIX"] = str(prefix)
    core_subprocess = __import__("subprocess")
    core_subprocess.run(
        ["wineserver", "-k"],
        env=env,
        stdout=core_subprocess.DEVNULL,
        stderr=core_subprocess.DEVNULL,
        check=False,
    )
    log(f"wineserver -k ({prefix})")


def run_case(
    label: str,
    host: str,
    *,
    start_local: bool,
    wait_s: int,
    http_port: int,
    game_port: int,
) -> Path:
    case = OUT / label
    if case.exists():
        for child in case.iterdir():
            if child.is_file():
                child.unlink()
    case.mkdir(parents=True, exist_ok=True)
    log_path = case / "run.log"

    def log(msg: str) -> None:
        line = msg.rstrip()
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    log(f"=== {label} host={host} wait={wait_s}s ===")
    server = None
    game = None
    local_hop = False
    joined_tunnel = False
    patch_host = host
    prefix = Path.home() / ".wine"
    try:
        if start_local:
            probe = "127.0.0.1"
            if core.tunnel_saved_enabled():
                probe = str(core._import_tunnel().settings().get("listen_ip") or "10.66.0.1")
                log(
                    f"Game tunnel is on. Server listens on {probe}. "
                    "The game still dials 127.0.0.1 through the local hop."
                )
            server = core.start_server(
                advertise_ip=host if host != "127.0.0.1" else core.guess_lan_ip(),
                http_port=http_port,
                game_port=game_port,
                log=log,
                probe_host=probe,
                server_log=case / "server.log",
                extra_env={"OF_PACKET_TRACE_DIR": str(case)},
                headless=True,
            )
            if probe != "127.0.0.1":
                hop_cfg = core.write_hop_config(
                    case / "host_hop.json",
                    probe,
                    http_port,
                    game_port,
                )
                core.start_hop(hop_cfg, log=log)
                local_hop = True
                if not core.wait_port("127.0.0.1", http_port, "Game hop", 20, log=log):
                    raise RuntimeError("Game hop did not open 127.0.0.1")
        else:
            log(f"Local landing for {host}. The game dials 127.0.0.1.")
            core.start_game_relay(host, http_port, game_port, log=log)
            joined_tunnel = True
            patch_host = "127.0.0.1"
        core.patch_client(patch_host, http_port, log=log)
        core.build_redir(patch_host, http_port, game_port, log=log)
        game = core.launch_game(
            patch_host,
            http_port=http_port,
            game_port=game_port,
            log=log,
            redir_log_path=case / "connect.log",
        )
        log(f"Game running. Waiting {wait_s}s for the login screen.")
        time.sleep(wait_s)
    finally:
        _kill_group(game, log)
        _stop_wine(prefix, log)
        if joined_tunnel:
            core.stop_game_relay(log=log)
        elif local_hop:
            core.stop_hop(log=log)
        if server is not None:
            _kill_group(server, log)
            core.stop_server(http_port, game_port, log=log)
        log(f"=== {label} stopped ===")
    return case


def _add_file(counter: Counter, path: Path) -> None:
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        dns = DNS_RE.search(line)
        if dns:
            name = dns.group(1).split(":")[0]
            counter[f"dns {name}"] += 1
        conn = CONNECT_RE.search(line)
        if conn:
            counter[f"connect {conn.group(1)}"] += 1
        http = HTTP_RE.search(line)
        if http:
            counter[f"http {http.group(1)} {http.group(2).split('?')[0]}"] += 1
        update = UPDATE_RE.search(line)
        if update:
            counter[f"update {update.group(1)}"] += 1
        if line.startswith("{") and '"msg"' in line:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            msg = event.get("msg")
            direction = event.get("dir") or ""
            if msg:
                counter[f"game {direction} {msg}"] += 1


def collect(case: Path) -> Counter:
    counter: Counter = Counter()
    _add_file(counter, case / "connect.log")
    _add_file(counter, case / "server.log")
    if case.is_dir():
        for path in case.glob("packets_*.jsonl"):
            _add_file(counter, path)
    return counter


def write_diff(local: Counter, external: Counter, dest: Path) -> None:
    keys = sorted(set(local) | set(external))
    only_local = []
    only_external = []
    changed = []
    for key in keys:
        a = local.get(key, 0)
        b = external.get(key, 0)
        if a and not b:
            only_local.append(f"{a:4d}  {key}")
        elif b and not a:
            only_external.append(f"{b:4d}  {key}")
        elif a != b:
            changed.append(f"local {a:4d}  external {b:4d}  {key}")
    text = "\n".join(
        [
            "Only on local",
            *only_local,
            "",
            "Only on external",
            *only_external,
            "",
            "Different counts",
            *changed,
            "",
        ]
    )
    dest.write_text(text, encoding="utf-8")
    print(text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--external",
        default="10.8.0.1",
        help="Dedicated server address (default 10.8.0.1)",
    )
    parser.add_argument("--wait", type=int, default=300, help="Seconds to leave the game open")
    parser.add_argument("--http-port", type=int, default=21000)
    parser.add_argument("--game-port", type=int, default=11033)
    parser.add_argument(
        "--diff-only",
        action="store_true",
        help="Do not launch. Diff .of-session-diff/local and external.",
    )
    args = parser.parse_args()
    if not args.diff_only:
        run_case(
            "local",
            "127.0.0.1",
            start_local=True,
            wait_s=args.wait,
            http_port=args.http_port,
            game_port=args.game_port,
        )
        run_case(
            "external",
            args.external,
            start_local=False,
            wait_s=args.wait,
            http_port=args.http_port,
            game_port=args.game_port,
        )
    diff_path = OUT / "diff.txt"
    OUT.mkdir(parents=True, exist_ok=True)
    write_diff(collect(OUT / "local"), collect(OUT / "external"), diff_path)
    print(f"Diff: {diff_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
