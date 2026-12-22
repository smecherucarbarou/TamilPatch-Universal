"""SQLite Translation Memory v2 — crash-safe, multi-game, 100% backward-compatible with RDR1 v1 DBs."""
from __future__ import annotations

from contextlib import closing
import csv
import io
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable

from tamilpatch.core.adapter_api import CatalogEntry, ScriptMode, ValidationProfile
from tamilpatch.core.glossary import is_translatable
from tamilpatch.core.portability import safe_mkdir, safe_write_bytes, win_path
from tamilpatch.core.text_validation import validate_translation

LEGACY_GAME_ID = "rdr1_ps5_ppsa30528"
VALID_STATES = (
    "untranslated",
    "auto_translated",
    "needs_review",
    "manually_corrected",
    "approved",
    "failed_validation",
    "skipped",
)
PROTECTED_STATES = ("manually_corrected", "approved")
HUMAN_STATES = (*PROTECTED_STATES, "needs_review")
READY_STATES = ("auto_translated", "needs_review", "manually_corrected", "approved")

CSV_FIELDS = (
    "id",
    "game_id",
    "platform",
    "pack",
    "category",
    "table",
    "resource",
    "label",
    "key",
    "speaker",
    "source",
    "translation",
)

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY,
    pack TEXT NOT NULL DEFAULT 'base',
    category TEXT NOT NULL DEFAULT 'general',
    table_name TEXT NOT NULL DEFAULT '',
    resource TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    translation TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'untranslated',
    validation_errors TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    game_id TEXT NOT NULL DEFAULT 'rdr1_ps5_ppsa30528',
    platform TEXT NOT NULL DEFAULT 'ps5',
    speaker TEXT NOT NULL DEFAULT '',
    timing_start_ms INTEGER,
    timing_end_ms INTEGER,
    max_bytes INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_entries_status ON entries(status);
CREATE INDEX IF NOT EXISTS idx_entries_category ON entries(category);
CREATE INDEX IF NOT EXISTS idx_entries_pack ON entries(pack);
CREATE INDEX IF NOT EXISTS idx_entries_source ON entries(source);
CREATE INDEX IF NOT EXISTS idx_entries_label ON entries(label);

CREATE TABLE IF NOT EXISTS translation_cache (
    model_id TEXT NOT NULL,
    context_bucket TEXT NOT NULL,
    source TEXT NOT NULL,
    translation TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (model_id, context_bucket, source)
);

CREATE TABLE IF NOT EXISTS metadata (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entry_history (
    id TEXT,
    saved_at REAL,
    original_row TEXT
);
"""

# Non-destructive v1 -> v2 column migrations so legacy RDR1 databases open seamlessly
_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("active", "INTEGER NOT NULL DEFAULT 1"),
    ("game_id", "TEXT NOT NULL DEFAULT 'rdr1_ps5_ppsa30528'"),
    ("platform", "TEXT NOT NULL DEFAULT 'ps5'"),
    ("speaker", "TEXT NOT NULL DEFAULT ''"),
    ("timing_start_ms", "INTEGER"),
    ("timing_end_ms", "INTEGER"),
    ("max_bytes", "INTEGER"),
    ("metadata_json", "TEXT NOT NULL DEFAULT '{}'"),
)


def _same_text(a: str, b: str) -> bool:
    return a.replace("\r\n", "\n") == b.replace("\r\n", "\n")


def inspect_translation_db(path: Path | str, game_id: str) -> dict[str, int]:
    """Check that a user-selected file is a translation catalog for game_id before it is loaded."""
    p = Path(path)
    if not win_path(p).is_file():
        raise ValueError(f"File not found: {p}")
    try:
        with closing(sqlite3.connect(str(win_path(p)), timeout=5.0)) as conn:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(entries)")}
            if not {"id", "source", "translation", "status"} <= cols:
                raise ValueError(f"{p.name} is not a TamilPatch translation database.")
            # v1 databases have no game_id column and only ever held RDR1 rows.
            games = (
                dict(conn.execute("SELECT game_id, COUNT(*) FROM entries GROUP BY game_id"))
                if "game_id" in cols
                else {LEGACY_GAME_ID: conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]}
            )
            ready = conn.execute(
                f"SELECT COUNT(*) FROM entries WHERE translation != '' AND status IN ({','.join('?' * len(READY_STATES))})",
                READY_STATES,
            ).fetchone()[0]
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"{p.name} could not be read as a SQLite database: {exc}") from exc
    if not games.get(game_id):
        found = ", ".join(sorted(games)) or "no entries"
        raise ValueError(f"{p.name} has no entries for this game (it contains: {found}).")
    return {"total": games[game_id], "ready": ready}


def context_bucket(category: str) -> str:
    """Group compatible contexts for cross-game UI deduplication while isolating dialogue."""
    if category in (
        "subtitle",
        "dialogue",
        "horseback-dialogue",
        "mission-dialogue",
        "ambient-dialogue",
        "dialogue-candidate",
    ):
        return "dialogue"
    if category in ("ui", "ui-label", "ui-candidate", "menu", "main-menu", "pause-menu", "hud"):
        return "ui"
    return "general"


class TranslationDB:
    """Crash-safe SQLite store supporting multi-engine catalogs and legacy RDR1 DBs."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        mode: ScriptMode = "tanglish",
        game_id: str = "rdr1_ps5_ppsa30528",
        platform: str = "ps5",
        validation_profile: ValidationProfile | None = None,
        validator: Callable[[str, str], list[str]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.mode: ScriptMode = mode
        self.game_id = game_id
        self.platform = platform
        self.validation_profile = validation_profile
        self._custom_validator = validator

        safe_mkdir(self.db_path.parent)
        self.conn = sqlite3.connect(str(win_path(self.db_path)), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = {row["name"] for row in self.conn.execute("PRAGMA table_info(entries)")}
            for col_name, col_def in _V2_COLUMNS:
                if col_name not in existing:
                    self.conn.execute(f"ALTER TABLE entries ADD COLUMN {col_name} {col_def}")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_entries_game_id ON entries(game_id)")
            self.conn.execute(
                "INSERT OR REPLACE INTO metadata(k, v) VALUES ('schema_version', '2')"
            )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "TranslationDB":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _validate(self, source: str, translation: str) -> list[str]:
        if self._custom_validator is not None:
            return self._custom_validator(source, translation)
        return validate_translation(
            source,
            translation,
            script_mode=self.mode,
            profile=self.validation_profile,
        )

    def import_catalog_entries(
        self,
        entries: list[CatalogEntry],
        *,
        replace_selection: bool = False,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, int]:
        """Import typed CatalogEntry objects into the DB without overwriting human edits."""
        records = [
            {
                "id": e.id,
                "pack": e.pack,
                "category": e.category,
                "table": e.table_name,
                "resource": e.resource_path,
                "label": e.label,
                "key": e.key,
                "source": e.source,
                "speaker": e.speaker,
                "timing_start_ms": e.timing_ms[0] if e.timing_ms else None,
                "timing_end_ms": e.timing_ms[1] if e.timing_ms else None,
                "max_bytes": e.max_bytes,
                "metadata_json": json.dumps(e.metadata, ensure_ascii=False),
            }
            for e in entries
        ]
        return self.import_catalog_records(
            records, replace_selection=replace_selection, metadata=metadata
        )

    def import_catalog_records(
        self,
        records: list[dict[str, Any]],
        *,
        replace_selection: bool = False,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, int]:
        """Populate or refresh entries from catalog dictionaries without overwriting edits."""
        if not records:
            raise ValueError("Catalog is empty. Prepare or import localization resources first.")
        inserted = 0
        skipped_non_trans = 0
        now = time.time()
        with self.conn:
            if replace_selection:
                self.conn.execute("UPDATE entries SET active=0 WHERE game_id=?", (self.game_id,))
            for r in records:
                category = r.get("category", "general")
                source = r["source"]
                rx = None
                if self.validation_profile is not None:
                    from tamilpatch.core.glossary import compile_token_regex
                    rx = compile_token_regex(self.validation_profile.token_regex)
                ok, _ = is_translatable(source, category, token_re=rx)
                init_status = "untranslated" if ok else "skipped"
                if not ok:
                    skipped_non_trans += 1
                previous = self.conn.execute(
                    "SELECT * FROM entries WHERE id=?", (r["id"],)
                ).fetchone()
                if previous and previous["source"] != source and not (
                    # The game text is our own installed translation: the stored source is the original.
                    previous["translation"]
                    and _same_text(previous["translation"], source)
                ):
                    if previous["translation"]:
                        self.conn.execute(
                            "INSERT INTO entry_history VALUES (?, ?, ?)",
                            (r["id"], now, json.dumps(dict(previous), ensure_ascii=False)),
                        )
                    if previous["translation"] and previous["status"] in HUMAN_STATES:
                        self.conn.execute(
                            """
                            UPDATE entries
                            SET source=?, status='needs_review', updated_at=?,
                                validation_errors='Original game text changed; please review'
                            WHERE id=?
                            """,
                            (source, now, r["id"]),
                        )
                    else:
                        self.conn.execute("DELETE FROM entries WHERE id=?", (r["id"],))
                        previous = None
                if previous:
                    self.conn.execute(
                        """
                        UPDATE entries
                        SET pack=?, category=?, table_name=?, resource=?, label=?, key=?,
                            speaker=?, timing_start_ms=?, timing_end_ms=?, max_bytes=?,
                            metadata_json=?, active=1
                        WHERE id=?
                        """,
                        (
                            r.get("pack", "base"),
                            category,
                            r.get("table", r.get("table_name", "")),
                            r.get("resource", ""),
                            r.get("label", ""),
                            r.get("key", ""),
                            r.get("speaker", ""),
                            r.get("timing_start_ms"),
                            r.get("timing_end_ms"),
                            r.get("max_bytes"),
                            r.get("metadata_json", "{}"),
                            r["id"],
                        ),
                    )
                    continue
                translation = r.get("translation", "")
                cur = self.conn.execute(
                    """
                    INSERT OR IGNORE INTO entries (
                        id, pack, category, table_name, resource, label, key, source,
                        translation, status, validation_errors, model_id, updated_at,
                        active, game_id, platform, speaker, timing_start_ms,
                        timing_end_ms, max_bytes, metadata_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, 1, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        r["id"],
                        r.get("pack", "base"),
                        category,
                        r.get("table", r.get("table_name", "")),
                        r.get("resource", ""),
                        r.get("label", ""),
                        r.get("key", ""),
                        source,
                        translation,
                        "manually_corrected" if translation else init_status,
                        now,
                        r.get("game_id", self.game_id),
                        r.get("platform", self.platform),
                        r.get("speaker", ""),
                        r.get("timing_start_ms"),
                        r.get("timing_end_ms"),
                        r.get("max_bytes"),
                        r.get("metadata_json", "{}"),
                    ),
                )
                if cur.rowcount:
                    inserted += 1
            if metadata:
                self.conn.executemany(
                    "INSERT OR REPLACE INTO metadata VALUES (?, ?)", metadata.items()
                )
        return {
            "inserted": inserted,
            "total": len(records),
            "skipped_non_translatable": skipped_non_trans,
        }

    def cache_get(self, model_id: str, bucket: str, source: str) -> str | None:
        row = self.conn.execute(
            "SELECT translation FROM translation_cache WHERE model_id=? AND context_bucket=? AND source=?",
            (model_id, bucket, source),
        ).fetchone()
        return row["translation"] if row else None

    def cache_put_many(self, items: list[tuple[str, str, str, str]]) -> None:
        if not items:
            return
        now = time.time()
        with self.conn:
            self.conn.executemany(
                """
                INSERT OR REPLACE INTO translation_cache
                    (model_id, context_bucket, source, translation, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(m, b, s, t, now) for m, b, s, t in items],
            )

    def pending_entries(
        self,
        *,
        categories: list[str] | None = None,
        packs: list[str] | None = None,
        tables: list[str] | None = None,
        include_failed: bool = True,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        statuses = ["untranslated"]
        if include_failed:
            statuses.append("failed_validation")
        clauses = ["active=1", f"status IN ({','.join('?' for _ in statuses)})"]
        if self.mode == "tanglish":
            clauses.extend(["resource != ''", "resource NOT LIKE '%|%'", "category != 'internal'"])
        params: list[Any] = list(statuses)
        if categories:
            clauses.append(f"category IN ({','.join('?' for _ in categories)})")
            params.extend(categories)
        if packs:
            clauses.append(f"pack IN ({','.join('?' for _ in packs)})")
            params.extend(packs)
        if tables:
            clauses.append(f"table_name IN ({','.join('?' for _ in tables)})")
            params.extend(tables)
        sql = f"SELECT * FROM entries WHERE {' AND '.join(clauses)} ORDER BY id"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def update_auto_translations(self, updates: list[tuple[str, str, str, str, str]]) -> int:
        """Batch update (translation, status, validation_errors, model_id, id).

        Never overwrites manually_corrected or approved rows.
        """
        if not updates:
            return 0
        now = time.time()
        with self.conn:
            cur = self.conn.executemany(
                """
                UPDATE entries
                SET translation=?, status=?, validation_errors=?, model_id=?, updated_at=?
                WHERE id=? AND active=1 AND status NOT IN ('manually_corrected', 'approved')
                """,
                [(t, st, err, m, now, eid) for t, st, err, m, eid in updates],
            )
            return cur.rowcount

    def set_manual_translation(
        self, entry_id: str, translation: str, *, approve: bool = False
    ) -> list[str]:
        row = self.conn.execute(
            "SELECT source FROM entries WHERE id=? AND active=1", (entry_id,)
        ).fetchone()
        if not row:
            raise KeyError(f"Unknown entry id: {entry_id}")
        errs = self._validate(row["source"], translation) if translation else []
        if errs and self.mode == "tanglish":
            return errs
        if not translation:
            status = "untranslated"
        elif errs:
            status = "failed_validation"
        else:
            status = "approved" if approve else "manually_corrected"
        with self.conn:
            self.conn.execute(
                """
                UPDATE entries
                SET translation=?, status=?, validation_errors=?, updated_at=?, model_id=''
                WHERE id=?
                """,
                (translation, status, "; ".join(errs), time.time(), entry_id),
            )
        return errs

    def count_ready_entries(self) -> int:
        row = self.conn.execute(
            """
            SELECT COUNT(*) FROM entries
            WHERE active=1 AND translation != ''
              AND status IN ('auto_translated', 'needs_review', 'manually_corrected', 'approved')
            """
        ).fetchone()
        return int(row[0]) if row else 0

    def stats(self) -> dict[str, Any]:
        by_status = dict(
            self.conn.execute(
                "SELECT status, COUNT(*) FROM entries WHERE active=1 GROUP BY status"
            ).fetchall()
        )
        by_cat = dict(
            self.conn.execute(
                "SELECT category, COUNT(*) FROM entries WHERE active=1 GROUP BY category"
            ).fetchall()
        )
        total = sum(by_status.values())
        ready = sum(by_status.get(s, 0) for s in READY_STATES)
        cache_count = self.conn.execute("SELECT COUNT(*) FROM translation_cache").fetchone()[0]
        return {
            "total": total,
            "ready": ready,
            "by_status": by_status,
            "by_category": by_cat,
            "cache_entries": cache_count,
        }

    def query_entries(
        self,
        *,
        search: str = "",
        status: str = "",
        category: str = "",
        pack: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where, params = self._entry_filter(search, status, category, pack)
        sql = f"SELECT * FROM entries {where} ORDER BY id LIMIT ? OFFSET ?"
        return [dict(r) for r in self.conn.execute(sql, [*params, int(limit), int(offset)])]

    def count_entries(self, *, search: str = "", status: str = "") -> int:
        where, params = self._entry_filter(search, status)
        return int(self.conn.execute(f"SELECT COUNT(*) FROM entries {where}", params).fetchone()[0])

    @staticmethod
    def _entry_filter(
        search: str, status: str, category: str = "", pack: str = ""
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = ["active=1"]
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if category and category != "all":
            clauses.append("category = ?")
            params.append(category)
        if pack and pack != "all":
            clauses.append("pack = ?")
            params.append(pack)
        if search:
            like = f"%{search}%"
            clauses.append(
                "(source LIKE ? OR translation LIKE ? OR label LIKE ? OR key LIKE ? OR speaker LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        return f"WHERE {' AND '.join(clauses)}", params

    def export_file(
        self,
        out_path: Path | str,
        *,
        only_translated: bool = False,
        categories: list[str] | None = None,
    ) -> int:
        """Export catalog entries to UTF-8-SIG CSV or UTF-8 JSON."""
        clauses: list[str] = ["active=1"]
        params: list[Any] = []
        if only_translated:
            clauses.append(
                "translation != '' AND status IN ('auto_translated','needs_review','manually_corrected','approved')"
            )
        if categories:
            clauses.append(f"category IN ({','.join('?' for _ in categories)})")
            params.extend(categories)
        where = f"WHERE {' AND '.join(clauses)}"
        rows = self.conn.execute(f"SELECT * FROM entries {where} ORDER BY id", params).fetchall()
        records = [
            {
                "id": r["id"],
                "game_id": r["game_id"],
                "platform": r["platform"],
                "pack": r["pack"],
                "category": r["category"],
                "table": r["table_name"],
                "resource": r["resource"],
                "label": r["label"],
                "key": r["key"],
                "speaker": r["speaker"],
                "source": r["source"],
                "translation": r["translation"],
            }
            for r in rows
        ]
        out = Path(out_path)
        if out.suffix.lower() == ".csv":
            buf = io.StringIO(newline="")
            writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(records)
            safe_write_bytes(out, buf.getvalue().encode("utf-8-sig"), overwrite=True)
        else:
            safe_write_bytes(
                out,
                json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8"),
                overwrite=True,
            )
        return len(records)

    def import_translations_file(
        self, path: Path | str, *, approve: bool = False
    ) -> dict[str, int]:
        """Import manual translations from CSV or JSON with strict validation."""
        p = Path(path)
        suffix = p.suffix.lower()
        if suffix == ".csv":
            with win_path(p).open(encoding="utf-8-sig", newline="") as f:
                items = list(csv.DictReader(f))
        elif suffix == ".json":
            items = json.loads(win_path(p).read_text(encoding="utf-8-sig"))
        else:
            raise ValueError("Select a CSV or JSON translation file.")

        updated = 0
        failed = 0
        skipped = 0
        for item in items:
            eid = item.get("id", "")
            text = item.get("translation", "")
            if not eid or not text:
                skipped += 1
                continue
            try:
                errs = self.set_manual_translation(eid, text, approve=approve)
            except KeyError:
                skipped += 1
                continue
            if errs:
                failed += 1
            else:
                updated += 1
        return {"updated": updated, "failed_validation": failed, "skipped": skipped}
