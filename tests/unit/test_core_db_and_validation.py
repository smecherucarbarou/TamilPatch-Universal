"""Unit tests for SQLite v1->v2 migration, token protection, Unicode/long paths, and backup/recovery."""
from __future__ import annotations

from pathlib import Path
import sqlite3

from tamilpatch.core.adapter_api import CatalogEntry
from tamilpatch.core.db import TranslationDB
from tamilpatch.core.glossary import mask_tokens_and_terms, restore_tokens_and_terms
from tamilpatch.core.portability import (
    cleanup_interrupted_builds,
    create_backup,
    restore_backup,
    safe_read_bytes,
    safe_write_bytes,
    win_path,
)
from tamilpatch.core.text_validation import check_subtitle_readability, validate_translation


def test_sqlite_v1_to_v2_migration_preserves_legacy_rdr1_rows(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy_rdr1.sqlite"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE entries (
            id TEXT PRIMARY KEY,
            pack TEXT NOT NULL,
            category TEXT NOT NULL,
            table_name TEXT NOT NULL,
            resource TEXT NOT NULL,
            label TEXT NOT NULL,
            key TEXT NOT NULL,
            source TEXT NOT NULL,
            translation TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'untranslated',
            validation_errors TEXT NOT NULL DEFAULT '',
            model_id TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL DEFAULT 0
        );
        INSERT INTO entries VALUES (
            '0x11111111/en/AABBCCDD', 'base', 'subtitle', '0x11111111', '0x22222222',
            'SUB_01', 'AABBCCDD', 'Open the door.', 'Kadhava thora.', 'approved', '', 'gemma-4-e4b', 12345.0
        );
        """
    )
    conn.commit()
    conn.close()

    with TranslationDB(db_file) as db:
        rows = db.query_entries(limit=10)
        assert len(rows) == 1
        assert rows[0]["translation"] == "Kadhava thora."
        assert rows[0]["status"] == "approved"
        assert rows[0]["game_id"] == "rdr1_ps5_ppsa30528"
        assert rows[0]["platform"] == "ps5"
        assert db.count_ready_entries() == 1

        # Protected rows must NEVER be overwritten by auto translations
        updated = db.update_auto_translations(
            [("Overwritten!", "auto_translated", "", "m", "0x11111111/en/AABBCCDD")]
        )
        assert updated == 0
        assert db.query_entries(limit=10)[0]["translation"] == "Kadhava thora."


def test_csv_and_json_roundtrip_and_token_validation(tmp_path: Path) -> None:
    db_path = tmp_path / "catalog.sqlite"
    entries = [
        CatalogEntry(
            id="file1::1",
            source="Press <ICON_A> to talk to John Marston.",
            category="tutorial",
            resource_path="file1.msg.14",
            key="1",
            label="TUT_01",
        ),
        CatalogEntry(
            id="file1::2",
            source="We have %d bullets left.",
            category="subtitle",
            resource_path="file1.msg.14",
            key="2",
            label="SUB_02",
        ),
    ]
    with TranslationDB(db_path, game_id="re3_remake", platform="pc") as db:
        res = db.import_catalog_entries(entries)
        assert res["inserted"] == 2

        # Broken token must fail validation
        errs = db.set_manual_translation("file1::1", "John Marston kitta pesa press pannunga.")
        assert errs

        # Preserved token succeeds
        ok_errs = db.set_manual_translation(
            "file1::1", "John Marston kitta pesa <ICON_A> press pannunga.", approve=True
        )
        assert not ok_errs

        # Export & re-import CSV and JSON
        csv_path = tmp_path / "export.csv"
        json_path = tmp_path / "export.json"
        assert db.export_file(csv_path, only_translated=True) == 1
        assert db.export_file(json_path, only_translated=False) == 2

        imp = db.import_translations_file(csv_path, approve=True)
        assert imp["updated"] == 1
        assert imp["failed_validation"] == 0


def test_token_masking_and_subtitle_readability() -> None:
    src = "Hey <COLOR FF0000>Jill</COLOR>, grab {0} now!"
    masked, protected = mask_tokens_and_terms(src, {"Jill": "Jill"})
    assert "[TP0]" in masked and "[TP1]" in masked and "[TP2]" in masked and "[TP3]" in masked
    restored = restore_tokens_and_terms("Dei [TP0][TP1][TP2], ippo [TP3] eduthuko!", protected)
    assert restored == "Dei <COLOR FF0000>Jill</COLOR>, ippo {0} eduthuko!"
    assert not validate_translation(src, restored, script_mode="tanglish")

    warnings = check_subtitle_readability("Line one\nLine two\nLine three is too many lines")
    assert any("3 lines" in w for w in warnings)


def test_unicode_paths_long_windows_paths_backup_and_interrupted_build_cleanup(tmp_path: Path) -> None:
    # Unicode directory names (Tamil + accented Latin)
    uni_dir = tmp_path / "தமிழ்_காப்பகம்_éàü"
    uni_file = uni_dir / "test_data.txt"
    safe_write_bytes(uni_file, b"hello-unicode", overwrite=True)
    assert safe_read_bytes(uni_file) == b"hello-unicode"

    # Long Windows path (> 250 characters)
    deep = tmp_path
    for i in range(12):
        deep = deep / f"nested_long_folder_segment_{i:02d}_abcdefghij"
    long_file = deep / "payload.bin"
    assert len(str(long_file)) > 240
    safe_write_bytes(long_file, b"long-path-ok", overwrite=True)
    assert safe_read_bytes(long_file) == b"long-path-ok"

    # Backup and verified recovery
    backup_dir = create_backup([uni_file], tmp_path / "backups", label="unit")
    safe_write_bytes(uni_file, b"modified-after-backup", overwrite=True)
    assert safe_read_bytes(uni_file) == b"modified-after-backup"
    restore_backup(backup_dir)
    assert safe_read_bytes(uni_file) == b"hello-unicode"

    # Interrupted build cleanup
    out_root = tmp_path / "builds"
    incomplete = out_root / "build_interrupted"
    safe_write_bytes(incomplete / ".building", b"in-progress", overwrite=True)
    complete = out_root / "build_complete"
    safe_write_bytes(complete / ".building", b"leftover", overwrite=True)
    safe_write_bytes(complete / "verified.json", b"{}", overwrite=True)

    removed = cleanup_interrupted_builds(out_root)
    assert removed == 1
    assert not win_path(incomplete).exists()
    assert win_path(complete).exists()
