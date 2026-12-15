"""Unit tests for Dependency Preflight, zero-model builds, and model consent guards."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tamilpatch.core.adapter_api import DependencySpec
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.dependencies.specs import MAGIC_RDR_SPEC
from tamilpatch.translation.models import (
    DEFAULT_MODEL,
    detect_hardware,
    download_model_and_runtime,
    model_status,
)


def test_preflight_detects_missing_and_corrupted_and_remembers_located(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAGIC_RDR_ZIP", raising=False)
    payload = b"synthetic-verified-tool-binary-v1"
    expected_sha = hashlib.sha256(payload).hexdigest()

    spec = DependencySpec(
        id="test_tool",
        display_name="Test Archive Tool",
        tier="build_existing",
        reason_plain_english="Needed for test.",
        license_name="All Rights Reserved",
        redistribution_allowed=False,
        auto_download_allowed=False,
        official_url="https://example.invalid/tool",
        expected_filename="test_tool.zip",
        expected_sha256=expected_sha,
        env_var="TEST_TOOL_ZIP",
        config_key="test_tool",
    )

    engine = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    res_missing = engine.check(spec)
    assert res_missing.status == "missing"
    assert not res_missing.ok

    # Corrupted file rejected immediately with checksum_mismatch
    bad_file = tmp_path / "corrupt.zip"
    bad_file.write_bytes(b"corrupted-bytes")
    res_bad = engine.set_user_path(spec, bad_file)
    assert res_bad.status == "checksum_mismatch"
    assert not res_bad.ok
    assert engine.get_saved_path(spec) is None

    # Valid file accepted and persisted across fresh PreflightEngine instances
    good_file = tmp_path / "valid.zip"
    good_file.write_bytes(payload)
    res_ok = engine.set_user_path(spec, good_file)
    assert res_ok.ok
    assert res_ok.status == "ok"

    engine2 = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    res_persisted = engine2.check(spec)
    assert res_persisted.ok
    assert res_persisted.resolved_path == good_file.resolve()


def test_preflight_never_silently_scans_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Magic-RDR must NOT be auto-discovered from ~/Downloads without explicit user selection or env var."""
    monkeypatch.delenv("MAGIC_RDR_ZIP", raising=False)
    engine = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    res = engine.check(MAGIC_RDR_SPEC)
    assert res.status == "missing"


def test_preflight_blocks_unauthorized_or_unconsented_downloads(tmp_path: Path) -> None:
    engine = PreflightEngine(app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
    with pytest.raises(PermissionError):
        engine.download_with_consent(MAGIC_RDR_SPEC, consent_granted=True)

    open_spec = DependencySpec(
        id="open_font",
        display_name="Open Font",
        tier="native_font",
        reason_plain_english="Open font",
        license_name="OFL-1.1",
        redistribution_allowed=True,
        auto_download_allowed=True,
        official_url="https://example.invalid",
        download_url="https://example.invalid/font.ttf",
    )
    with pytest.raises(PermissionError):
        engine.download_with_consent(open_spec, consent_granted=False)


def test_model_download_requires_explicit_consent_and_hardware_detection(tmp_path: Path) -> None:
    with pytest.raises(PermissionError):
        download_model_and_runtime(tmp_path / "models", DEFAULT_MODEL, consent_granted=False)

    st = model_status(tmp_path / "models", DEFAULT_MODEL)
    assert not st.weights_present
    assert st.available_disk_bytes > 0

    hw = detect_hardware()
    assert hw.recommended_device in ("cuda", "cpu")
    assert isinstance(hw.gpu_name, str)
