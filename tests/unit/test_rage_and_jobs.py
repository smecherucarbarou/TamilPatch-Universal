"""Unit tests for RDR1 binary codecs, resumable interrupted translation jobs, and optional local RDR1 regression."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import struct
import threading
from typing import Any, Iterator

import pytest

from tamilpatch.core.adapter_api import CatalogEntry
from tamilpatch.core.db import TranslationDB
from tamilpatch.core.pipeline import PreflightBlockedError, UniversalPipeline
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.rage import apply_catalog, clear_resource, localize
from tamilpatch.engines.rage.adapter import Rdr1Ps5Adapter
from tamilpatch.profiles.loader import load_profile
from tamilpatch.translation.jobs import translate_database


def _build_synthetic_st_le() -> bytes:
    """Create a valid 256-byte synthetic RDR1 st-le decoded payload."""
    b = bytearray(256)
    b[12:] = b"\xcd" * (256 - 12)
    tag = 0x50000000
    struct.pack_into(
        "<18I",
        b,
        0,
        0,
        0,
        tag + 12,
        1,
        tag + 28,
        0,
        2,
        tag + 32,
        123,
        tag + 56,
        tag + 44,
        456,
        tag + 64,
        0,
        123,
        tag + 72,
        456,
        tag + 128,
    )
    b[72 : 72 + 12] = b"Hello world\0"
    b[128 : 128 + 7] = b"Datum!\0"
    return bytes(b)


def test_rdr1_rsc05_roundtrip_and_virtual_expansion() -> None:
    raw = _build_synthetic_st_le()
    hdr = bytes.fromhex("5253430501000000010000c0")
    rsc = clear_resource.encode(raw, hdr)
    assert clear_resource.decode(rsc) == raw

    doc = localize.export(raw, "st-le")
    assert len(doc["rows"]) == 2
    doc["rows"][0]["text"] = "Vanakkam ulagam! " * 12  # Forces virtual-page expansion beyond 256 B
    new_raw, new_hdr, _moved, added = apply_catalog.fit_or_expand(raw, hdr, doc)
    assert added > 0
    assert new_hdr != hdr
    repacked = clear_resource.encode(new_raw, new_hdr)
    redecoded = clear_resource.decode(repacked)
    assert localize.export(redecoded, "st-le")["rows"] == doc["rows"]


def test_rdr1_preflight_blocks_build_immediately_when_magic_rdr_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MAGIC_RDR_ZIP", raising=False)
    profile = load_profile("rdr1_ps5_ppsa30528")
    preflight = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    adapter = Rdr1Ps5Adapter(profile, preflight=preflight)
    pipeline = UniversalPipeline(adapter, preflight)

    db_path = tmp_path / "test.sqlite"
    with TranslationDB(db_path) as db:
        db.import_catalog_entries(
            [
                CatalogEntry(
                    id="0x11111111/en/00000001",
                    source="Hello",
                    category="subtitle",
                    resource_path="0x22222222",
                    key="00000001",
                    table_name="0x11111111",
                )
            ]
        )
        from tamilpatch.core.adapter_api import ResourceManifest

        manifest = ResourceManifest(game_id=profile.game_id, root_dir=tmp_path, files=[])
        with pytest.raises(PreflightBlockedError):
            pipeline.build_patch(
                db=db,
                resources=manifest,
                output_dir=tmp_path / "out",
                game_dir=tmp_path / "game",
            )


class _FakeEngine:
    def __init__(self, cancel_after_calls: int | None = None, cancel_ev: threading.Event | None = None) -> None:
        self.model = "gemma-4-e4b"
        self.device = "cpu"
        self.calls = 0
        self.cancel_after_calls = cancel_after_calls
        self.cancel_ev = cancel_ev

    @contextmanager
    def open(self) -> Iterator["_FakeEngine"]:
        yield self

    def generate(self, system: str, items: list[dict[str, Any]], max_tokens: int) -> list[str]:
        self.calls += 1
        if self.cancel_after_calls is not None and self.calls >= self.cancel_after_calls and self.cancel_ev:
            self.cancel_ev.set()
        return [f"Tanglish_{item['line']}" for item in items]


def test_interrupted_translation_job_resumes_and_uses_cache(tmp_path: Path) -> None:
    db_path = tmp_path / "job.sqlite"
    entries = [
        CatalogEntry(id=f"row_{i}", source=f"Line number {i}", category="subtitle", resource_path="f1", key=str(i))
        for i in range(6)
    ]
    # Add a duplicate UI string to verify deduplication cache
    entries.append(CatalogEntry(id="ui_a", source="Save Game", category="ui", resource_path="f1", key="a"))
    entries.append(CatalogEntry(id="ui_b", source="Save Game", category="ui", resource_path="f1", key="b"))

    with TranslationDB(db_path, mode="tanglish") as db:
        db.import_catalog_entries(entries)

        # Run 1: cancel after first batch of 2
        cancel_ev = threading.Event()
        eng1 = _FakeEngine(cancel_after_calls=1, cancel_ev=cancel_ev)
        prog1 = translate_database(db, eng1, batch_size=2, cancel=cancel_ev)
        assert prog1.done == 2
        assert db.count_ready_entries() == 2

        # Run 2: resume remaining 6 rows without re-translating first 2
        eng2 = _FakeEngine()
        prog2 = translate_database(db, eng2, batch_size=2)
        assert prog2.done == 6
        assert db.count_ready_entries() == 8
        assert prog2.cache_hits >= 1


@pytest.mark.skipif(
    not all(
        os.environ.get(k)
        for k in (
            "TAMILPATCH_RDR1_GAME_DIR",
            "TAMILPATCH_RDR1_EXPORTS_DIR",
            "TAMILPATCH_RDR1_DB_PATH",
            "MAGIC_RDR_ZIP",
        )
    ),
    reason="Authorized local RDR1 regression fixtures not configured via environment variables.",
)
def test_local_rdr1_40508_byte_identical_regression(tmp_path: Path) -> None:
    expected_sha = "563ea61688d9dddd7c13245c52c484c35597c56c11e7dc6a31b5bd9349faec91"
    game_dir = Path(os.environ["TAMILPATCH_RDR1_GAME_DIR"])
    exports_dir = Path(os.environ["TAMILPATCH_RDR1_EXPORTS_DIR"])
    src_db = Path(os.environ["TAMILPATCH_RDR1_DB_PATH"])
    shortened = os.environ.get("TAMILPATCH_RDR1_SHORTENED_PATH")

    db_copy = tmp_path / "catalog.sqlite"
    shutil.copy2(src_db, db_copy)

    profile = load_profile("rdr1_ps5_ppsa30528")
    preflight = PreflightEngine(app_dir=tmp_path, config_dir=tmp_path / "cfg")
    adapter = Rdr1Ps5Adapter(profile, preflight=preflight)
    pipeline = UniversalPipeline(adapter, preflight)
    resources = adapter.discover_resources(game_dir, exports_dir=exports_dir)
    with TranslationDB(db_copy, mode="tanglish", validation_profile=profile.validation) as db:
        res = pipeline.build_patch(
            db=db,
            resources=resources,
            output_dir=tmp_path / "out",
            game_dir=game_dir,
            script_mode="tanglish",
            options={"shortened_path": Path(shortened) if shortened else None},
        )
    assert res.verification.ok
    assert res.artifact.applied_rows == 40508
    assert res.artifact.overflow_rows == 0
    assert res.artifact.output_files["build/strings_ps5.rpf"] == expected_sha
