"""Typed interfaces and data contracts for TamilPatch Universal engines and profiles."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

PlatformName = Literal["pc", "ps4", "ps5"]
SupportStatus = Literal["verified", "experimental", "theoretical", "planned", "unsupported"]
DependencyTier = Literal["build_existing", "translate_new", "optional"]
ScriptMode = Literal["tanglish", "custom"]
ProgressCallback = Callable[[str, str, float], None]


@dataclass(frozen=True)
class PlatformCapabilities:
    platform: PlatformName
    status: SupportStatus
    archive_write_supported: bool = False
    loose_file_override_supported: bool = False
    font_injection_supported: bool = False
    notes: str = ""


@dataclass(frozen=True)
class DependencySpec:
    id: str
    display_name: str
    tier: DependencyTier
    reason_plain_english: str
    license_name: str
    redistribution_allowed: bool
    auto_download_allowed: bool
    official_url: str
    download_url: str | None = None
    expected_filename: str | None = None
    expected_sha256: str | None = None
    expected_size_bytes: int | None = None
    min_version: str | None = None
    env_var: str | None = None
    config_key: str = ""
    system_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidationProfile:
    token_regex: str
    allowed_charset: str = "latin1_extended"
    max_subtitle_lines: int = 2
    max_subtitle_chars_per_line: int = 48
    max_subtitle_px: int = 1068
    preserve_newlines: bool = True


@dataclass(frozen=True)
class GameProfile:
    game_id: str
    title: str
    engine: str
    status: SupportStatus
    summary: str
    platforms: dict[PlatformName, PlatformCapabilities]
    supported_scripts: tuple[ScriptMode, ...] = ("tanglish",)
    format_config: dict[str, Any] = field(default_factory=dict)
    validation: ValidationProfile = field(
        default_factory=lambda: ValidationProfile(
            token_regex=r"<[^<>\r\n]+>|\{[^{}\r\n]+\}|%(?:\d+\$)?[sdif]|\\[nr]"
        )
    )
    glossary: dict[str, dict[str, str]] = field(default_factory=dict)
    categories: tuple[str, ...] = ("subtitle", "dialogue", "ui", "menu", "item", "tutorial")
    version_hint: str = ""


@dataclass(frozen=True)
class DetectionResult:
    ok: bool
    game_id: str
    platform: PlatformName | None
    detected_dir: Path | None
    summary: str
    details: list[str] = field(default_factory=list)
    file_status: dict[str, str] = field(default_factory=dict)
    version: str = ""


@dataclass(frozen=True)
class ResourceManifest:
    game_id: str
    root_dir: Path
    files: list[Path]
    signatures: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CatalogEntry:
    id: str
    source: str
    category: str
    resource_path: str
    key: str
    table_name: str = ""
    label: str = ""
    pack: str = "base"
    speaker: str = ""
    timing_ms: tuple[int, int] | None = None
    max_bytes: int | None = None
    encoding: str = "utf-8"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TranslatedEntry:
    entry: CatalogEntry
    translation: str
    status: str = "auto_translated"


@dataclass
class BuildArtifact:
    game_id: str
    output_dir: Path
    applied_rows: int
    overflow_rows: int
    rejected_rows: int
    output_files: dict[str, str] = field(default_factory=dict)  # relative path -> sha256
    coverage_report_path: Path | None = None
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass
class VerificationReport:
    ok: bool
    verified_files: int
    verified_entries: int
    mismatches: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def describe_nothing_to_build(rejected: list[dict[str, Any]]) -> str:
    """Explain in plain English why a build would contain no translations at all."""
    if not rejected:
        return "There are no finished translations to build yet. Translate or import some in Step 4 first."
    reason = "; ".join(rejected[0]["reason"])
    return (
        f"None of the {len(rejected):,} translation(s) passed validation, so there is nothing to build. "
        f"First problem: {reason}"
    )


class GameAdapter(ABC):
    """Contract implemented by every game/engine localization adapter."""

    profile: GameProfile

    def __init__(self, profile: GameProfile) -> None:
        self.profile = profile

    @abstractmethod
    def detect(self, target_dir: Path) -> DetectionResult:
        """Identify game, version, platform, and verify authorized editable resources."""

    @abstractmethod
    def required_dependencies(self, mode: DependencyTier) -> list[DependencySpec]:
        """Declare every external tool, runtime, or model needed BEFORE work begins."""

    @abstractmethod
    def discover_resources(
        self, target_dir: Path, exports_dir: Path | None = None
    ) -> ResourceManifest:
        """Locate authorized editable localization files."""

    @abstractmethod
    def import_catalog(self, resources: ResourceManifest) -> list[CatalogEntry]:
        """Parse engine localization resources into normalized CatalogEntry records."""

    @abstractmethod
    def validate_entry(
        self,
        entry: CatalogEntry,
        translation: str,
        script_mode: ScriptMode = "tanglish",
    ) -> list[str]:
        """Validate token preservation, charset, capacity, and subtitle readability."""

    @abstractmethod
    def serialize_and_package(
        self,
        entries: list[TranslatedEntry],
        resources: ResourceManifest,
        output_dir: Path,
        game_dir: Path | None = None,
        progress_cb: ProgressCallback | None = None,
        options: dict[str, Any] | None = None,
    ) -> BuildArtifact:
        """Write modified localization outputs into a fresh external output_dir."""

    @abstractmethod
    def verify_output(
        self, artifact: BuildArtifact, resources: ResourceManifest
    ) -> VerificationReport:
        """Independently re-parse generated outputs to prove round-trip integrity."""
