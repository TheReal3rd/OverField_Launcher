"""Start an isolated server, and optionally the launcher landing in front of it."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "of-ps-main"
PYTHON = SERVER / "venv" / "bin" / "python"
HOP = ROOT / "tools" / "game_relay_hop.py"


class ServerProcess:
    def __init__(self, work: Path) -> None:
        self.work = work
        self.http_port = 23100
        self.game_port = 13133
        self.relay_port = 23911
        self.admin_port = 23110
        self.proc: subprocess.Popen | None = None
        self.log_path = work / "server.log"

    def start(self) -> None:
        env = os.environ.copy()
        env.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "OF_HTTP_BIND": "127.0.0.1",
                "OF_GAME_BIND": "127.0.0.1",
                "OF_HTTP_PORT": str(self.http_port),
                "OF_GAME_PORT": str(self.game_port),
                "OF_RELAY_PORT": str(self.relay_port),
                "OF_ADMIN_PORT": str(self.admin_port),
                "OF_GATE_IP": "127.0.0.1",
                "OF_GAME_TUNNEL": "0",
                "OF_DEBUG": "0",
                "OF_DB_PATH": str(self.work / "player.db"),
            }
        )
        log = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [str(PYTHON), "main.py", "--no-panel"],
            cwd=str(SERVER),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if not _wait_port("127.0.0.1", self.game_port, 45):
            tail = self.tail()
            self.stop()
            raise RuntimeError(f"server did not listen on {self.game_port}\n{tail}")

    def tail(self, n: int = 40) -> str:
        if not self.log_path.is_file():
            return ""
        lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()


class HopProcess:
    def __init__(self, server: ServerProcess, work: Path) -> None:
        self.server = server
        self.work = work
        self.http_port = 24100
        self.game_port = 14133
        self.proc: subprocess.Popen | None = None
        self.log_path = work / "hop.log"

    def start(self) -> None:
        env = os.environ.copy()
        env["HOME"] = str(self.work / "home")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        log = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(HOP),
                "--host",
                "127.0.0.1",
                "--relay-port",
                str(self.server.relay_port),
                "--http-port",
                str(self.http_port),
                "--game-port",
                str(self.game_port),
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        if not _wait_port("127.0.0.1", self.game_port, 10):
            tail = self.log_path.read_text(encoding="utf-8", errors="replace") if self.log_path.is_file() else ""
            self.stop()
            raise RuntimeError(f"hop did not listen\n{tail}")

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _wait_port(host: str, port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            sock = socket.create_connection((host, port), 0.3)
        except OSError:
            time.sleep(0.2)
            continue
        sock.close()
        return True
    return False
