"""RDR1 PS5 (PPSA30528 v01.002.000) GameAdapter implementation."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from tamilpatch.core.adapter_api import (
    BuildArtifact,
    CatalogEntry,
    DependencySpec,
    DependencyTier,
    DetectionResult,
    GameAdapter,
    GameProfile,
    ProgressCallback,
    ResourceManifest,
    ScriptMode,
    TranslatedEntry,
    VerificationReport,
)
from tamilpatch.core.portability import (
    display_path,
    safe_mkdir,
    safe_write_json,
    sha256_file,
    win_path,
)
from tamilpatch.core.text_validation import validate_translation
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.dependencies.specs import DOTNET_CSC_SPEC, MAGIC_RDR_SPEC, NOTO_SANS_TAMIL_SPEC
from tamilpatch.engines.rage.archive_builder import (
    STOCK_RPF_PINS,
    build_archives,
    patch_strings,
)
from tamilpatch.engines.rage.catalog import (
    discover_strings_dir,
    extract_catalog_rows,
    inventory_strings,
    scan_strings,
    summarize_coverage,
)


def load_shortened_overrides(shortened_path: Path | None) -> dict[str, str]:
    """Load optional capacity-shortened alternatives from a JSONL file."""
    if shortened_path is None:
        return {}
    wp = win_path(shortened_path)
    if not wp.is_file():
        return {}
    result: dict[str, str] = {}
    try:
        for line in wp.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("value") and rec.get("id"):
                result[rec["id"]] = rec["value"]
    except (OSError, ValueError):
        return {}
    return result


class Rdr1Ps5Adapter(GameAdapter):
    """Preserves verified Red Dead Redemption PS5 (PPSA30528 v01.002.000) support."""

    def __init__(self, profile: GameProfile, preflight: PreflightEngine | None = None) -> None:
        super().__init__(profile)
        self.preflight = preflight or PreflightEngine()

    def detect(self, target_dir: Path) -> DetectionResult:
        p = Path(target_dir)
        if not str(p).strip() or not win_path(p).is_dir():
            return DetectionResult(
                ok=False,
                game_id=self.profile.game_id,
                platform=None,
                detected_dir=None,
                summary="Folder does not exist or cannot be opened.",
                details=[f"Not found: {display_path(p)}"],
            )
        candidate = p
        if (
            win_path(p / "strings_ps5.rpf").is_file()
            and not win_path(p / "game").is_dir()
            and p.name.lower() == "game"
        ):
            candidate = p.parent

        gdir = candidate / "game"
        if not win_path(gdir).is_dir():
            return DetectionResult(
                ok=False,
                game_id=self.profile.game_id,
                platform=None,
                detected_dir=candidate,
                summary="This folder does not look like a Red Dead Redemption PS5 installation.",
                details=[
                    "Expected a 'game' subfolder containing strings_ps5.rpf and flash.rpf.",
                    "Select the main game folder containing the 'game' subfolder.",
                ],
            )

        file_status: dict[str, str] = {}
        details: list[str] = []
        ok = True
        for name, expected in STOCK_RPF_PINS.items():
            fp = gdir / name
            if not win_path(fp).is_file():
                file_status[name] = "missing"
                details.append(f"{name}: Missing")
                ok = False
                continue
            actual = sha256_file(fp)
            if actual == expected:
                file_status[name] = "ok"
                details.append(f"{name}: Compatible stock file verified")
            else:
                file_status[name] = "modified"
                details.append(
                    f"{name}: Already modified or different version (expected PPSA30528 v01.002.000)"
                )
                ok = False

        return DetectionResult(
            ok=ok,
            game_id=self.profile.game_id,
            platform="ps5" if ok else None,
            detected_dir=candidate,
            summary=(
                "Compatible Red Dead Redemption PS5 (PPSA30528 v01.002.000) verified!"
                if ok
                else "Folder is not an unmodified RDR1 PS5 (PPSA30528 v01.002.000) installation."
            ),
            details=details,
            file_status=file_status,
            version="PPSA30528 v01.002.000" if ok else "",
        )

    def required_dependencies(self, mode: DependencyTier) -> list[DependencySpec]:
        if mode == "build_existing":
            return [MAGIC_RDR_SPEC, DOTNET_CSC_SPEC]
        if mode == "native_font":
            return [NOTO_SANS_TAMIL_SPEC]
        return []

    def discover_resources(
        self, target_dir: Path, exports_dir: Path | None = None
    ) -> ResourceManifest:
        selected = exports_dir or target_dir
        root_dir, strings_dir = discover_strings_dir(selected)
        hashes = inventory_strings(strings_dir)
        files = [strings_dir / rel for rel in sorted(hashes)]
        return ResourceManifest(
            game_id=self.profile.game_id,
            root_dir=root_dir,
            files=files,
            signatures=hashes,
            metadata={"strings_dir": str(strings_dir), "content_dir": str(root_dir / "content")},
        )

    def import_catalog(self, resources: ResourceManifest) -> list[CatalogEntry]:
        strings_dir = Path(resources.metadata["strings_dir"])
        content_dir = Path(resources.metadata.get("content_dir", resources.root_dir / "content"))
        manifest_records = scan_strings(strings_dir, names=resources.signatures)
        failed = [r for r in manifest_records if "error" in r]
        if failed:
            first = failed[0]
            raise ValueError(
                f"{len(failed)} unsupported or damaged RDR1 export file(s). First: {first['name']} ({first['error']})."
            )
        rows = extract_catalog_rows(strings_dir, manifest_records, content_dir, extended=True)
        return [
            CatalogEntry(
                id=r["id"],
                source=r["source"],
                category=r["category"],
                resource_path=r["resource"],
                key=r["key"],
                table_name=r["table"],
                label=r["label"],
                pack=r["pack"],
                encoding="utf-8",
            )
            for r in rows
        ]

    def validate_entry(
        self,
        entry: CatalogEntry,
        translation: str,
        script_mode: ScriptMode = "tanglish",
    ) -> list[str]:
        return validate_translation(
            entry.source,
            translation,
            script_mode=script_mode,
            profile=self.profile.validation,
            max_bytes=entry.max_bytes,
            encoding=entry.encoding,
        )

    def serialize_and_package(
        self,
        entries: list[TranslatedEntry],
        resources: ResourceManifest,
        output_dir: Path,
        game_dir: Path | None = None,
        progress_cb: ProgressCallback | None = None,
        options: dict[str, Any] | None = None,
    ) -> BuildArtifact:
        opts = options or {}
        if game_dir is None:
            raise ValueError("game_dir (stock RDR1 PS5 folder) is required to build strings_ps5.rpf.")

        def notify(stage: str, msg: str, pct: float) -> None:
            if progress_cb:
                progress_cb(stage, msg, pct)

        # Mandatory Tier-1 preflight check BEFORE any table processing
        notify("preflight", "Checking Magic-RDR and .NET Framework dependencies...", 2.0)
        magic_res = self.preflight.check(MAGIC_RDR_SPEC)
        csc_res = self.preflight.check(DOTNET_CSC_SPEC)
        if not magic_res.ok or not magic_res.resolved_path:
            raise FileNotFoundError(magic_res.message)
        if not csc_res.ok or not csc_res.resolved_path:
            raise FileNotFoundError(csc_res.message)

        game_dir = Path(game_dir).resolve()
        output_dir = Path(output_dir).resolve()
        strings_dir = Path(resources.metadata["strings_dir"]).resolve()
        if output_dir.is_relative_to(game_dir) or output_dir.is_relative_to(resources.root_dir.resolve()):
            raise ValueError("Choose an output folder outside the game and resource exports.")
        if win_path(output_dir).exists():
            raise FileExistsError("Choose a fresh output folder. Previous builds are preserved.")

        notify("verify", "Verifying stock RDR1 PS5 archives...", 6.0)
        det = self.detect(game_dir)
        if not det.ok:
            raise ValueError(det.summary)

        shortened = load_shortened_overrides(opts.get("shortened_path"))
        script_mode: ScriptMode = opts.get("script_mode", "tanglish")
        best_effort = bool(opts.get("best_effort", True))

        buildable: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        shortened_used: set[str] = set()

        for te in entries:
            e = te.entry
            if not e.resource_path or "|" in e.resource_path or e.category == "internal":
                continue
            if not te.translation or te.translation == e.source:
                continue
            value = te.translation
            if te.status not in ("manually_corrected", "approved") and e.id in shortened:
                cand = shortened[e.id]
                if not self.validate_entry(e, cand, script_mode=script_mode):
                    value = cand
                    shortened_used.add(e.id)
            errs = self.validate_entry(e, value, script_mode=script_mode)
            if errs:
                rejected.append({"id": e.id, "reason": errs})
                continue
            buildable.append(
                {
                    "id": e.id,
                    "pack": e.pack,
                    "category": e.category,
                    "table": e.table_name,
                    "resource": e.resource_path,
                    "label": e.label,
                    "key": e.key,
                    "source": e.source,
                    "translation": value,
                    "status": te.status,
                }
            )

        if not buildable and not rejected:
            raise ValueError("No buildable translations found in this selection.")

        safe_mkdir(output_dir)
        marker = win_path(output_dir / ".building")
        marker.write_text("in-progress\n", encoding="utf-8")
        stage = output_dir / "resources"

        def on_patch(done_i: int, total_i: int, _tbl: str) -> None:
            pct = 15.0 + 50.0 * (done_i / max(total_i, 1))
            notify("patch", f"Packing RDR1 string tables ({done_i}/{total_i})...", pct)

        notify("patch", "Compacting and verifying RDR1 string resources...", 15.0)
        info = patch_strings(
            buildable,
            stage,
            strings_root=strings_dir,
            signatures=resources.signatures,
            best_effort=best_effort,
            progress_cb=on_patch,
        )
        integrated = {f"{c['table']}/en/{k}" for c in info["changes"] for k in c["keys"]}
        overflow = [dict(item, id=f"{item['table']}/en/{item['key']}") for item in info["skipped_overflow"]]

        notify("archive", "Building and verifying strings_ps5.rpf...", 75.0)
        pairs = [(strings_dir / name, stage / "strings" / name) for name in info["staged_strings"]]
        archive_path = output_dir / "build"
        archives = build_archives(
            archive_path,
            game_dir,
            {"strings_ps5.rpf": pairs},
            magic_rdr_zip=magic_res.resolved_path,
            csc_exe=csc_res.resolved_path,
        )

        notify("report", "Writing verified coverage report...", 95.0)
        all_rows = [
            {
                "id": te.entry.id,
                "pack": te.entry.pack,
                "category": te.entry.category,
                "resource": te.entry.resource_path,
                "translation": te.translation,
                "status": te.status,
            }
            for te in entries
        ]
        failures = [r["id"] for r in rejected + overflow]
        groups = summarize_coverage(all_rows, integrated, failures)
        summary = {
            "game_id": self.profile.game_id,
            "state": "archive-verified",
            "integrated_count": len(integrated),
            "shortened_integrated": len(integrated & shortened_used),
            "overflow_count": len(overflow),
            "rejected_count": len(rejected),
            "strings_sha256": archives["strings_ps5.rpf"]["modified"],
            "groups": groups,
        }
        cov_json = output_dir / "coverage.json"
        safe_write_json(cov_json, summary, overwrite=True)

        csv_path = win_path(output_dir / "coverage.csv")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["pack", "category", "total", "translated", "integrated", "failed", "skipped", "ambiguous"],
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(groups)

        marker.unlink(missing_ok=True)
        notify("done", f"Build verified! {len(integrated):,} translations integrated.", 100.0)

        return BuildArtifact(
            game_id=self.profile.game_id,
            output_dir=output_dir,
            applied_rows=len(integrated),
            overflow_rows=len(overflow),
            rejected_rows=len(rejected),
            output_files={"build/strings_ps5.rpf": archives["strings_ps5.rpf"]["modified"]},
            coverage_report_path=cov_json,
            summary=summary,
        )

    def verify_output(
        self, artifact: BuildArtifact, resources: ResourceManifest
    ) -> VerificationReport:
        rpf_path = artifact.output_dir / "build" / "strings_ps5.rpf"
        verified_json = artifact.output_dir / "build" / "verified.json"
        mismatches: list[str] = []
        if not win_path(rpf_path).is_file():
            mismatches.append("Missing build/strings_ps5.rpf")
        if not win_path(verified_json).is_file():
            mismatches.append("Missing build/verified.json")
        if not mismatches:
            actual_sha = sha256_file(rpf_path)
            expected_sha = artifact.output_files.get("build/strings_ps5.rpf", "")
            if expected_sha and actual_sha != expected_sha:
                mismatches.append(f"SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")
        return VerificationReport(
            ok=not mismatches,
            verified_files=1 if not mismatches else 0,
            verified_entries=artifact.applied_rows,
            mismatches=mismatches,
            details={"strings_sha256": artifact.output_files.get("build/strings_ps5.rpf", "")},
        )
