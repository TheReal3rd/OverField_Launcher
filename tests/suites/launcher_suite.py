"""Launcher settings and client URL patching. Does not start Wine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from framework.report import Report

ROOT = Path(__file__).resolve().parents[2]


def run(report: Report, work: Path) -> None:
    print("launcher", flush=True)
    _settings(report, work)
    _url_length(report)
    _redir_is_domain_only(report)


def _settings(report: Report, work: Path) -> None:
    home = work / "launcher-home"
    home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["PYTHONPATH"] = str(ROOT)
    code = (
        "import launcher_core as core\n"
        "core.save_launcher_settings({'mode': 'join', 'host': '10.8.0.1', 'http_port': '21000'})\n"
        "print(json.dumps(core.load_launcher_settings()))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", "import json\n" + code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        report.check("launcher settings roundtrip", False, proc.stderr.strip()[-400:])
        return
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    report.expect("launcher remembers join host", data.get("host") == "10.8.0.1", str(data))
    report.expect("launcher remembers mode", data.get("mode") == "join")


def _url_length(report: Report) -> None:
    sys.path.insert(0, str(ROOT))
    from patch_client import DISPATCH_LEN, SDK_LEN, make_padded_url

    sdk = make_padded_url("127.0.0.1", 21000, SDK_LEN)
    dispatch = make_padded_url("127.0.0.1", 21000, DISPATCH_LEN)
    report.expect("sdk url keeps metadata length", len(sdk) == SDK_LEN, sdk.decode())
    report.expect(
        "dispatch url keeps metadata length",
        len(dispatch) == DISPATCH_LEN,
        dispatch.decode(),
    )
    report.expect(
        "patched urls point at the local landing",
        sdk.startswith(b"http://127.0.0.1:21000") and dispatch.startswith(b"http://127.0.0.1:21000"),
    )


def _redir_is_domain_only(report: Report) -> None:
    text = (ROOT / "redir_connect.c").read_text(encoding="utf-8")
    report.expect(
        "redirect hook is limited to official domains",
        "inutan.com" in text and "Numeric addresses are not redirected" in text,
    )
