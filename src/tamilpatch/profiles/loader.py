"""Declarative game profile loader."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tamilpatch.core.adapter_api import (
    GameProfile,
    PlatformCapabilities,
    PlatformName,
    ValidationProfile,
)

PROFILES_DIR = Path(__file__).resolve().parent


def _parse_profile(data: dict[str, Any]) -> GameProfile:
    platforms: dict[PlatformName, PlatformCapabilities] = {}
    for pname, pdata in data.get("platforms", {}).items():
        platforms[pname] = PlatformCapabilities(  # type: ignore[index]
            platform=pname,  # type: ignore[arg-type]
            status=pdata.get("status", "unsupported"),
            archive_write_supported=bool(pdata.get("archive_write_supported", False)),
            loose_file_override_supported=bool(pdata.get("loose_file_override_supported", False)),
            font_injection_supported=bool(pdata.get("font_injection_supported", False)),
            notes=pdata.get("notes", ""),
        )
    vdata = data.get("validation", {})
    validation = ValidationProfile(
        token_regex=vdata.get(
            "token_regex",
            r"<[^<>\r\n]+>|\{[^{}\r\n]+\}|%(?:\d+\$)?[sdif]|\\[nr]",
        ),
        allowed_charset=vdata.get("allowed_charset", "latin1_extended"),
        max_subtitle_lines=int(vdata.get("max_subtitle_lines", 2)),
        max_subtitle_chars_per_line=int(vdata.get("max_subtitle_chars_per_line", 48)),
        max_subtitle_px=int(vdata.get("max_subtitle_px", 1068)),
        preserve_newlines=bool(vdata.get("preserve_newlines", True)),
    )
    return GameProfile(
        game_id=data["game_id"],
        title=data["title"],
        engine=data["engine"],
        status=data.get("status", "planned"),
        summary=data.get("summary", ""),
        platforms=platforms,
        supported_scripts=tuple(data.get("supported_scripts", ["tanglish"])),
        format_config=dict(data.get("format_config", {})),
        validation=validation,
        glossary=dict(data.get("glossary", {})),
        categories=tuple(data.get("categories", ("subtitle", "dialogue", "ui", "menu"))),
        version_hint=data.get("version_hint", ""),
    )


def load_profile(game_id: str, profiles_dir: Path | None = None) -> GameProfile:
    root = profiles_dir or PROFILES_DIR
    path = root / f"{game_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Game profile not found: {game_id}")
    return _parse_profile(json.loads(path.read_text(encoding="utf-8")))


def list_profiles(profiles_dir: Path | None = None) -> list[GameProfile]:
    root = profiles_dir or PROFILES_DIR
    profiles = [_parse_profile(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(root.glob("*.json"))]
    order = {"verified": 0, "experimental": 1, "theoretical": 2, "planned": 3, "unsupported": 4}
    profiles.sort(key=lambda p: (order.get(p.status, 9), p.title.lower()))
    return profiles
