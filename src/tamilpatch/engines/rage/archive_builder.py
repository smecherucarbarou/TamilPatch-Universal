"""RDR1 PS5 string table patcher and RPF6 archive builder using preflight-verified tools."""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import Any
import zipfile

from tamilpatch.core.db import PROTECTED_STATES
from tamilpatch.core.portability import (
    safe_mkdir,
    safe_write_bytes,
    sha256_bytes,
    sha256_file,
    win_path,
)
from tamilpatch.dependencies.specs import MAGIC_RDR_SHA256
from tamilpatch.engines.rage import apply_catalog, clear_resource, localize
from tamilpatch.engines.rage.catalog import fingerprint
from tamilpatch.engines.rage.ps5_strings import check

STOCK_RPF_PINS = {
    "strings_ps5.rpf": "63b99641c72efffc0fb2eef2aa10b2fc405549775a6f9fab84cc373a33439116",
    "flash.rpf": "57b9556c2e21f0dd8ac759eed87a67350c06424f7f7172924f2f5cebb596a6db",
}

MAGIC_RDR_RUNTIME_ENTRIES = (
    "MagicRDR.exe",
    "Assemblies/PikIO.dll",
    "Assemblies/ICSharpCode.SharpZipLib.dll",
    "Assemblies/Zstandard.Net.dll",
    "Assemblies/libzstd.dll",
    "Assemblies/System.Buffers.dll",
)


def rpf_debug_tail(path: Path) -> tuple[int, int, str]:
    with win_path(path).open("rb") as f:
        header = f.read(16)
        magic, count, units, tag = struct.unpack(">4I", header)
        check(magic == 0x52504636 and tag == 0xFFFFFFFD and units > 0, "Invalid RPF6 header")
        f.seek(units * 8)
        data = f.read()
        check(bool(data), "Missing RPF6 debug region")
        return count, len(data), sha256_bytes(data)


def extract_magic_rdr_runtime(magic_zip_path: Path, out_dir: Path) -> None:
    """Extract required Magic-RDR runtime assemblies after verifying pinned SHA-256."""
    actual = sha256_file(magic_zip_path)
    check(actual == MAGIC_RDR_SHA256, f"Unexpected Magic-RDR ZIP checksum: {actual}")
    safe_mkdir(out_dir)
    with zipfile.ZipFile(win_path(magic_zip_path)) as zf:
        for entry in MAGIC_RDR_RUNTIME_ENTRIES:
            safe_write_bytes(out_dir / Path(entry).name, zf.read(entry), overwrite=True)


def patch_strings(
    encoded_entries: list[dict[str, Any]],
    out_dir: Path,
    *,
    strings_root: Path,
    signatures: dict[str, str] | None = None,
    best_effort: bool = True,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Patch all affected UTF-16LE segmented tables and UTF-8 RSC05 companions."""
    signatures = signatures or {}
    pending: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    for e in encoded_entries:
        table = e["table"]
        resource = e["resource"]
        check("|" not in resource, f"Ambiguous companion for {e.get('label', e['key'])}")
        cat = e.get("category", "review")
        pack = e.get("pack", "base")
        is_auto = e.get("status", "auto_translated") not in PROTECTED_STATES
        cat_prio = apply_catalog.CATEGORY_PRIORITY.get(cat, 14)
        pack_penalty = 0 if pack == "base" else 20
        pending[(table, resource)][e["key"]] = {
            "source": e["source"],
            "text": e["pua"] if "pua" in e else e["translation"],
            "priority": (0 if not is_auto else 1, pack_penalty + cat_prio, e["key"]),
        }

    staged_files: list[str] = []
    changes: list[dict[str, Any]] = []
    skipped_overflow: list[dict[str, Any]] = []
    items_list = sorted(pending.items())
    total_pairs = len(items_list)

    for idx_pair, ((table, resource), edits) in enumerate(items_list, 1):
        if progress_cb and (idx_pair == 1 or idx_pair % 25 == 0 or idx_pair == total_pairs):
            progress_cb(idx_pair, total_pairs, table)
        src_table = win_path(strings_root / table).read_bytes()
        src_rsc = win_path(strings_root / resource).read_bytes()
        if table in signatures:
            check(sha256_bytes(src_table) == signatures[table], f"table drift: {table}")
        if resource in signatures:
            check(sha256_bytes(src_rsc) == signatures[resource], f"resource drift: {resource}")

        raw_rsc = clear_resource.decode(src_rsc)
        seg_doc = localize.export(src_table, "ps5-segments")
        rsc_doc = localize.export(raw_rsc, "st-le")

        applied_edits = {k: (v["source"], v["text"]) for k, v in edits.items()}
        if best_effort:
            kind_rsc, flags_rsc = struct.unpack_from("<II", src_rsc, 4)
            can_expand = kind_rsc == 1 and (flags_rsc >> 30) == 3 and not (flags_rsc & 0x3FFF8000)
            if not can_expand:
                selected_keys, overflow_items, avail = apply_catalog.plan_resource_fit(raw_rsc, edits)
                for item in overflow_items:
                    skipped_overflow.append(
                        {
                            "table": table,
                            "resource": resource,
                            "key": item["key"],
                            "needed": item["needed"],
                            "avail": avail,
                            "slot": item["slot"],
                            "delta": item["delta"],
                        }
                    )
                applied_edits = {k: (edits[k]["source"], edits[k]["text"]) for k in selected_keys}
                if not applied_edits:
                    continue

        for doc, is_seg in [(seg_doc, True), (rsc_doc, False)]:
            found = []
            for row in doc["rows"]:
                k = row["id"].split(":")[-1]
                if k in applied_edits and (not is_seg or row["id"].startswith("0:")):
                    expected_src, new_val = applied_edits[k]
                    check(row["text"] == expected_src, f"source mismatch for {table}:{k}")
                    row["text"] = new_val
                    found.append(k)
            check(sorted(found) == sorted(applied_edits), f"key multiplicity mismatch in {table}")

        packed_seg = localize.restore(src_table, seg_doc)
        check(
            localize.export(packed_seg, "ps5-segments")["rows"] == seg_doc["rows"],
            f"segment readback drift: {table}",
        )
        new_rsc_raw, new_rsc_hdr, moved, _ = apply_catalog.fit_or_expand(
            raw_rsc, src_rsc[:12], rsc_doc
        )
        packed_rsc = clear_resource.encode(new_rsc_raw, new_rsc_hdr)
        check(
            fingerprint([r for r in seg_doc["rows"] if r["id"].startswith("0:")])
            == fingerprint(rsc_doc["rows"]),
            f"companion fingerprint divergence: {table} vs {resource}",
        )

        safe_write_bytes(out_dir / "strings" / table, packed_seg, overwrite=True)
        safe_write_bytes(out_dir / "strings" / resource, packed_rsc, overwrite=True)
        staged_files.extend([table, resource])
        changes.append(
            {
                "table": table,
                "resource": resource,
                "keys": sorted(applied_edits),
                "moved_count": len(moved),
            }
        )

    return {
        "staged_strings": staged_files,
        "changes": changes,
        "applied_rows": sum(len(c["keys"]) for c in changes),
        "skipped_overflow_count": len(skipped_overflow),
        "skipped_overflow": skipped_overflow,
    }


def _require_success(proc: subprocess.CompletedProcess[bytes], tool: str) -> None:
    if proc.returncode:
        output = (proc.stdout + proc.stderr).decode(errors="replace").strip()
        raise RuntimeError(f"{tool} failed (exit code {proc.returncode}): {output[-600:] or 'no output'}")


def build_archives(
    build_dir: Path,
    game_dir: Path,
    archive_pairs: dict[str, list[tuple[Path, Path]]],
    *,
    magic_rdr_zip: Path,
    csc_exe: Path,
) -> dict[str, Any]:
    """Rebuild RPF6 archives via preflight-verified Magic-RDR + csc.exe with full readback verification."""
    build_dir = build_dir.resolve()
    safe_mkdir(build_dir)
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _needs_short_stage(paths: list[Path]) -> bool:
        return any(len(str(p)) >= 180 or not str(p).isascii() for p in paths)

    rpf_base = game_dir / "game"
    cs_src = Path(__file__).resolve().parent / "cs" / "MagicRoundtrip.cs"
    check(win_path(cs_src).is_file(), f"Missing bridge source: {cs_src}")

    all_paths = [build_dir, rpf_base, cs_src]
    for rpf_name, pairs in archive_pairs.items():
        all_paths.append(rpf_base / rpf_name)
        for orig, repl in pairs:
            all_paths.extend([orig.resolve(), repl.resolve()])

    use_temp = _needs_short_stage(all_paths)
    rpf_summary: dict[str, Any] = {}

    with tempfile.TemporaryDirectory(prefix="tp-rpf-") as tmp_root:
        work_dir = Path(tmp_root) if use_temp else build_dir
        extract_magic_rdr_runtime(magic_rdr_zip, work_dir)
        cs_arg = cs_src
        if use_temp:
            cs_copy = work_dir / "MagicRoundtrip.cs"
            shutil.copy2(win_path(cs_src), cs_copy)
            cs_arg = cs_copy

        csc = subprocess.run(
            [
                str(csc_exe),
                "/nologo",
                "/platform:x86",
                "/r:MagicRDR.exe",
                "/r:PikIO.dll",
                "/out:round.exe",
                str(cs_arg),
            ],
            cwd=str(work_dir),
            creationflags=no_window,
            capture_output=True,
        )
        _require_success(csc, "C# compiler")

        for rpf_name, pairs in archive_pairs.items():
            src = (rpf_base / rpf_name).resolve()
            check(win_path(src).exists(), f"Missing stock archive: {src}")
            check(sha256_file(src) == STOCK_RPF_PINS[rpf_name], f"Stock archive checksum drift: {rpf_name}")

            if use_temp:
                src_arg = work_dir / f"in_{rpf_name}"
                shutil.copy2(win_path(src), src_arg)
                dst_arg = work_dir / rpf_name
                stage_lines = []
                for idx_p, (orig, repl) in enumerate(pairs):
                    o_dst = work_dir / "o" / f"{idx_p:05d}_{orig.name}"
                    r_dst = work_dir / "r" / f"{idx_p:05d}_{repl.name}"
                    o_dst.parent.mkdir(parents=True, exist_ok=True)
                    r_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(win_path(orig.resolve()), o_dst)
                    shutil.copy2(win_path(repl.resolve()), r_dst)
                    stage_lines.append(f"{o_dst}\t{r_dst}")
            else:
                src_arg = src
                dst_arg = build_dir / rpf_name
                stage_lines = [f"{orig.resolve()}\t{repl.resolve()}" for orig, repl in pairs]

            manifest_path = work_dir / f"{rpf_name}.manifest.txt"
            manifest_path.write_text("\n".join(stage_lines) + "\n", encoding="utf-8")

            proc = subprocess.run(
                [str(work_dir / "round.exe"), str(src_arg), str(dst_arg), "@" + str(manifest_path)],
                cwd=str(work_dir),
                capture_output=True,
                timeout=300,
                creationflags=no_window,
            )
            safe_write_bytes(build_dir / (rpf_name + ".log"), proc.stdout + proc.stderr, overwrite=True)
            _require_success(proc, f"Magic-RDR ({rpf_name})")

            dst_final = build_dir / rpf_name
            if use_temp:
                shutil.copy2(dst_arg, win_path(dst_final))

            expected = sorted(
                (f"{idx_p:05d}_{p[0].name}" if use_temp else p[0].name)
                for idx_p, p in enumerate(pairs)
            )
            actual = sorted(
                line.split("=")[1].split()[0]
                for line in proc.stdout.decode(errors="replace").splitlines()
                if line.startswith("replacement=")
            )
            check(actual == expected, f"Replacement mismatch in {rpf_name}: {len(actual)} != {len(expected)}")
            check(rpf_debug_tail(src) == rpf_debug_tail(dst_final), f"Debug tail drift: {rpf_name}")
            rpf_summary[rpf_name] = {
                "original": STOCK_RPF_PINS[rpf_name],
                "modified": sha256_file(dst_final),
                "debug": rpf_debug_tail(dst_final),
                "replacements": sorted(p[0].name for p in pairs),
            }

    safe_write_bytes(
        build_dir / "verified.json",
        json.dumps(rpf_summary, indent=2).encode("utf-8"),
        overwrite=True,
    )
    return rpf_summary
