#!/usr/bin/env python3
"""Local landing for the game.

Listens on 127.0.0.1 and carries those connections to the real server inside
TLS. Other programs are unchanged. The server certificate is pinned on first
use in ~/.config/of-ps/relay-pins.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import select
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

PIN_PATH = Path.home() / ".config" / "of-ps" / "relay-pins.json"
PHOTO_CACHE = Path.home() / ".config" / "of-ps" / "photo-cache"
SNIFF_PATH = Path("/tmp/of-hop-session/client-packets.jsonl")
_CACHE_LIMIT = 32 * 1024 * 1024
_sniff_lock = threading.Lock()
_conn_seq = 0


def _sniff_write(record: dict) -> None:
    record["t"] = time.time()
    try:
        SNIFF_PATH.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, separators=(",", ":")) + "\n"
        with _sniff_lock:
            with SNIFF_PATH.open("a", encoding="utf-8") as handle:
                handle.write(line)
    except OSError:
        pass


def _varint(buf: bytes | bytearray, index: int) -> tuple[int | None, int]:
    value = 0
    shift = 0
    while index < len(buf) and shift <= 63:
        byte = buf[index]
        index += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, index
        shift += 7
    return None, index


def _head_fields(data: bytes) -> dict[int, int]:
    fields: dict[int, int] = {}
    index = 0
    while index < len(data):
        key, index = _varint(data, index)
        if key is None:
            break
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, index = _varint(data, index)
            if value is None:
                break
            fields[field] = value
        elif wire == 2:
            length, index = _varint(data, index)
            if length is None:
                break
            index += length
        elif wire == 5:
            index += 4
        elif wire == 1:
            index += 8
        else:
            break
    return fields


class _FrameLog:
    """Record game frames as they pass the landing. Bytes are not changed."""

    def __init__(self, conn: int, direction: str) -> None:
        self.conn = conn
        self.direction = direction
        self.buf = bytearray()
        self.n = 0

    def feed(self, chunk: bytes) -> None:
        self.buf += chunk
        while len(self.buf) >= 2:
            head_len = int.from_bytes(self.buf[:2], "big")
            if head_len == 0 or head_len > 8192:
                del self.buf[0]
                continue
            if len(self.buf) < 2 + head_len:
                return
            fields = _head_fields(bytes(self.buf[2 : 2 + head_len]))
            body_len = int(fields.get(4, 0))
            if body_len > 8 * 1024 * 1024:
                del self.buf[0]
                continue
            total = 2 + head_len + body_len
            if len(self.buf) < total:
                return
            self.n += 1
            _sniff_write(
                {
                    "kind": "game",
                    "conn": self.conn,
                    "dir": self.direction,
                    "n": self.n,
                    "msg": int(fields.get(2, 0)),
                    "seq": int(fields.get(6, 0)),
                    "packet": int(fields.get(1, 0)),
                    "flag": int(fields.get(3, 0)),
                    "body": body_len,
                }
            )
            del self.buf[:total]


def _tls_call(tls: ssl.SSLSocket, ssl_lock: threading.Lock, send: bytes | None):
    """One SSL read or write. The lock is not held while waiting for the socket.

    OpenSSL forbids a read and a write on the same SSL object at the same time.
    The external landing was doing both, and only that path duplicated game
    packets until the client gave up.
    """
    while True:
        try:
            with ssl_lock:
                if send is None:
                    return tls.recv(65536)
                return tls.send(send)
        except ssl.SSLWantReadError:
            select.select([tls], [], [], 1.0)
        except ssl.SSLWantWriteError:
            select.select([], [tls], [], 1.0)


def _tls_sendall(tls: ssl.SSLSocket, chunk: bytes, ssl_lock: threading.Lock) -> None:
    view = memoryview(chunk)
    while len(view):
        sent = _tls_call(tls, ssl_lock, bytes(view))
        if not sent:
            raise ConnectionError("tls send closed")
        view = view[sent:]


def _pipe(src: socket.socket, dst: socket.socket, state: dict, tap=None) -> None:
    """Copy one direction. A finished direction only half-closes the write side.

    Shutting both sockets down as soon as one direction saw EOF was cutting off
    the login replies still in flight, so the client opened another game
    connection and replayed the tutorial sync.
    """
    try:
        while True:
            chunk = src.recv(65536)
            if not chunk:
                break
            if tap is not None:
                tap.feed(chunk)
            dst.sendall(chunk)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        with state["lock"]:
            state["done"] += 1
            last = state["done"] >= 2
        if last:
            for sock in state["socks"]:
                try:
                    sock.close()
                except OSError:
                    pass


def _pipe_tls(
    src: socket.socket,
    dst: socket.socket,
    state: dict,
    tap,
    src_is_tls: bool,
) -> None:
    """Copy one game direction without overlapping SSL reads and writes."""
    tls: ssl.SSLSocket = state["tls"]
    ssl_lock: threading.Lock = state["ssl_lock"]
    try:
        while True:
            if src_is_tls:
                chunk = _tls_call(tls, ssl_lock, None)
            else:
                chunk = src.recv(65536)
            if not chunk:
                break
            if tap is not None:
                tap.feed(chunk)
            if src_is_tls:
                dst.sendall(chunk)
            else:
                _tls_sendall(tls, chunk, ssl_lock)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        with state["lock"]:
            state["done"] += 1
            last = state["done"] >= 2
        if last:
            for sock in state["socks"]:
                try:
                    sock.close()
                except OSError:
                    pass


def _pins() -> dict:
    if not PIN_PATH.is_file():
        return {}
    try:
        data = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _check_pin(host: str, port: int, der: bytes) -> None:
    digest = hashlib.sha256(der).hexdigest()
    key = f"{host}:{port}"
    pins = _pins()
    saved = str(pins.get(key) or "")
    if not saved:
        pins[key] = digest
        PIN_PATH.parent.mkdir(parents=True, exist_ok=True)
        PIN_PATH.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
        print(f"Pinned {key} {digest}", flush=True)
        return
    if saved != digest:
        raise ssl.SSLError(f"Certificate for {key} changed. Refusing the connection.")


def _dial(host: str, port: int, role: bytes) -> ssl.SSLSocket:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    raw = socket.create_connection((host, port), timeout=8)
    tls = ctx.wrap_socket(raw)
    der = tls.getpeercert(binary_form=True)
    if not der:
        tls.close()
        raise ssl.SSLError(f"No certificate from {host}:{port}")
    _check_pin(host, port, der)
    tls.settimeout(None)
    tls.sendall(role)
    return tls


def probe(host: str, port: int) -> None:
    tls = _dial(host, port, b"P")
    try:
        tls.settimeout(8)
        reply = tls.recv(2)
    finally:
        tls.close()
    if reply != b"OK":
        raise SystemExit(f"{host}:{port} did not answer the encrypted landing")


def _is_photo_path(path: str) -> bool:
    clean = path.split("?", 1)[0]
    return clean.startswith("/cn_prod_main/")


def _cache_path(host: str, url_path: str) -> Path | None:
    clean = url_path.split("?", 1)[0]
    if not _is_photo_path(clean) or ".." in Path(clean).parts:
        return None
    return PHOTO_CACHE / host / clean.lstrip("/")


def _cache_read(host: str, url_path: str) -> tuple[bytes, str] | None:
    path = _cache_path(host, url_path)
    if path is None or not path.is_file():
        return None
    kind = "application/octet-stream"
    note = path.with_suffix(path.suffix + ".type")
    if note.is_file():
        kind = note.read_text(encoding="utf-8").strip() or kind
    return path.read_bytes(), kind


def _cache_write(host: str, url_path: str, body: bytes, kind: str) -> None:
    path = _cache_path(host, url_path)
    if path is None or len(body) > _CACHE_LIMIT:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    path.with_suffix(path.suffix + ".type").write_text(kind or "application/octet-stream", encoding="utf-8")


def _http_bytes(status: int, kind: str, body: bytes, head_only: bool) -> bytes:
    head = (
        f"HTTP/1.1 {status} OK\r\n"
        f"Content-Type: {kind}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Cache-Control: public, max-age=86400\r\n"
        "Connection: keep-alive\r\n"
        "\r\n"
    ).encode()
    if head_only:
        return head
    return head + body


def _read_exact(sock: socket.socket, need: int, first: bytes = b"") -> bytes:
    buf = bytearray(first)
    while len(buf) < need:
        chunk = sock.recv(min(65536, need - len(buf)))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def _header_block(sock: socket.socket) -> tuple[str, dict[str, str], bytes] | None:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(8192)
        if not chunk:
            return None
        buf += chunk
        if len(buf) > 1024 * 1024:
            return None
    head, rest = buf.split(b"\r\n\r\n", 1)
    text = head.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    return lines[0], headers, rest


def _read_chunked(sock: socket.socket, rest: bytes) -> bytes | None:
    buf = bytearray(rest)
    body = bytearray()
    while True:
        while b"\r\n" not in buf:
            chunk = sock.recv(8192)
            if not chunk:
                return None
            buf += chunk
        line, _, buf = bytes(buf).partition(b"\r\n")
        buf = bytearray(buf)
        try:
            size = int(line.split(b";", 1)[0], 16)
        except ValueError:
            return None
        if size == 0:
            return bytes(body)
        while len(buf) < size + 2:
            chunk = sock.recv(8192)
            if not chunk:
                return None
            buf += chunk
        body += buf[:size]
        del buf[: size + 2]


def _read_http_message(
    sock: socket.socket, until_close: bool = False
) -> tuple[str, dict[str, str], bytes, bytes] | None:
    """Read one HTTP message and reframe it with Content-Length.

    The game client treats a missing body as "empty reply" and then uses the
    baked-in official login server. Chunked and close-delimited responses from
    the real server were being forwarded as headers only.
    """
    parsed = _header_block(sock)
    if parsed is None:
        return None
    start, headers, rest = parsed
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = _read_chunked(sock, rest)
        if body is None:
            return None
    elif "content-length" in headers:
        need = int(headers.get("content-length") or "0")
        got = _read_exact(sock, need, rest)
        if len(got) < need:
            return None
        body = got[:need]
    elif until_close:
        body = bytearray(rest)
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            body += chunk
            if len(body) > 32 * 1024 * 1024:
                break
        body = bytes(body)
    else:
        body = b""
    status = start
    if not status.upper().startswith("HTTP/") and not status.upper().startswith(
        ("GET ", "POST ", "PUT ", "HEAD ", "DELETE ", "PATCH ", "OPTIONS ")
    ):
        return None
    kept = []
    for key, value in headers.items():
        if key in ("transfer-encoding", "content-length", "connection"):
            continue
        kept.append(f"{key}: {value}")
    kept.append(f"Content-Length: {len(body)}")
    kept.append("Connection: keep-alive")
    raw = (status + "\r\n" + "\r\n".join(kept) + "\r\n\r\n").encode("iso-8859-1") + body
    return status, headers, body, raw


def _http_client(client: socket.socket, host: str, relay_port: int) -> None:
    """Serve photo GETs from this PC when they were fetched once already."""
    client.settimeout(30)
    try:
        while True:
            message = _read_http_message(client)
            if message is None:
                break
            start, headers, _body, raw = message
            parts = start.split(" ")
            if len(parts) < 2:
                break
            method, url_path = parts[0].upper(), parts[1]
            _sniff_write({"kind": "http", "method": method, "path": url_path.split("?", 1)[0]})
            cached = _cache_read(host, url_path) if method in ("GET", "HEAD") else None
            if cached is not None:
                payload, kind = cached
                client.sendall(_http_bytes(200, kind, payload, method == "HEAD"))
            else:
                try:
                    tls = _dial(host, relay_port, b"H")
                except OSError as exc:
                    print(f"HTTP landing to {host}:{relay_port} failed: {exc}", file=sys.stderr, flush=True)
                    break
                try:
                    tls.sendall(raw)
                    remote = _read_http_message(tls, until_close=True)
                finally:
                    tls.close()
                if remote is None:
                    print(f"HTTP {method} {url_path} got no response", file=sys.stderr, flush=True)
                    break
                status_line, resp_headers, resp_body, resp_raw = remote
                code = status_line.split(" ")[1] if " " in status_line else ""
                if method == "GET" and code == "200" and _is_photo_path(url_path):
                    _cache_write(
                        host,
                        url_path,
                        resp_body,
                        resp_headers.get("content-type", "application/octet-stream"),
                    )
                client.sendall(resp_raw)
            if headers.get("connection", "").lower() == "close":
                break
    except OSError as exc:
        print(f"Photo cache: {exc}", file=sys.stderr, flush=True)
    finally:
        try:
            client.close()
        except OSError:
            pass


def _serve(
    listen: tuple[str, int],
    host: str,
    relay_port: int,
    role: bytes,
    stop: threading.Event,
    failed: threading.Event,
) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(listen)
    except OSError as exc:
        print(f"Local landing cannot listen on {listen[0]}:{listen[1]}: {exc}", file=sys.stderr)
        failed.set()
        server.close()
        return
    server.listen(128)
    server.settimeout(0.5)
    try:
        while not stop.is_set():
            try:
                client, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if role == b"H":
                threading.Thread(
                    target=_http_client, args=(client, host, relay_port), daemon=True
                ).start()
                continue
            try:
                remote = _dial(host, relay_port, role)
            except OSError as exc:
                print(f"Landing to {host}:{relay_port} failed: {exc}", file=sys.stderr, flush=True)
                client.close()
                continue
            remote.setblocking(False)
            global _conn_seq
            with _sniff_lock:
                _conn_seq += 1
                conn_id = _conn_seq
            _sniff_write({"kind": "open", "conn": conn_id, "role": role.decode()})
            state = {
                "lock": threading.Lock(),
                "done": 0,
                "socks": (client, remote),
                "ssl_lock": threading.Lock(),
                "tls": remote,
            }
            client_to_server = _FrameLog(conn_id, "c2s")
            server_to_client = _FrameLog(conn_id, "s2c")
            threading.Thread(
                target=_pipe_tls,
                args=(client, remote, state, client_to_server, False),
                daemon=True,
            ).start()
            threading.Thread(
                target=_pipe_tls,
                args=(remote, client, state, server_to_client, True),
                daemon=True,
            ).start()
    finally:
        server.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--relay-port", type=int, default=21011)
    parser.add_argument("--http-port", type=int, default=21000)
    parser.add_argument("--game-port", type=int, default=11033)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    if args.probe:
        probe(args.host, args.relay_port)
        print(f"Relay OK {args.host}:{args.relay_port}")
        return 0
    stop = threading.Event()
    failed = threading.Event()
    threading.Thread(
        target=_serve,
        args=(("127.0.0.1", args.http_port), args.host, args.relay_port, b"H", stop, failed),
        daemon=True,
    ).start()
    threading.Thread(
        target=_serve,
        args=(("127.0.0.1", args.game_port), args.host, args.relay_port, b"G", stop, failed),
        daemon=True,
    ).start()
    if failed.wait(2):
        return 1
    print(
        f"Local landing 127.0.0.1:{args.http_port} and :{args.game_port} "
        f"-> {args.host}:{args.relay_port}",
        flush=True,
    )
    try:
        while not failed.is_set():
            stop.wait(0.5)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
