"""Regression tests: user translations survive, builds are honest, and downloads and jobs recover."""
from __future__ import annotations

from contextlib import contextmanager
from functools import partial
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
from typing import Any, Iterator

import pytest

from tamilpatch.core.db import TranslationDB, inspect_translation_db
from tamilpatch.core.glossary import restore_tokens_and_terms
from tamilpatch.core.pipeline import UniversalPipeline
from tamilpatch.core.portability import backup_sqlite_db, default_app_dir
from tamilpatch.core.text_validation import validate_translation
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.registry import create_adapter
from tamilpatch.engines.re_engine.codec import build_synthetic_msg
from tamilpatch.engines.re_engine.pak import write_kpka_v4_patch_pak
from tamilpatch.profiles.loader import list_profiles, load_profile
from tamilpatch.translation import models
from tamilpatch.translation.jobs import translate_database
from tamilpatch.translation.styles import STYLE_PRESETS

RE3 = load_profile("re3_remake")


def _game(tmp_path: Path, text: str = "Open the door.") -> Path:
    game = tmp_path / "game"
    game.mkdir(exist_ok=True)
    msg = build_synthetic_msg(
        version=17, entries=[{"name": "c01_a", "langs": {1: text}}, {"name": "c01_b", "langs": {1: "We must leave now."}}]
    )
    write_kpka_v4_patch_pak(game / "re_chunk_000.pak", [(1, 2, msg)])
    return game


def _pipeline(tmp_path: Path) -> UniversalPipeline:
    return UniversalPipeline(create_adapter(RE3), PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg"))


def _db(path: Path) -> TranslationDB:
    return TranslationDB(path, game_id="re3_remake", validation_profile=RE3.validation)


def _by_source(db: TranslationDB) -> dict[str, dict[str, Any]]:
    return {r["source"]: r for r in db.query_entries(limit=-1)}


def test_reprepare_with_own_patch_installed_keeps_translations(tmp_path: Path) -> None:
    game, pipe = _game(tmp_path), _pipeline(tmp_path)
    with _db(tmp_path / "c.sqlite") as db:
        resources, _ = pipe.prepare_catalog(game, db)
        assert not db.set_manual_translation(_by_source(db)["Open the door."]["id"], "Kadhava thora.", approve=True)
        built = pipe.build_patch(db=db, resources=resources, output_dir=tmp_path / "out")
        (name,) = built.artifact.output_files
        shutil.copy(tmp_path / "out" / name, game)

        resources, _ = pipe.prepare_catalog(game, db, replace_selection=True)
        row = _by_source(db)["Open the door."]
        assert (row["translation"], row["status"]) == ("Kadhava thora.", "approved")
        assert resources.metadata["ignored_patches"] == [name]


def test_changed_game_text_keeps_human_translation_for_review(tmp_path: Path) -> None:
    pipe = _pipeline(tmp_path)
    with _db(tmp_path / "c.sqlite") as db:
        pipe.prepare_catalog(_game(tmp_path), db)
        db.set_manual_translation(_by_source(db)["Open the door."]["id"], "Kadhava thora.")
        pipe.prepare_catalog(_game(tmp_path, "Open the gate."), db)
        row = _by_source(db)["Open the gate."]
        assert (row["translation"], row["status"]) == ("Kadhava thora.", "needs_review")
        # Reading our own translation back must not turn it into the "original" text.
        pipe.prepare_catalog(_game(tmp_path, "Kadhava thora."), db)
        assert _by_source(db)["Open the gate."]["translation"] == "Kadhava thora."


def test_changing_the_source_folder_does_not_mix_catalogs(tmp_path: Path) -> None:
    game, pipe = _game(tmp_path), _pipeline(tmp_path)
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "x.msg.17").write_bytes(build_synthetic_msg(version=17, entries=[{"name": "c01_a", "langs": {1: "Open the door."}}]))
    with _db(tmp_path / "c.sqlite") as db:
        pipe.prepare_catalog(game, db, replace_selection=True)
        pipe.prepare_catalog(loose, db, replace_selection=True)
        assert db.stats()["total"] == 1


def test_build_without_usable_translations_fails_and_leaves_nothing(tmp_path: Path) -> None:
    game, pipe = _game(tmp_path), _pipeline(tmp_path)
    with _db(tmp_path / "c.sqlite") as db:
        resources, _ = pipe.prepare_catalog(game, db)
        with pytest.raises(ValueError, match="no finished translations"):
            pipe.build_patch(db=db, resources=resources, output_dir=tmp_path / "out")
        db.set_manual_translation(_by_source(db)["Open the door."]["id"], "Kadhava thora.")
        with pytest.raises(ValueError, match="outside the game folder"):
            pipe.build_patch(db=db, resources=resources, output_dir=game / "out")


def test_failed_build_can_be_retried_in_the_same_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tamilpatch.engines.re_engine.adapter as adapter_module

    game, pipe = _game(tmp_path), _pipeline(tmp_path)
    with _db(tmp_path / "c.sqlite") as db:
        resources, _ = pipe.prepare_catalog(game, db)
        db.set_manual_translation(_by_source(db)["Open the door."]["id"], "Kadhava thora.")
        with monkeypatch.context() as m:
            m.setattr(adapter_module, "write_kpka_v4_patch_pak", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
            with pytest.raises(OSError, match="disk full"):
                pipe.build_patch(db=db, resources=resources, output_dir=tmp_path / "out")
        assert pipe.build_patch(db=db, resources=resources, output_dir=tmp_path / "out").verification.ok


def test_only_catalogs_of_the_selected_game_can_be_loaded(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "other.db") as conn:
        conn.execute("CREATE TABLE foo(a)")
    conn.close()
    with pytest.raises(ValueError, match="not a TamilPatch"):
        inspect_translation_db(tmp_path / "other.db", "re3_remake")
    (tmp_path / "text.db").write_text("this is not a database at all" * 50)
    with pytest.raises(ValueError):
        inspect_translation_db(tmp_path / "text.db", "re3_remake")
    with _db(tmp_path / "re3.sqlite") as db:
        db.import_catalog_records([{"id": "1", "source": "Hello there", "translation": "Vanakkam"}])
    assert inspect_translation_db(tmp_path / "re3.sqlite", "re3_remake") == {"total": 1, "ready": 1}
    with pytest.raises(ValueError, match="no entries for this game"):
        inspect_translation_db(tmp_path / "re3.sqlite", "rdr1_ps5_ppsa30528")


def test_loading_a_catalog_is_not_undone_by_a_leftover_wal(tmp_path: Path) -> None:
    src = str(Path(__file__).resolve().parents[2] / "src")
    crash = (
        "import sys,os; sys.path.insert(0, sys.argv[1]); from tamilpatch.core.db import TranslationDB\n"
        "TranslationDB(sys.argv[2]).import_catalog_records([{'id': f'old{i}', 'source': 'Old text ' * 9} for i in range(2000)])\n"
        "os._exit(1)"
    )
    active = tmp_path / "active.sqlite"
    subprocess.run([sys.executable, "-c", crash, src, str(active)], timeout=60)
    assert (tmp_path / "active.sqlite-wal").stat().st_size > 0
    with _db(tmp_path / "new.sqlite") as db:
        db.import_catalog_records([{"id": "new", "source": "New text"}])
    backup_sqlite_db(tmp_path / "new.sqlite", active)
    with _db(active) as db:
        assert [r["id"] for r in db.query_entries(limit=-1)] == ["new"]


def test_names_may_move_but_engine_tokens_may_not() -> None:
    assert restore_tokens_and_terms("[TP1] kitta [TP0] kudu", ["Jill", "Carlos"]) == "Carlos kitta Jill kudu"
    for bad in ("[TP0] kudu", "[TP0] [TP0] [TP1]"):
        with pytest.raises(ValueError):
            restore_tokens_and_terms(bad, ["Jill", "Carlos"])
    swapped = restore_tokens_and_terms("[TP1]Odu[TP0]", ["<B>", "</B>"])
    assert validate_translation("<B>Run</B>", swapped)


class _SlowEngine:
    model, device = "gemma-4-e4b", "cpu"

    def __init__(self, slow: str) -> None:
        self.slow = slow

    @contextmanager
    def open(self) -> Iterator["_SlowEngine"]:
        yield self

    def generate(self, _system: str, items: list[dict[str, Any]], _max_tokens: int) -> list[str]:
        if any(self.slow in i["line"] for i in items):
            raise TimeoutError("timed out")
        return ["Sari da" for _ in items]


def test_one_slow_row_does_not_stop_the_translation_job(tmp_path: Path) -> None:
    with TranslationDB(tmp_path / "j.sqlite") as db:
        db.import_catalog_records([{"id": str(i), "source": f"Line {w}", "resource": "r"} for i, w in enumerate(["one", "two", "slow", "four"])])
        prog = translate_database(db, _SlowEngine("slow"))
        assert (prog.done, prog.failures) == (4, 1)
        assert db.count_ready_entries() == 3


class _RangeHandler(BaseHTTPRequestHandler):
    def __init__(self, payload: bytes, ranges: list[str | None], *args: Any) -> None:
        self.payload, self.ranges = payload, ranges
        super().__init__(*args)

    def do_GET(self) -> None:
        rng = self.headers.get("Range")
        self.ranges.append(rng)
        start = int(rng.removeprefix("bytes=").rstrip("-")) if rng else 0
        self.send_response(416 if start >= len(self.payload) else 206 if rng else 200)
        body = self.payload[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        pass


def test_download_cancel_resume_and_corruption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    payload = os.urandom(3 << 20)
    sha = hashlib.sha256(payload).hexdigest()
    ranges: list[str | None] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_RangeHandler, payload, ranges))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url, dest = f"http://127.0.0.1:{server.server_port}/m", tmp_path / "m.gguf"
    try:
        cancel = threading.Event()
        with pytest.raises(models.DownloadCancelled):
            models._download_verified(url, dest, sha, lambda _m, done, _t: cancel.set() if done else None, cancel=cancel)
        assert not dest.exists()
        kept = (tmp_path / "m.gguf.part").stat().st_size
        assert 0 < kept < len(payload)

        models._download_verified(url, dest, sha)
        assert ranges[-1] == f"bytes={kept}-"
        assert dest.read_bytes() == payload

        dest.unlink()
        (tmp_path / "m.gguf.part").write_bytes(b"x" * len(payload))  # stale and already full size
        models._download_verified(url, dest, sha)
        assert dest.read_bytes() == payload

        with pytest.raises(ValueError, match="checksum"):
            models._download_verified(url, tmp_path / "bad.gguf", "0" * 64)
        assert not list(tmp_path.glob("bad.gguf*"))
    finally:
        server.shutdown()
        server.server_close()


def test_pinned_hashes_are_complete_and_native_tamil_is_gone() -> None:
    hashes = [m.sha256 for m in models.MODELS.values()] + [s for d in models.LLAMA_CPP_ARCHIVES.values() for s in d.values()]
    assert all(len(h) == 64 and int(h, 16) for h in hashes)
    assert {s.script_mode for s in STYLE_PRESETS.values()} == {"tanglish"}
    assert all(p.supported_scripts == ("tanglish",) for p in list_profiles())


def test_portable_app_finds_its_folder_from_any_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "portable" / "TamilPatchUniversal.exe"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert default_app_dir() == (tmp_path / "portable").resolve()
