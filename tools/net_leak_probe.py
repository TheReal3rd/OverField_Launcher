#!/usr/bin/env python3
"""One simulated client lookup. Run under the redir LD_PRELOAD."""
from __future__ import annotations

import socket
import sys


def main() -> None:
    host = sys.argv[1]
    port = int(sys.argv[2])
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        print(f"RESOLVE_FAIL {host} {exc}")
        return
    ip, resolved_port = infos[0][4][0], infos[0][4][1]
    print(f"RESOLVED {host} {ip} {resolved_port}")
    if ip != "127.0.0.1":
        print("LEAK_NOT_REDIRECTED")
        return
    try:
        sock = socket.create_connection((ip, resolved_port), timeout=1)
    except OSError as exc:
        print(f"CONNECT_FAIL {exc}")
        return
    sock.sendall(
        f"GET /Packages/ForceUpdateConfig.json HTTP/1.1\r\nHost: {host}\r\n\r\n".encode()
    )
    sock.close()
    print("CONNECTED")


if __name__ == "__main__":
    main()
