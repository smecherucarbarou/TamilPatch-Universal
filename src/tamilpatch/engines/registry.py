"""Engine adapter registry resolving GameProfile -> GameAdapter."""
from __future__ import annotations

from tamilpatch.core.adapter_api import GameAdapter, GameProfile
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.rage.adapter import Rdr1Ps5Adapter
from tamilpatch.engines.re_engine.adapter import REEngineAdapter


def create_adapter(
    profile: GameProfile,
    *,
    preflight: PreflightEngine | None = None,
) -> GameAdapter:
    """Instantiate the appropriate GameAdapter for a declarative GameProfile."""
    engine = profile.engine.lower()
    if engine == "rage":
        return Rdr1Ps5Adapter(profile, preflight=preflight)
    if engine == "re_engine":
        return REEngineAdapter(profile)
    raise ValueError(f"Unsupported engine '{profile.engine}' for profile '{profile.game_id}'.")
