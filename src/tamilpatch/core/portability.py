"""Portable Windows path handling, atomic writes, backups, hashing, and structured diagnostics."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import sys
import time
import traceback
from typing import Any
import uuid

LONG_PATH_THRESHOLD = 235


def win_path(path: Path | str) -> Path:
    """Return a Windows extended-length path when needed so long nested paths never hit WinError 3."""
    p = Path(path)
    if os.name != "nt":
        return p
    s = str(p)
    if s.startswith("\\\\?\\"):
        return p
    try:
        resolved = os.path.abspath(s)
    except OSError:
        resolved = s
    if len(resolved) < LONG_PATH_THRESHOLD:
        return Path(resolved)
    if resolved.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + resolved[2:])
    return Path("\\\\?\\" + resolved)


def display_path(path: Path | str) -> str:
    """Strip any Windows extended-length prefix for clean UI and log display."""
    s = str(path)
    if s.startswith("\\\\?\\UNC\\"):
        return "\\\\" + s[8:]
    if s.startswith("\\\\?\\"):
        return s[4:]
    return s


def safe_mkdir(path: Path | str) -> Path:
    wp = win_path(path)
    wp.mkdir(parents=True, exist_ok=True)
    return wp


def safe_read_bytes(path: Path | str) -> bytes:
    return win_path(path).read_bytes()


def safe_write_bytes(path: Path | str, data: bytes, overwrite: bool = False) -> Path:
    """Atomically write bytes to disk (via temp file + os.replace when overwriting)."""
    wp = win_path(path)
    wp.parent.mkdir(parents=True, exist_ok=True)
    if overwrite:
        tmp = wp.parent / f".tmp-{uuid.uuid4().hex[:8]}"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, wp)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    else:
        with wp.open("xb") as f:
            f.write(data)
    return wp


def safe_write_text(path: Path | str, text: str, overwrite: bool = True, encoding: str = "utf-8") -> Path:
    return safe_write_bytes(path, text.encode(encoding), overwrite=overwrite)


def safe_write_json(path: Path | str, payload: Any, overwrite: bool = True) -> Path:
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return safe_write_bytes(path, data, overwrite=overwrite)


def safe_rmtree(path: Path | str) -> None:
    wp = win_path(path)
    if wp.exists():
        shutil.rmtree(wp, ignore_errors=True)


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with win_path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def default_app_dir() -> Path:
    """Folder of the packaged .exe, or the working directory when running from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def default_user_config_dir(app_dir: Path | None = None) -> Path:
    """Return portable config directory if portable marker exists, else %LOCALAPPDATA%/TamilPatchUniversal."""
    if app_dir is not None:
        portable_marker = win_path(app_dir / "portable.mode")
        if portable_marker.exists():
            cfg = app_dir / "config"
            safe_mkdir(cfg)
            return cfg
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    cfg = base / "TamilPatchUniversal"
    safe_mkdir(cfg)
    return cfg


def create_backup(files: list[Path], backup_root: Path, label: str = "backup") -> Path:
    """Create a timestamped, SHA-256-verified backup snapshot of files."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = backup_root / f"{label}-{stamp}-{uuid.uuid4().hex[:6]}"
    safe_mkdir(dest)
    manifest: dict[str, Any] = {
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "label": label,
        "files": [],
    }
    for src in files:
        wsrc = win_path(src)
        if not wsrc.is_file():
            raise FileNotFoundError(f"Cannot back up missing file: {display_path(src)}")
        rel_name = wsrc.name
        dst_file = dest / rel_name
        counter = 1
        while win_path(dst_file).exists():
            dst_file = dest / f"{wsrc.stem}_{counter}{wsrc.suffix}"
            counter += 1
        shutil.copy2(wsrc, win_path(dst_file))
        digest = sha256_file(dst_file)
        manifest["files"].append({
            "original_path": display_path(src),
            "backup_name": dst_file.name,
            "sha256": digest,
            "size": win_path(dst_file).stat().st_size,
        })
    safe_write_json(dest / "backup_manifest.json", manifest, overwrite=True)
    return dest


def restore_backup(backup_dir: Path, target_override_dir: Path | None = None) -> list[Path]:
    """Restore files from a verified backup snapshot, checking SHA-256 before copying."""
    manifest_path = win_path(backup_dir / "backup_manifest.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest not found in {display_path(backup_dir)}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    restored: list[Path] = []
    for rec in manifest.get("files", []):
        src = backup_dir / rec["backup_name"]
        if not win_path(src).is_file():
            raise FileNotFoundError(f"Backup file missing: {rec['backup_name']}")
        if sha256_file(src) != rec["sha256"]:
            raise ValueError(f"Backup integrity check failed for {rec['backup_name']}.")
        dst = (target_override_dir / Path(rec["original_path"]).name) if target_override_dir else Path(rec["original_path"])
        safe_write_bytes(dst, safe_read_bytes(src), overwrite=True)
        restored.append(dst)
    return restored


def _discard_wal(db: Path) -> None:
    """Fold a leftover -wal into db so SQLite cannot replay it over the file that replaces db."""
    if not win_path(db).is_file():
        return
    try:
        with closing(sqlite3.connect(str(win_path(db)), timeout=5.0)) as conn:
            conn.execute("PRAGMA journal_mode=DELETE").fetchall()
    except sqlite3.OperationalError as exc:
        raise PermissionError(
            "The current catalog is in use. Close the Advanced Editor and try again."
        ) from exc
    except sqlite3.DatabaseError:
        pass  # Not a readable database; it is about to be replaced anyway.
    for suffix in ("-wal", "-shm"):
        win_path(db.with_name(db.name + suffix)).unlink(missing_ok=True)


def backup_sqlite_db(src_db: Path, dst_db: Path) -> Path:
    """Safely hot-copy a SQLite database using SQLite's online backup API + atomic replace."""
    if win_path(src_db) == win_path(dst_db):
        return dst_db
    safe_mkdir(dst_db.parent)
    tmp = dst_db.parent / f".backup-{uuid.uuid4().hex[:8]}.sqlite"
    try:
        with closing(sqlite3.connect(str(win_path(src_db)), timeout=15.0)) as src_conn:
            with closing(sqlite3.connect(str(win_path(tmp)), timeout=15.0)) as dst_conn:
                src_conn.backup(dst_conn)
                dst_conn.commit()
        _discard_wal(dst_db)
        try:
            os.replace(win_path(tmp), win_path(dst_db))
        except PermissionError as exc:
            raise PermissionError(
                "The current catalog is still open. Close the Advanced Editor and try again."
            ) from exc
        return dst_db
    except Exception:
        try:
            win_path(tmp).unlink(missing_ok=True)
        except OSError:
            pass
        raise


def cleanup_interrupted_temp_dirs(cache_dir: Path, max_age_seconds: float = 0.0) -> int:
    """Clean up leftover interrupted temporary staging directories safely."""
    wc = win_path(cache_dir)
    if not wc.is_dir():
        return 0
    removed = 0
    now = time.time()
    for item in list(wc.iterdir()):
        if not item.is_dir():
            continue
        if item.name.startswith(("tmp-", "generating-")):
            try:
                if max_age_seconds <= 0 or (now - item.stat().st_mtime) >= max_age_seconds:
                    shutil.rmtree(item, ignore_errors=True)
                    removed += 1
            except OSError:
                continue
    return removed


def cleanup_interrupted_builds(output_root: Path) -> int:
    """Remove incomplete build marker directories if a previous build was interrupted."""
    wo = win_path(output_root)
    if not wo.is_dir():
        return 0
    removed = 0
    for item in list(wo.iterdir()):
        if not item.is_dir():
            continue
        marker = item / ".building"
        verified = item / "verified.json"
        nested_verified = item / "build" / "verified.json"
        if marker.exists() and not verified.is_file() and not nested_verified.is_file():
            shutil.rmtree(item, ignore_errors=True)
            removed += 1
    return removed


def available_disk_bytes(path: Path | str) -> int:
    p = Path(path)
    while not win_path(p).exists() and p.parent != p:
        p = p.parent
    usage = shutil.disk_usage(win_path(p))
    return usage.free


class DiagnosticsLogger:
    """Structured JSONL logger with an in-memory ring buffer for one-click Diagnostics."""

    def __init__(self, log_dir: Path, max_memory: int = 250):
        self.log_dir = Path(log_dir)
        self.log_file = self.log_dir / "tamilpatch.jsonl"
        self.max_memory = max_memory
        self.entries: list[dict[str, Any]] = []
        self.last_error: str = ""

    def log(self, level: str, event: str, message: str = "", **fields: Any) -> None:
        record: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "level": level.upper(),
            "event": event,
            "message": message,
        }
        if fields:
            record["fields"] = fields
        self.entries.append(record)
        if len(self.entries) > self.max_memory:
            self.entries = self.entries[-self.max_memory :]
        if level.upper() == "ERROR":
            self.last_error = f"{record['ts']} [{event}] {message}"
        try:
            safe_mkdir(self.log_dir)
            with win_path(self.log_file).open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def log_exception(self, event: str, exc: BaseException, **fields: Any) -> None:
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        self.log("ERROR", event, str(exc), traceback=tb, **fields)

    def format_diagnostics(self, extra_state: dict[str, Any] | None = None) -> str:
        from tamilpatch import __version__

        lines = [
            f"=== TamilPatch Universal v{__version__} Diagnostics ===",
            f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"OS: {platform.platform()}",
            f"Python: {sys.version.split()[0]}",
            f"Log Directory Length: {len(str(self.log_dir))} chars",
        ]
        if extra_state:
            lines.append("")
            lines.append("--- Application State ---")
            for k, v in extra_state.items():
                lines.append(f"{k}: {v}")
        if self.last_error:
            lines.append("")
            lines.append("--- Last Error ---")
            lines.append(self.last_error)
        lines.append("")
        lines.append("--- Recent Activity Log ---")
        for e in self.entries[-40:]:
            msg = f" {e['message']}" if e.get("message") else ""
            extra = f" {json.dumps(e['fields'], ensure_ascii=False)}" if e.get("fields") else ""
            lines.append(f"[{e['ts']}] {e['level']:5s} {e['event']}:{msg}{extra}")
        return "\n".join(lines)
