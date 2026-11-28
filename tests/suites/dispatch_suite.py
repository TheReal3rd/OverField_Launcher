"""HTTP dispatch the client hits before the game socket opens."""

from __future__ import annotations

import json
import socket

from framework.harness import ServerProcess
from framework.report import Report


def run(report: Report, server: ServerProcess) -> None:
    print("dispatch", flush=True)
    login = _post(server.http_port, "/dispatch/get_login_url_list", b"{}")
    hot = _post(server.http_port, "/dispatch/client_hot_update", b"{}")
    region = _post(server.http_port, "/dispatch/region_info", b"{}")
    report.expect("login list responds", login is not None)
    report.expect("hot update responds", hot is not None)
    report.expect("region info responds", region is not None)
    if not login or not hot or not region:
        return
    url = login["data"][0]["login_url"]
    report.expect(
        "login list stays on this server",
        url.startswith(f"http://127.0.0.1:{server.http_port}/"),
        url,
    )
    report.expect(
        "hot update does not advertise an official cdn",
        hot["hotOssUrl"].startswith(f"http://127.0.0.1:{server.http_port}/")
        and "cloudfront" not in hot["hotOssUrl"]
        and "inutan.com" not in hot["hotOssUrl"],
        hot["hotOssUrl"],
    )
    report.expect(
        "region gate is the local game port",
        region["gate_tcp_ip"] == "127.0.0.1" and region["gate_tcp_port"] == server.game_port,
        str(region),
    )


def _post(port: int, path: str, payload: bytes):
    req = (
        f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode() + payload
    sock = socket.create_connection(("127.0.0.1", port), 8)
    sock.sendall(req)
    sock.settimeout(8)
    data = b""
    try:
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    except socket.timeout:
        pass
    sock.close()
    _, _, body = data.partition(b"\r\n\r\n")
    if not body:
        return None
    return json.loads(body)
