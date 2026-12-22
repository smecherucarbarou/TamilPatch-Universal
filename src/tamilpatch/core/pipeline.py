"""Universal 6-stage localization pipeline with mandatory Dependency Preflight."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tamilpatch.core.adapter_api import (
    BuildArtifact,
    CatalogEntry,
    DependencyTier,
    GameAdapter,
    ProgressCallback,
    ResourceManifest,
    ScriptMode,
    TranslatedEntry,
    VerificationReport,
)
from tamilpatch.core.db import READY_STATES, TranslationDB
from tamilpatch.core.portability import DiagnosticsLogger, display_path, safe_rmtree, win_path
from tamilpatch.dependencies.preflight import PreflightEngine, PreflightReport


class PreflightBlockedError(RuntimeError):
    """Raised when required dependencies fail preflight BEFORE any expensive work begins."""

    def __init__(self, report: PreflightReport) -> None:
        self.report = report
        missing = ", ".join(r.spec.display_name for r in report.blocking_failures)
        super().__init__(f"Missing or invalid required dependencies: {missing}")


@dataclass
class BuildRunResult:
    artifact: BuildArtifact
    verification: VerificationReport
    preflight: PreflightReport


class UniversalPipeline:
    """Orchestrates Preflight -> Discover -> Import -> Validate -> Build -> Verify."""

    def __init__(
        self,
        adapter: GameAdapter,
        preflight: PreflightEngine,
        logger: DiagnosticsLogger | None = None,
    ) -> None:
        self.adapter = adapter
        self.preflight = preflight
        self.logger = logger

    def check_dependencies(self, mode: DependencyTier) -> PreflightReport:
        specs = self.adapter.required_dependencies(mode)
        report = self.preflight.check_all(specs)
        if self.logger:
            self.logger.log(
                "INFO" if report.ok else "WARN",
                "preflight",
                f"Checked {len(specs)} dependencies for mode={mode}: ok={report.ok}",
                game_id=self.adapter.profile.game_id,
                missing=[r.spec.id for r in report.blocking_failures],
            )
        return report

    def prepare_catalog(
        self,
        target_dir: Path,
        db: TranslationDB,
        *,
        exports_dir: Path | None = None,
        replace_selection: bool = False,
    ) -> tuple[ResourceManifest, dict[str, int]]:
        resources = self.adapter.discover_resources(target_dir, exports_dir=exports_dir)
        entries = self.adapter.import_catalog(resources)
        stats = db.import_catalog_entries(
            entries,
            replace_selection=replace_selection,
            metadata={
                "game_id": self.adapter.profile.game_id,
                "resource_root": display_path(resources.root_dir),
            },
        )
        if self.logger:
            self.logger.log(
                "INFO",
                "catalog_prepared",
                f"Imported {stats['total']} entries ({stats['inserted']} new)",
                game_id=self.adapter.profile.game_id,
            )
        return resources, stats

    def build_patch(
        self,
        *,
        db: TranslationDB,
        resources: ResourceManifest,
        output_dir: Path,
        game_dir: Path | None = None,
        script_mode: ScriptMode = "tanglish",
        categories: list[str] | None = None,
        reviewed_only: bool = False,
        progress_cb: ProgressCallback | None = None,
        options: dict[str, Any] | None = None,
    ) -> BuildRunResult:
        """Build and verify a patch. Always runs Tier-1 preflight BEFORE touching any resources."""
        if progress_cb:
            progress_cb("preflight", "Checking required build dependencies...", 2.0)

        specs = self.adapter.required_dependencies("build_existing")
        preflight_report = self.preflight.check_all(specs)
        if not preflight_report.ok:
            if self.logger:
                self.logger.log(
                    "ERROR",
                    "preflight_blocked",
                    "Build blocked by missing/invalid dependencies before processing.",
                    missing=[r.spec.id for r in preflight_report.blocking_failures],
                )
            raise PreflightBlockedError(preflight_report)

        if win_path(output_dir).exists():
            raise FileExistsError(
                f"Output folder already exists: {display_path(output_dir)}. Choose a fresh output folder."
            )

        rows = db.query_entries(limit=-1)
        translated_entries: list[TranslatedEntry] = []
        for row in rows:
            if categories is not None and row["category"] not in categories:
                continue
            if row["status"] not in READY_STATES or not row["translation"]:
                continue
            if reviewed_only and row["status"] not in ("manually_corrected", "approved"):
                continue
            entry = CatalogEntry(
                id=row["id"],
                source=row["source"],
                category=row["category"],
                resource_path=row["resource"],
                key=row["key"],
                table_name=row["table_name"],
                label=row["label"],
                pack=row["pack"],
                speaker=row.get("speaker", ""),
                max_bytes=row.get("max_bytes"),
            )
            translated_entries.append(
                TranslatedEntry(
                    entry=entry,
                    translation=row["translation"],
                    status=row["status"],
                )
            )

        try:
            artifact = self.adapter.serialize_and_package(
                translated_entries,
                resources,
                output_dir,
                game_dir=game_dir,
                progress_cb=progress_cb,
                options={"script_mode": script_mode, **(options or {})},
            )
        except Exception:
            # output_dir did not exist above, so a marked folder is this failed build's own leftover.
            if win_path(output_dir / ".building").is_file():
                safe_rmtree(output_dir)
            raise
        verification = self.adapter.verify_output(artifact, resources)
        if self.logger:
            self.logger.log(
                "INFO" if verification.ok else "ERROR",
                "build_complete",
                f"Build finished: applied={artifact.applied_rows}, verified={verification.ok}",
                output_dir=display_path(output_dir),
            )
        return BuildRunResult(
            artifact=artifact,
            verification=verification,
            preflight=preflight_report,
        )
