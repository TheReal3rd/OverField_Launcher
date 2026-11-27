#!/usr/bin/env python3
"""Patch OverField client assets to talk to a chosen of-ps host.

Replaces official dispatch/SDK endpoints with http://HOST:PORT while
keeping string lengths identical (required by IL2CPP metadata / Unity assets).
"""
from __future__ import annotations

import argparse
import ipaddress
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
GAME = ROOT / "OverField"
METADATA = GAME / "launcher_Data" / "il2cpp_data" / "Metadata" / "global-metadata.dat"
UNITY_DATA = GAME / "launcher_Data" / "data.unity3d"
CONFIG = GAME / "launcher_Data" / "StreamingAssets" / "Config.txt"
BACKUP_DIR = ROOT / ".of-client-backups"

# Official / previously patched string lengths (must stay exact).
SDK_LEN = 35  # https://sdkapi-of-global.inutan.com
DISPATCH_LEN = 27  # http://192.168.18.178:18881

WINE_DOMAINS = [
    "dsp-global-of.inutan.com",
    "sdkapi-of-global.inutan.com",
    "cdn-of-global.inutan.com",
    "cdn-of.inutan.com",
    "te-of.inutan.com",
    "kefu-of.inutan.com",
    "cdn-photo-of.inutan.com",
    "api-callback-of.inutan.com",
    # Force-update / code-patch CDN. Redirect is by these domain names.
    "of.inutan.com",
    "cdn-of.tos-cn-shanghai.volces.com",
    "tos-cn-shanghai.volces.com",
    "tos-cn-beijing.volces.com",
    "tos-cn-guangzhou.volces.com",
    "tos-cn-hongkong.volces.com",
]


def make_padded_url(host: str, port: int, length: int) -> bytes:
    base = f"http://{host}:{port}".encode("ascii")
    if len(base) > length:
        raise ValueError(
            f"URL too long for {length}-byte slot ({len(base)}): {base.decode()}"
        )
    return base + b"/" * (length - len(base))


def validate_host(host: str) -> str:
    host = host.strip()
    if not host:
        raise ValueError("host is empty")
    # Accept IPv4 or hostname-ish (for Wine hosts target we still need IPv4 for redir).
    try:
        ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        if host.lower() in ("localhost",):
            return "127.0.0.1"
        # Allow hostnames only if they resolve later; patcher stores them in Config/URL.
        if any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-." for c in host):
            raise ValueError(f"invalid host: {host}")
    return host


def _check_len(pairs: list[tuple[bytes, bytes]], label: str) -> None:
    for old, new in pairs:
        if len(old) != len(new):
            raise SystemExit(
                f"{label}: length mismatch {len(old)} != {len(new)} for {old!r} -> {new!r}"
            )


def backup(path: Path) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / path.name
    if not dest.exists():
        shutil.copy2(path, dest)
        print(f"[patch] backed up {path.name} -> {dest}")
    else:
        print(f"[patch] backup already exists: {dest}")
    return dest


def restore_from_backups() -> None:
    for name, dest in (
        (METADATA.name, METADATA),
        (UNITY_DATA.name, UNITY_DATA),
        (CONFIG.name, CONFIG),
    ):
        src = BACKUP_DIR / name
        if src.exists():
            shutil.copy2(src, dest)
            print(f"[patch] restored {dest}")


def replace_all(data: bytes, pairs: list[tuple[bytes, bytes]], label: str) -> tuple[bytes, int]:
    total = 0
    for old, new in pairs:
        count = data.count(old)
        if count == 0:
            if new in data:
                print(f"[patch] {label}: already patched ({new!r})")
            else:
                print(f"[patch] {label}: pattern not found: {old!r}")
            continue
        data = data.replace(old, new)
        total += count
        print(f"[patch] {label}: replaced {count}x {old!r} -> {new!r}")
    return data, total


def _drop_embedded_official_ip(blob: bytes) -> tuple[bytes, int]:
    """Replace a standalone official dispatch IP. Digit-glued copies are left alone."""
    old = b"14.103.224.57"
    new = b"127.0.0.1" + b"\x00" * (len(old) - len(b"127.0.0.1"))
    out = bytearray()
    count = 0
    start = 0
    while True:
        at = blob.find(old, start)
        if at < 0:
            out += blob[start:]
            break
        prev = blob[at - 1 : at]
        if prev in b"0123456789.":
            out += blob[start : at + len(old)]
        else:
            out += blob[start:at] + new
            count += 1
        start = at + len(old)
    return bytes(out), count


def write_config(host: str = "127.0.0.1", http_port: int = 21000) -> None:
    base = f"http://{host}:{http_port}"
    text = (
        "[配置说明]\n"
        "Content = 注意！配置文件必须是UTF-8编码！否则读取会报错！\n"
        "\n"
        "[服务器配置]\n"
        "UseCustomConfig = TRUE\n"
        "AutoLocalServer = TRUE\n"
        f"RemoteServerIP = {host}\n"
        f"Port = {http_port}\n"
        f"LoginServer = {base}\n"
        f"FallBackLoginServer = {base}\n"
        f"LocalServer = {base}\n"
    )
    if CONFIG.exists():
        backup(CONFIG)
    CONFIG.write_text(text, encoding="utf-8")
    print(f"[patch] wrote {CONFIG}")


def write_wine_hosts(wineprefix: Path, domains: list[str], ip: str = "127.0.0.1") -> None:
    hosts = wineprefix / "drive_c" / "windows" / "system32" / "drivers" / "etc" / "hosts"
    hosts.parent.mkdir(parents=True, exist_ok=True)
    existing = hosts.read_text(encoding="utf-8", errors="ignore") if hosts.exists() else ""
    marker_begin = "# BEGIN of-ps redirect\n"
    marker_end = "# END of-ps redirect\n"
    block = marker_begin + "".join(f"{ip} {d}\n" for d in domains) + marker_end

    if marker_begin in existing:
        pre, rest = existing.split(marker_begin, 1)
        if marker_end in rest:
            _, post = rest.split(marker_end, 1)
        else:
            post = ""
        new_text = pre + block + post
    else:
        if existing and not existing.endswith("\n"):
            existing += "\n"
        new_text = existing + block

    hosts.write_text(new_text, encoding="utf-8")
    print(f"[patch] updated Wine hosts: {hosts}")


def build_metadata_replacements(host: str, http_port: int) -> list[tuple[bytes, bytes]]:
    sdk = make_padded_url(host, http_port, SDK_LEN)
    try:
        dispatch = make_padded_url(host, http_port, DISPATCH_LEN)
    except ValueError:
        # A public address often does not fit this 27-byte slot. 127.0.0.1 would
        # stay on the player's PC, which is why local play works and a remote
        # server does not. of.inutan.com fits, and the domain hook sends it
        # to the server address.
        print(
            f"[patch] WARNING: {host}:{http_port} too long for {DISPATCH_LEN}-byte "
            "dispatch slot; using of.inutan.com"
        )
        dispatch = make_padded_url("of.inutan.com", http_port, DISPATCH_LEN)

    # Also migrate any previously patched padded URLs back through known templates.
    prev_hosts = ["127.0.0.1", "of.inutan.com", "1.1.1.1", host]
    # HTTPS CodePatch CDN → same-length HTTP so Wine hosts + connect() can serve cleartext.
    codepatch_https = b"https://cdn-of.tos-cn-shanghai.volces.com/CodePatchTest/"
    codepatch_http = b"http://cdn-of.tos-cn-shanghai.volces.com/CodePatchTest//"
    codepatch_asm_https = (
        b"https://cdn-of.tos-cn-shanghai.volces.com/CodePatchTest/Assembly-CSharp.patch.bytes"
    )
    codepatch_asm_http = (
        b"http://cdn-of.tos-cn-shanghai.volces.com/CodePatchTest/Assembly-CSharp.patch.bytes/"
    )

    pairs: list[tuple[bytes, bytes]] = [
        (b"https://sdkapi-of-global.inutan.com", sdk),
        (b"http://192.168.18.178:18881", dispatch),
        (b"http://xxxxxxxxxxxx@127.0.0.1:21000", sdk),
        (b"http://xxxx@127.0.0.1:21000", dispatch),
        (codepatch_https, codepatch_http),
        (codepatch_asm_https, codepatch_asm_http),
    ]
    for ph in prev_hosts:
        for port in (21000, http_port, 18881):
            try:
                pairs.append((make_padded_url(ph, port, SDK_LEN), sdk))
                pairs.append((make_padded_url(ph, port, DISPATCH_LEN), dispatch))
            except ValueError:
                pass
    # Deduplicate while preserving order
    seen: set[bytes] = set()
    out: list[tuple[bytes, bytes]] = []
    for old, new in pairs:
        if old == new or old in seen:
            continue
        seen.add(old)
        out.append((old, new))
    return out


def patch(
    restore: bool = False,
    wineprefix: str | None = None,
    host: str = "127.0.0.1",
    http_port: int = 21000,
    fresh: bool = True,
) -> int:
    host = validate_host(host)
    http_port = int(http_port)

    if restore:
        restore_from_backups()
        return 0

    if not METADATA.exists():
        raise SystemExit(f"missing {METADATA}")
    if not UNITY_DATA.exists():
        raise SystemExit(f"missing {UNITY_DATA}")

    # Fresh restore avoids stacking incompatible host pads when switching servers.
    if fresh and (BACKUP_DIR / METADATA.name).exists():
        restore_from_backups()

    backup(METADATA)
    backup(UNITY_DATA)

    meta_pairs = build_metadata_replacements(host, http_port)
    _check_len(meta_pairs, "metadata")

    meta = METADATA.read_bytes()
    meta, n1 = replace_all(meta, meta_pairs, "metadata")
    METADATA.write_bytes(meta)

    unity = UNITY_DATA.read_bytes()
    needle_host = b"dsp-global-of.inutan.com"
    host_at = unity.find(needle_host)
    n2 = 0
    port_pairs = [(b":18881", f":{http_port}".encode("ascii"))]
    # Same length only for common case 18881 <-> 21000
    if len(f":{http_port}") != 6:
        print(f"[patch] WARNING: port {http_port} is not 5 digits; skipping unity :18881 rewrite")
        port_pairs = []
    else:
        _check_len(port_pairs, "unity")

    if host_at < 0:
        print("[patch] unity: dsp-global-of.inutan.com not found")
    elif port_pairs:
        window_start = max(0, host_at - 256)
        window_end = min(len(unity), host_at + len(needle_host) + 256)
        window = bytearray(unity[window_start:window_end])
        for old, new in port_pairs:
            count = window.count(old)
            if count:
                window = bytearray(bytes(window).replace(old, new))
                n2 += count
                print(f"[patch] unity: replaced {count}x {old!r} -> {new!r} near dispatch host")
        unity = unity[:window_start] + bytes(window) + unity[window_end:]
        print(f"[patch] unity: leaving hostname {needle_host!r} (resolved via Wine hosts)")

    if port_pairs and b":18881" in unity and b"inutan.com" in unity:
        before = unity.count(b":18881")
        if before:
            unity = unity.replace(b":18881", port_pairs[0][1])
            n2 += before
            print(f"[patch] unity: global replaced {before}x b':18881' -> {port_pairs[0][1]!r}")

    unity, n_ip = _drop_embedded_official_ip(unity)
    if n_ip:
        print(f"[patch] unity: replaced {n_ip} embedded official dispatch IP")
        n2 += n_ip

    UNITY_DATA.write_bytes(unity)
    write_config(host, http_port)

    # Wine hosts needs an IPv4; hostnames fall back to leaving as-is for Config only.
    hosts_ip = host
    try:
        ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        hosts_ip = "127.0.0.1"
        print(f"[patch] WARNING: non-IPv4 host {host!r}; Wine hosts still point to 127.0.0.1")

    prefix = Path(wineprefix) if wineprefix else Path.home() / ".wine"
    write_wine_hosts(prefix, WINE_DOMAINS, hosts_ip)

    sdk = make_padded_url(host, http_port, SDK_LEN)
    if n1 + n2 == 0 and sdk not in METADATA.read_bytes():
        print("[patch] ERROR: expected patterns missing and client not patched", file=sys.stderr)
        return 1
    print(f"[patch] done host={host} port={http_port} ({n1 + n2} replacements)")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--restore", action="store_true", help="Restore files from backups")
    ap.add_argument("--host", default="127.0.0.1", help="of-ps host/IP to patch in")
    ap.add_argument("--http-port", type=int, default=21000, help="HTTP/dispatch port")
    ap.add_argument(
        "--no-fresh",
        action="store_true",
        help="Do not restore backups before patching",
    )
    ap.add_argument(
        "--wineprefix",
        default=None,
        help="Wine prefix for hosts file (default: ~/.wine)",
    )
    args = ap.parse_args()
    raise SystemExit(
        patch(
            restore=args.restore,
            wineprefix=args.wineprefix,
            host=args.host,
            http_port=args.http_port,
            fresh=not args.no_fresh,
        )
    )


if __name__ == "__main__":
    main()
