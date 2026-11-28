#!/usr/bin/env python3
"""Run the server and launcher checks.

Usage (from the repo root):

    of-ps-main/venv/bin/python tests/run.py

The game client is not started. Suites cover launcher settings, HTTP dispatch,
the new-account login sequence, the major game systems, and the external
landing in front of the server relay.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "of-ps-main"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(ROOT / "tests"))

from framework.harness import HopProcess, ServerProcess
from framework.report import Report
from suites import dispatch_suite, hop_suite, launcher_suite, packet_suite


def main() -> int:
    report = Report()
    with tempfile.TemporaryDirectory(prefix="of-fw-") as tmp:
        work = Path(tmp)
        print("== launcher ==", flush=True)
        launcher_suite.run(report, work)

        server = ServerProcess(work)
        print("== server ==", flush=True)
        try:
            server.start()
        except Exception as exc:
            report.check("server boots", False, str(exc)[-500:])
            _summary(report)
            return 1
        report.check("server boots", True)
        try:
            print("== dispatch ==", flush=True)
            dispatch_suite.run(report, server)
            print("== packets ==", flush=True)
            packet_suite.run(report, server)
            hop = HopProcess(server, work)
            print("== external landing ==", flush=True)
            try:
                hop.start()
            except Exception as exc:
                report.check("landing boots", False, str(exc)[-500:])
            else:
                report.check("landing boots", True)
                try:
                    hop_suite.run(report, server, hop)
                finally:
                    hop.stop()
        finally:
            if report.failed:
                print("--- server log ---", flush=True)
                print(server.tail(), flush=True)
            server.stop()
    _summary(report)
    return 1 if report.failed else 0


def _summary(report: Report) -> None:
    print(flush=True)
    print(f"{report.passed} passed, {report.failed} failed", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
