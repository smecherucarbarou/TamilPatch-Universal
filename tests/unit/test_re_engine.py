"""Unit and round-trip tests for the RE Engine localization backend (REMSG_Converter)."""
from __future__ import annotations

from pathlib import Path
import struct

import pytest

from tamilpatch.core.db import TranslationDB
from tamilpatch.core.pipeline import UniversalPipeline
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.re_engine.adapter import REEngineAdapter
from tamilpatch.engines.re_engine.codec import build_synthetic_msg, read_msg_bytes
from tamilpatch.profiles.loader import load_profile


def _create_re3_fixture_dir(root: Path) -> Path:
    msg14 = build_synthetic_msg(
        version=14,
        attribute_headers=[
            {"name": "Speaker", "valueType": 2},
            {"name": "Priority", "valueType": 0},
        ],
        entries=[
            {
                "name": "sub_intro_001",
                "sound_id": 1001,
                "langs": {0: "逃げて、ジル！", 1: "Run, <COLOR FF0000>Jill</COLOR>!"},
                "attributes": ["Carlos", 10],
            },
            {
                "name": "sub_intro_002",
                "sound_id": 1002,
                "langs": {0: "ここは危険だ。", 1: "We can't stay in Raccoon City."},
                "attributes": ["Jill", 20],
            },
        ],
    )
    msg20 = build_synthetic_msg(
        version=20,
        entries=[
            {
                "name": "ui_item_herb",
                "sound_id": 0,
                "langs": {1: "Green Herb\r\nRestores {0}% health."},
            }
        ],
    )
    sub_dir = root / "natives" / "STM" / "Message" / "Subtitle"
    sub_dir.mkdir(parents=True, exist_ok=True)
    (sub_dir / "intro.msg.14").write_bytes(msg14)
    ui_dir = root / "natives" / "STM" / "Message" / "UI"
    ui_dir.mkdir(parents=True, exist_ok=True)
    (ui_dir / "items.msg.20").write_bytes(msg20)
    return root


def _as_stock(pak: Path) -> None:
    """Give synthetic archives the per-entry checksums that real game archives have."""
    data = bytearray(pak.read_bytes())
    for n in range(struct.unpack_from("<I", data, 8)[0]):
        struct.pack_into("<Q", data, 16 + n * 48 + 40, 1)
    pak.write_bytes(data)


def test_re_engine_detect_import_lossless_and_semantic_roundtrip(tmp_path: Path) -> None:
    fixture_dir = _create_re3_fixture_dir(tmp_path / "re3_exports")
    profile = load_profile("re3_remake")
    preflight = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    adapter = REEngineAdapter(profile)
    pipeline = UniversalPipeline(adapter, preflight)

    # Zero external build dependencies required (zero-model build path!)
    assert adapter.required_dependencies("build_existing") == []

    det = adapter.detect(fixture_dir)
    assert det.ok
    assert det.platform == "pc"

    db_path = tmp_path / "re3.sqlite"
    with TranslationDB(db_path, mode="tanglish", game_id="re3_remake", platform="pc", validation_profile=profile.validation) as db:
        resources, stats = pipeline.prepare_catalog(fixture_dir, db)
        assert stats["total"] == 3

        rows = db.query_entries(limit=10)
        by_label = {r["label"]: r for r in rows}
        assert by_label["sub_intro_001"]["speaker"] == "Carlos"
        assert by_label["sub_intro_001"]["category"] == "subtitle"
        assert by_label["ui_item_herb"]["category"] == "item"

        # Lossless no-edit build (include_unchanged=True) preserves exact bytes
        noop_out = tmp_path / "build_noop"
        noop_res = pipeline.build_patch(
            db=db,
            resources=resources,
            output_dir=noop_out,
            script_mode="tanglish",
            options={"include_unchanged": True},
        )
        assert noop_res.verification.ok
        orig_bytes = (fixture_dir / "natives/STM/Message/Subtitle/intro.msg.14").read_bytes()
        out_bytes = (noop_out / "natives/STM/Message/Subtitle/intro.msg.14").read_bytes()
        assert orig_bytes == out_bytes

        # Translate two entries (preserving RE Engine tags) and leave one untouched
        assert not db.set_manual_translation(
            by_label["sub_intro_001"]["id"], "Odu, <COLOR FF0000>Jill</COLOR>!", approve=True
        )
        assert not db.set_manual_translation(
            by_label["ui_item_herb"]["id"], "Green Herb\r\n{0}% health thirumba varum.", approve=True
        )

        # Build #1
        out1 = tmp_path / "build_v1"
        res1 = pipeline.build_patch(db=db, resources=resources, output_dir=out1, script_mode="tanglish")
        assert res1.verification.ok
        assert res1.artifact.applied_rows == 2
        assert res1.artifact.rejected_rows == 0

        # Verify Japanese language slot (0) and attributes were preserved untouched!
        parsed14 = read_msg_bytes((out1 / "natives/STM/Message/Subtitle/intro.msg.14").read_bytes())
        assert parsed14.entrys[0].langs[0] == "逃げて、ジル！"
        assert parsed14.entrys[0].langs[1] == "Odu, <COLOR FF0000>Jill</COLOR>!"
        assert parsed14.entrys[0].attributes == ["Carlos", 10]
        assert parsed14.entrys[1].langs[1] == "We can't stay in Raccoon City."

        # Repeated build into existing output folder must fail safely
        with pytest.raises(FileExistsError):
            pipeline.build_patch(db=db, resources=resources, output_dir=out1, script_mode="tanglish")

        # Repeated build into a fresh output folder produces identical output SHA-256
        out2 = tmp_path / "build_v2"
        res2 = pipeline.build_patch(db=db, resources=resources, output_dir=out2, script_mode="tanglish")
        assert res2.verification.ok
        assert res2.artifact.output_files == res1.artifact.output_files


@pytest.mark.parametrize("version", [12, 14, 17, 20, 22, 23, 0x04030111])
def test_re_engine_synthetic_codec_all_modern_versions(version: int) -> None:
    raw = build_synthetic_msg(
        version=version,
        entries=[
            {"name": "msg_test_01", "langs": {1: "Hello RE Engine"}},
            {"name": "msg_test_02", "langs": {1: "Stay alert, <COLOR FF0000>{0}</COLOR>!"}},
        ],
    )
    parsed = read_msg_bytes(raw)
    assert parsed.version == version
    assert len(parsed.entrys) == 2
    assert parsed.entrys[0].langs[1] == "Hello RE Engine"
    assert parsed.entrys[1].langs[1] == "Stay alert, <COLOR FF0000>{0}</COLOR>!"


def test_re_engine_kpka_v4_pak_discovery_and_additive_patch_build(tmp_path: Path) -> None:
    from tamilpatch.engines.re_engine.pak import read_pak_toc, write_kpka_v4_patch_pak

    game_dir = tmp_path / "re3_game"
    game_dir.mkdir()
    (game_dir / "eboot.bin").write_bytes(b"synthetic-marker")

    msg_v17 = build_synthetic_msg(
        version=17,
        entries=[
            {"name": "Mes_Sys_001", "langs": {0: "はい", 1: "Yes"}},
            {"name": "Mes_Sys_002", "langs": {0: "いいえ", 1: "No"}},
        ],
    )
    msg_nextgen = build_synthetic_msg(
        version=0x04030111,
        entries=[
            {"name": "Mes_Boot_001", "langs": {0: "確認中", 1: "Checking add-ons.\r\nDo not turn off the console."}},
            {"name": "Mes_Tut_001", "langs": {0: "ヒント", 1: "Press <ICON DECIDE> to <COL FILE_EMP>confirm</COLOR>."}},
        ],
    )

    # Create synthetic base pak + patch_001.pak
    write_kpka_v4_patch_pak(game_dir / "re_chunk_000.pak", [(0x11111111, 0xAAAAAAAA, msg_v17)])
    write_kpka_v4_patch_pak(game_dir / "re_chunk_000.pak.patch_001.pak", [(0x22222222, 0x55555555, msg_nextgen)])
    _as_stock(game_dir / "re_chunk_000.pak.patch_001.pak")

    profile = load_profile("re3_remake")
    preflight = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    adapter = REEngineAdapter(profile)
    pipeline = UniversalPipeline(adapter, preflight)

    det = adapter.detect(game_dir)
    assert det.ok
    assert det.platform == "ps5"

    db_path = tmp_path / "re3_pak.sqlite"
    with TranslationDB(db_path, mode="tanglish", game_id="re3_remake", platform="ps5", validation_profile=profile.validation) as db:
        resources, stats = pipeline.prepare_catalog(game_dir, db)
        assert stats["total"] == 4

        rows = {r["label"]: r for r in db.query_entries(limit=20)}
        assert not db.set_manual_translation(rows["Mes_Sys_001"]["id"], "Aama", approve=True)
        assert not db.set_manual_translation(
            rows["Mes_Boot_001"]["id"],
            "Add-ons check panrom.\r\nConsole-a off pannadheenga.",
            approve=True,
        )
        assert not db.set_manual_translation(
            rows["Mes_Tut_001"]["id"],
            "<ICON DECIDE> press panni <COL FILE_EMP>confirm</COLOR> pannunga.",
            approve=True,
        )

        out_dir = tmp_path / "pak_build"
        res = pipeline.build_patch(db=db, resources=resources, output_dir=out_dir, script_mode="tanglish")
        assert res.verification.ok
        assert res.artifact.applied_rows == 3
        assert "re_chunk_000.pak.patch_002.pak" in res.artifact.output_files

        # Verify TOC is sorted by (hash_upper, hash_lower) for RE Engine binary search
        _, toc = read_pak_toc(out_dir / "re_chunk_000.pak.patch_002.pak")
        assert [(e.hash_upper, e.hash_lower) for e in toc] == [(0x55555555, 0x22222222), (0xAAAAAAAA, 0x11111111)]


def test_re_engine_classification_precedence_and_source_native_unicode(tmp_path: Path) -> None:
    from tamilpatch.core.text_validation import validate_translation
    from tamilpatch.engines.re_engine.adapter import _infer_category
    from tamilpatch.engines.re_engine.pak import write_kpka_v4_patch_pak

    # Accurate real-RE3 category inference
    assert _infer_category("pak/x.msg.17", "c03_npc_0100", "<TIME 1.0,2.0>Watch out!") == "subtitle"
    assert _infer_category("pak/x.msg.17", "c00_mv_0000", "Opening scene") == "subtitle"
    assert _infer_category("pak/x.msg.17", "c03_pl2000_0010", "These must be the supplies.") == "dialogue"
    assert _infer_category("pak/x.msg.17", "StaffRoll_Capcom_001", "Directors") == "credits"
    assert _infer_category("pak/x.msg.17", "Mes_Sys_Option_SubtitleSize", "<COLOR FF0000>#Rejected#</COLOR>") == "internal"
    assert _infer_category("pak/x.msg.17", "Tips_death06_00", "Hunter γ (Gamma)") == "tutorial"
    assert _infer_category("pak/x.msg.17", "Map_st03_0613_01", "Lab") == "map"
    assert _infer_category("pak/x.msg.17", "emo_pl2000_em3400_0300", "Keep your distance Jill...") == "dialogue"
    assert _infer_category("pak/x.msg.17", "common_pl9000_0000", "S.T.A.R.S. ...") == "dialogue"
    assert _infer_category("pak/x.msg.17", "GameHelp_03_Task_05", "Lure Nemesis away from the subway station") == "objective"

    # Source-native Unicode preserved; hallucinated foreign chars still rejected!
    assert not validate_translation("Hunter γ (Gamma)", "Hunter γ (Gamma) kitta jaakiradhai!")
    assert not validate_translation("Change weapon ←", "Weapon maathu ←")
    assert validate_translation("Hello world", "Hello \u200c world")  # hallucinated ZWNJ rejected
    assert validate_translation("Hello world", "Hello ন world")  # hallucinated Bengali rejected

    # Cross-version GUID precedence: 0x04030111 wins over v17 in catalog stats while mirroring edits to both
    shared_guid = "11111111-2222-3333-4444-555555555555"
    game_dir = tmp_path / "re3_dup"
    game_dir.mkdir()
    msg17 = build_synthetic_msg(version=17, entries=[{"guid": shared_guid, "name": "c01_pl2000_0001", "langs": {1: "Old text"}}])
    msg_ng = build_synthetic_msg(version=0x04030111, entries=[{"guid": shared_guid, "name": "c01_pl2000_0001", "langs": {1: "Updated text"}}])
    write_kpka_v4_patch_pak(game_dir / "re_chunk_000.pak", [(0x10000001, 0x10000000, msg17)])
    write_kpka_v4_patch_pak(game_dir / "re_chunk_000.pak.patch_001.pak", [(0x20000001, 0x20000000, msg_ng)])
    _as_stock(game_dir / "re_chunk_000.pak.patch_001.pak")

    profile = load_profile("re3_remake")
    adapter = REEngineAdapter(profile)
    resources = adapter.discover_resources(game_dir)
    catalog = adapter.import_catalog(resources)
    assert len(catalog) == 1
    assert catalog[0].source == "Updated text"
    assert catalog[0].category == "dialogue"
    assert resources.metadata["superseded_entries_deduplicated"] == 1
