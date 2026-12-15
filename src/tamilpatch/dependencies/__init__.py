"""Universal Dependency Preflight Engine."""
from __future__ import annotations

from tamilpatch.dependencies.preflight import (
    DependencyCheckResult,
    DependencyStatus,
    PreflightEngine,
    PreflightReport,
)
from tamilpatch.dependencies.specs import (
    DOTNET_CSC_SPEC,
    MAGIC_RDR_SHA256,
    MAGIC_RDR_SPEC,
    NOTO_SANS_TAMIL_SPEC,
)

__all__ = [
    "DOTNET_CSC_SPEC",
    "DependencyCheckResult",
    "DependencyStatus",
    "MAGIC_RDR_SHA256",
    "MAGIC_RDR_SPEC",
    "NOTO_SANS_TAMIL_SPEC",
    "PreflightEngine",
    "PreflightReport",
]
