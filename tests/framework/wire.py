"""Game TCP framing used by the private server."""

from __future__ import annotations

import socket
import struct

from cramjam import snappy
from proto.net_pb2 import PacketHead

# Upstream of-ps leaves these replies unsequenced.
NOSEQ = frozenset((1002, 1004, 1006, 1008))


def frame(msg_id: int, message) -> bytes:
    body = message.SerializeToString()
    head = PacketHead(msg_id=msg_id, flag=0, body_len=len(body))
    raw = head.SerializeToString()
    return struct.pack(">H", len(raw)) + raw + body


class GameClient:
    def __init__(self, host: str, port: int) -> None:
        self.sock = socket.create_connection((host, port), 8)
        self.seen: list[tuple[int, int, int]] = []

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, msg_id: int, message) -> None:
        self.sock.sendall(frame(msg_id, message))

    def recv(self, timeout: float = 5.0):
        self.sock.settimeout(timeout)
        try:
            head_len_raw = _exact(self.sock, 2)
        except socket.timeout:
            return None
        if len(head_len_raw) < 2:
            return None
        head_len = struct.unpack(">H", head_len_raw)[0]
        head_raw = _exact(self.sock, head_len)
        head = PacketHead()
        head.ParseFromString(head_raw)
        body = _exact(self.sock, head.body_len)
        if head.flag == 1:
            body = bytes(snappy.decompress_raw(body))
        self.seen.append((head.msg_id, head.seq_id, head.packet_id))
        return head.msg_id, head.seq_id, head.packet_id, body

    def until(self, msg_id: int, timeout: float = 8.0):
        import time

        end = time.time() + timeout
        while time.time() < end:
            pkt = self.recv(max(0.2, end - time.time()))
            if pkt is None:
                return None
            if pkt[0] == msg_id:
                return pkt
        return None


def _exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return buf
        buf += chunk
    return buf
