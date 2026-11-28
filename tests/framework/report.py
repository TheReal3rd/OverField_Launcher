"""Collect pass and fail results from a suite run."""

from __future__ import annotations


class Report:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.results.append((name, bool(ok), detail))
        mark = "PASS" if ok else "FAIL"
        line = f"  [{mark}] {name}"
        if detail and not ok:
            line += f" — {detail}"
        print(line, flush=True)

    def expect(self, name: str, condition: bool, detail: str = "") -> None:
        self.check(name, condition, detail)

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.results if not ok)

    @property
    def passed(self) -> int:
        return sum(1 for _, ok, _ in self.results if ok)
