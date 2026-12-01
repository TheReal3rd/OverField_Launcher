"""Download optional content packs without leaving the game half-changed.

The launcher asks the private server for /content/manifest. No packs means the
game directory is not touched. Each file is hashed before it replaces anything.
The previous bytes are kept under ~/.config/of-ps/content until Restore puts
them back. A failed pack rolls the game directory back to that backup.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path

MAX_BYTES = 32 * 1024 * 1024


class ContentError(RuntimeError):
    """A pack was rejected or rolled back. The game directory matches the backup."""


def store_dir() -> Path:
    override = os.environ.get("OF_CONTENT_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".config" / "of-ps" / "content"


def deliver(base_url: str, game_dir: Path, log, store: Path | None = None) -> str:
    """Apply the server manifest. Fetch failures leave the game files alone.

    Returns a short status. Raises ContentError only after a rollback, when a
    pack started to apply and could not be finished safely.
    """
    if os.environ.get("OF_CONTENT", "1").strip().lower() in ("0", "off", "false", "no"):
        log("Content delivery is off. Game files were not changed.")
        return "off"
    store = store or store_dir()
    url = base_url.rstrip("/") + "/content/manifest"
    try:
        manifest = _get_json(url)
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
        log(f"Content manifest unavailable ({exc}). Game files were not changed.")
        return "unavailable"
    packs = manifest.get("packs") if isinstance(manifest, dict) else None
    if not isinstance(packs, list) or not packs:
        log("No content packs. Game files were not changed.")
        return "empty"
    try:
        count = apply_packs(packs, game_dir, store, lambda name: _get_bytes(base_url, name))
    except ContentError as exc:
        # apply_packs restores the journal before raising. A restore failure
        # is the same exception type with a backup-missing message; do not launch.
        if "backup" in str(exc):
            raise
        log(f"Content pack was not applied ({exc}). Game files were not changed.")
        return "rejected"
    log(f"Content packs applied ({count} file(s)). Restore game files undoes this.")
    return "applied"


def apply_packs(packs: list, game_dir: Path, store: Path, fetch) -> int:
    """Write pack files. On failure, restore everything this journal covers."""
    planned = []
    for pack in packs:
        if not isinstance(pack, dict):
            raise ContentError("pack is not an object")
        for item in pack.get("files") or []:
            if not isinstance(item, dict):
                raise ContentError("file entry is not an object")
            rel = str(item.get("path") or "")
            name = str(item.get("file") or "")
            digest = str(item.get("sha256") or "").lower()
            dest = _dest(game_dir, rel)
            planned.append((rel, name, digest, dest))
    if not planned:
        raise ContentError("packs listed no files")

    journal = _load_journal(store)
    written = 0
    try:
        for rel, name, digest, dest in planned:
            blob = fetch(name)
            if not isinstance(blob, (bytes, bytearray)):
                raise ContentError(f"{name} was not downloaded")
            blob = bytes(blob)
            if len(blob) > MAX_BYTES:
                raise ContentError(f"{name} is larger than {MAX_BYTES} bytes")
            got = hashlib.sha256(blob).hexdigest()
            if got != digest:
                raise ContentError(f"{name} hash does not match the manifest")
            current = journal["files"].get(rel)
            if dest.is_file() and _sha(dest) == digest and current and current.get("applied_sha256") == digest:
                continue
            _backup_once(game_dir, store, journal, rel, dest)
            _write_file(dest, blob)
            if _sha(dest) != digest:
                _restore_one(game_dir, store, journal, rel)
                raise ContentError(f"{rel} did not match after writing")
            journal["files"][rel]["applied_sha256"] = digest
            _save_journal(store, journal)
            written += 1
    except Exception:
        restore(game_dir, store)
        raise
    return written


def restore(game_dir: Path, store: Path | None = None) -> int:
    """Put back every file this launcher changed. Returns how many were restored."""
    store = store or store_dir()
    journal = _load_journal(store)
    files = journal.get("files") or {}
    if not files:
        return 0
    restored = 0
    for rel, row in list(files.items()):
        _restore_one(game_dir, store, journal, rel)
        restored += 1
        files.pop(rel, None)
        _save_journal(store, journal)
    journal_path = store / "journal.json"
    if journal_path.is_file() and not (journal.get("files") or {}):
        journal_path.unlink()
    originals = store / "originals"
    if originals.is_dir() and not any(originals.rglob("*")):
        shutil.rmtree(originals, ignore_errors=True)
    return restored


def _restore_one(game_dir: Path, store: Path, journal: dict, rel: str) -> None:
    row = (journal.get("files") or {}).get(rel) or {}
    dest = _dest(game_dir, rel)
    if row.get("existed"):
        backup = _backup_path(store, rel)
        if not backup.is_file():
            raise ContentError(f"backup missing for {rel}")
        if row.get("original_sha256") and _sha(backup) != row["original_sha256"]:
            raise ContentError(f"backup for {rel} was modified")
        dest.parent.mkdir(parents=True, exist_ok=True)
        _write_file(dest, backup.read_bytes())
    elif dest.is_file():
        dest.unlink()


def _backup_once(game_dir: Path, store: Path, journal: dict, rel: str, dest: Path) -> None:
    files = journal.setdefault("files", {})
    if rel in files:
        return
    if dest.is_file():
        backup = _backup_path(store, rel)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copyfile(dest, backup)
        files[rel] = {
            "existed": True,
            "original_sha256": _sha(backup),
            "applied_sha256": "",
        }
    else:
        files[rel] = {"existed": False, "original_sha256": "", "applied_sha256": ""}
    _save_journal(store, journal)


def _dest(game_dir: Path, rel: str) -> Path:
    rel = rel.replace("\\", "/")
    if not rel or rel.startswith("/") or any(part == ".." or ":" in part for part in Path(rel).parts):
        raise ContentError(f"refusing path {rel!r}")
    root = game_dir.resolve()
    dest = (root / rel).resolve()
    if dest != root and root not in dest.parents:
        raise ContentError(f"refusing path {rel!r}")
    return dest


def _backup_path(store: Path, rel: str) -> Path:
    root = (store / "originals").resolve()
    path = (root / rel).resolve()
    if path != root and root not in path.parents:
        raise ContentError(f"refusing backup path {rel!r}")
    return path


def _load_journal(store: Path) -> dict:
    path = store / "journal.json"
    if not path.is_file():
        return {"files": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContentError(f"content journal is unreadable: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
        raise ContentError("content journal is invalid")
    return data


def _save_journal(store: Path, journal: dict) -> None:
    store.mkdir(parents=True, exist_ok=True)
    path = store / "journal.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(journal, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _write_file(path: Path, blob: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".of-content.tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, path)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest is not an object")
    return data


def _get_bytes(base_url: str, name: str) -> bytes:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ContentError(f"refusing file name {name!r}")
    url = base_url.rstrip("/") + "/content/files/" + name
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        blob = resp.read(MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        raise ContentError(f"{name} is larger than {MAX_BYTES} bytes")
    return blob
