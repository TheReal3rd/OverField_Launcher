#!/usr/bin/env python3
"""Simulate the game's update network and report what misses the private server.

Domain lookups for inutan.com / volces.com must land on 127.0.0.1. A direct
IP connection must not be rewritten. Embedded official addresses in the client
are reported as leaks because no domain lookup happens for them.

Does not contact the public internet.
"""
from __future__ import annotations

import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "OverField" / "launcher_Data"
META = CLIENT / "il2cpp_data" / "Metadata" / "global-metadata.dat"
UNITY = CLIENT / "data.unity3d"
HOOK_SRC = ROOT / "redir_connect.c"
PROBE = Path(__file__).with_name("net_leak_probe.py")
REDIRECT_PY = ROOT / "of-ps-main" / "Redirect.py"
PORT = 21991

OFFICIAL_SUFFIXES = ("inutan.com", "volces.com", "volcengineapi.com")
UPDATE_HOSTS = (
    "cdn-of-global.inutan.com",
    "cdn-of.inutan.com",
    "cdn-of.tos-cn-shanghai.volces.com",
    "dsp-global-of.inutan.com",
    "tos-cn-shanghai.volces.com",
)
CONTROL_HOST = "example.com"


def _hosts_in(blob: bytes) -> set[str]:
    found = set(
        m.group(0).decode("ascii")
        for m in re.finditer(
            rb"[a-zA-Z0-9.-]+\.(?:inutan\.com|volces\.com|volcengineapi\.com)",
            blob,
        )
    )
    return found


def _embedded_ips(blob: bytes) -> list[str]:
    """IPv4 strings that are not glued onto a longer number."""
    out = []
    for match in re.finditer(rb"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])", blob):
        ip = match.group(0).decode("ascii")
        try:
            socket.inet_aton(ip)
        except OSError:
            continue
        if ip.startswith("127.") or ip.startswith("192.168.") or ip.startswith("10."):
            continue
        out.append(ip)
    return out


def _listen(hits: list[str], stop: threading.Event) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", PORT))
    server.listen(32)
    server.settimeout(0.2)
    while not stop.is_set():
        try:
            client, _addr = server.accept()
        except socket.timeout:
            continue
        client.settimeout(0.3)
        data = b""
        try:
            while b"\r\n\r\n" not in data:
                chunk = client.recv(4096)
                if not chunk:
                    break
                data += chunk
        except OSError:
            pass
        hits.append(data.decode("latin1", errors="replace"))
        try:
            client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
        except OSError:
            pass
        client.close()
    server.close()


def _probe(so: Path, host: str) -> str:
    env = {
        "LD_PRELOAD": str(so),
        "OF_REDIR_HOST": "127.0.0.1",
        "OF_REDIR_LOG": "0",
        "PATH": "/usr/bin:/bin",
    }
    proc = subprocess.run(
        [sys.executable, str(PROBE), host, "80"],
        env=env,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )
    return (proc.stdout or "") + (proc.stderr or "")


def _redirect_pattern() -> str:
    text = REDIRECT_PY.read_text(encoding="utf-8")
    match = re.search(r'return r"(.*)"', text)
    return match.group(1) if match else ""


def main() -> int:
    so = Path("/tmp/of-net-leak-redir.so")
    subprocess.check_call(
        [
            "gcc",
            "-shared",
            "-fPIC",
            "-O2",
            f"-DOF_HTTP_PORT={PORT}",
            "-DOF_GAME_PORT=11033",
            '-DOF_REDIR_HOST="127.0.0.1"',
            "-o",
            str(so),
            str(HOOK_SRC),
            "-ldl",
        ]
    )
    hits: list[str] = []
    stop = threading.Event()
    thread = threading.Thread(target=_listen, args=(hits, stop), daemon=True)
    thread.start()

    meta = META.read_bytes() if META.is_file() else b""
    unity = UNITY.read_bytes() if UNITY.is_file() else b""
    names = set(UPDATE_HOSTS)
    names |= _hosts_in(meta)
    names |= _hosts_in(unity)
    leaks: list[str] = []
    ok: list[str] = []

    for host in sorted(names):
        official = host.endswith(OFFICIAL_SUFFIXES)
        output = _probe(so, host)
        landed = any(f"Host: {host}" in hit for hit in hits)
        if official and "CONNECTED" in output and landed:
            ok.append(host)
        elif official:
            leaks.append(f"{host} did not reach the private server\n{output.strip()}")
        elif "CONNECTED" in output:
            leaks.append(f"{host} was redirected but is not an official game domain")

    control = _probe(so, CONTROL_HOST)
    if "LEAK_NOT_REDIRECTED" not in control and "RESOLVE_FAIL" not in control:
        if "CONNECTED" in control:
            leaks.append(f"{CONTROL_HOST} was redirected; only official domains should be")

    pattern = _redirect_pattern()
    for host in ("cdn-of.inutan.com", "cdn-of-global.inutan.com"):
        if pattern and not re.fullmatch(pattern, host):
            leaks.append(f"mitm redirect pattern does not match {host}")

    ips = []
    if unity:
        ips.extend(_embedded_ips(unity))
    for ip in sorted(set(ips)):
        if ip.startswith("14.103.") or ip.startswith("8.134."):
            leaks.append(f"client embeds official IP {ip}; a domain redirect never sees it")

    stop.set()
    thread.join(timeout=1)

    print("Reached the private server:")
    for host in ok:
        print(f"  {host}")
    print("Leaks:")
    if not leaks:
        print("  none")
    for item in leaks:
        print(f"  {item}")
    text = "ok:\n" + "\n".join(ok) + "\n\nleaks:\n" + ("\n".join(leaks) or "none") + "\n"
    report = Path("/tmp/of-net-leak-report.txt")
    try:
        preferred = ROOT / ".of-launch-logs" / "net-leak-report.txt"
        preferred.parent.mkdir(parents=True, exist_ok=True)
        preferred.write_text(text, encoding="utf-8")
        report = preferred
    except OSError:
        report.write_text(text, encoding="utf-8")
    print(f"Report: {report}")
    return 1 if leaks else 0


if __name__ == "__main__":
    raise SystemExit(main())
