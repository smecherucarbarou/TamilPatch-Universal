"""Universal Dependency Preflight Engine — checks, persists, validates, and resolves dependencies."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Callable, Literal
from urllib.request import Request, urlopen

from tamilpatch.core.adapter_api import DependencySpec
from tamilpatch.core.portability import (
    default_app_dir,
    default_user_config_dir,
    display_path,
    safe_mkdir,
    safe_write_json,
    sha256_file,
    win_path,
)

DependencyStatus = Literal["ok", "missing", "checksum_mismatch", "invalid"]


@dataclass
class DependencyCheckResult:
    spec: DependencySpec
    status: DependencyStatus
    resolved_path: Path | None
    message: str
    actual_sha256: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class PreflightReport:
    results: list[DependencyCheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(r.ok or r.spec.tier == "optional" for r in self.results)

    @property
    def blocking_failures(self) -> list[DependencyCheckResult]:
        return [r for r in self.results if not r.ok and r.spec.tier != "optional"]

    def get(self, dep_id: str) -> DependencyCheckResult | None:
        for r in self.results:
            if r.spec.id == dep_id:
                return r
        return None


class PreflightEngine:
    """Resolves and verifies declared dependencies without ever silently scanning ~/Downloads."""

    def __init__(
        self,
        *,
        app_dir: Path | None = None,
        config_dir: Path | None = None,
    ) -> None:
        self.app_dir = Path(app_dir) if app_dir else default_app_dir()
        self.config_dir = Path(config_dir) if config_dir else default_user_config_dir(self.app_dir)
        self.config_file = self.config_dir / "dependencies.json"
        self.tools_dir = self.app_dir / "tools"

    def _load_saved_paths(self) -> dict[str, str]:
        wp = win_path(self.config_file)
        if not wp.is_file():
            return {}
        try:
            data = json.loads(wp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_paths(self, mapping: dict[str, str]) -> None:
        safe_write_json(self.config_file, mapping, overwrite=True)

    def get_saved_path(self, spec: DependencySpec) -> Path | None:
        saved = self._load_saved_paths()
        key = spec.config_key or spec.id
        val = saved.get(key)
        return Path(val) if val else None

    def set_user_path(self, spec: DependencySpec, chosen_path: Path | str) -> DependencyCheckResult:
        """Validate a user-selected file (e.g. from Locate File...) and persist if valid."""
        candidate = Path(chosen_path)
        result = self._verify_candidate(spec, candidate)
        if result.ok:
            saved = self._load_saved_paths()
            key = spec.config_key or spec.id
            saved[key] = display_path(candidate.resolve())
            self._save_paths(saved)
        return result

    def clear_user_path(self, spec: DependencySpec) -> None:
        saved = self._load_saved_paths()
        key = spec.config_key or spec.id
        if key in saved:
            del saved[key]
            self._save_paths(saved)

    def _candidate_paths(self, spec: DependencySpec) -> list[Path]:
        """Strict search order: saved user config -> env var -> app tools/ -> known system paths.

        Deliberately NEVER checks ~/Downloads silently.
        """
        candidates: list[Path] = []
        saved = self.get_saved_path(spec)
        if saved is not None:
            candidates.append(saved)
        if spec.env_var:
            env_val = os.environ.get(spec.env_var, "").strip()
            if env_val:
                candidates.append(Path(env_val))
        if spec.expected_filename:
            candidates.append(self.tools_dir / spec.expected_filename)
            candidates.append(self.config_dir / "tools" / spec.expected_filename)
        for sys_path in spec.system_paths:
            candidates.append(Path(sys_path))
        return candidates

    def _verify_candidate(self, spec: DependencySpec, candidate: Path) -> DependencyCheckResult:
        wc = win_path(candidate)
        if not wc.is_file():
            return DependencyCheckResult(
                spec=spec,
                status="missing",
                resolved_path=None,
                message=f"File not found: {display_path(candidate)}",
            )
        if spec.expected_sha256:
            try:
                actual = sha256_file(candidate)
            except OSError as exc:
                return DependencyCheckResult(
                    spec=spec,
                    status="invalid",
                    resolved_path=candidate,
                    message=f"Could not read file {display_path(candidate)}: {exc}",
                )
            if actual.lower() != spec.expected_sha256.lower():
                return DependencyCheckResult(
                    spec=spec,
                    status="checksum_mismatch",
                    resolved_path=candidate,
                    actual_sha256=actual,
                    message=(
                        f"Checksum mismatch for {spec.display_name}. "
                        f"This file does not match the verified release (wrong version or corrupted download). "
                        f"Expected {spec.expected_sha256[:12]}..., got {actual[:12]}...."
                    ),
                )
            return DependencyCheckResult(
                spec=spec,
                status="ok",
                resolved_path=candidate,
                actual_sha256=actual,
                message=f"Verified ({display_path(candidate)})",
            )
        return DependencyCheckResult(
            spec=spec,
            status="ok",
            resolved_path=candidate,
            message=f"Found ({display_path(candidate)})",
        )

    def check(self, spec: DependencySpec) -> DependencyCheckResult:
        """Check a single DependencySpec across all authorized search locations."""
        first_mismatch: DependencyCheckResult | None = None
        for candidate in self._candidate_paths(spec):
            if not win_path(candidate).exists():
                continue
            res = self._verify_candidate(spec, candidate)
            if res.ok:
                return res
            if first_mismatch is None and res.status in ("checksum_mismatch", "invalid"):
                first_mismatch = res

        if first_mismatch is not None:
            return first_mismatch

        return DependencyCheckResult(
            spec=spec,
            status="missing",
            resolved_path=None,
            message=(
                f"{spec.display_name} was not found. "
                f"Download it from {spec.official_url} and click 'Locate File...'."
            ),
        )

    def check_all(self, specs: list[DependencySpec]) -> PreflightReport:
        return PreflightReport(results=[self.check(spec) for spec in specs])

    def download_with_consent(
        self,
        spec: DependencySpec,
        *,
        consent_granted: bool,
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> DependencyCheckResult:
        """Download an authorized dependency ONLY when auto_download_allowed AND explicit consent."""
        if not spec.auto_download_allowed or not spec.download_url:
            raise PermissionError(
                f"{spec.display_name} cannot be auto-downloaded due to licensing ({spec.license_name}). "
                f"Please download it manually from {spec.official_url}."
            )
        if not consent_granted:
            raise PermissionError(
                f"Explicit user consent is required before downloading {spec.display_name}."
            )

        dest_dir = self.config_dir / "tools"
        safe_mkdir(dest_dir)
        filename = spec.expected_filename or f"{spec.id}.bin"
        dest = dest_dir / filename

        with tempfile.TemporaryDirectory(dir=win_path(dest_dir)) as stage:
            tmp = Path(stage) / filename
            req = Request(spec.download_url, headers={"User-Agent": "TamilPatchUniversal/1.0"})
            with urlopen(req, timeout=90) as resp, win_path(tmp).open("wb") as out:
                total = int(resp.headers.get("Content-Length") or spec.expected_size_bytes or 0)
                downloaded = 0
                while True:
                    chunk = resp.read(1 << 18)
                    if not chunk:
                        break
                    out.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
            res = self._verify_candidate(spec, tmp)
            if not res.ok:
                return res
            shutil.move(str(win_path(tmp)), str(win_path(dest)))
        return self.set_user_path(spec, dest)
