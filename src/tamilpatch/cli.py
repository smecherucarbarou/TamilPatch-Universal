"""Command-line entry point for TamilPatch Universal (launches GUI by default)."""
from __future__ import annotations

import argparse
import json
import sys

from tamilpatch import __version__
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.registry import create_adapter
from tamilpatch.profiles.loader import list_profiles, load_profile
from tamilpatch.translation.models import detect_hardware


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tamilpatch",
        description="TamilPatch Universal — Multi-Engine Game Localization Platform",
    )
    parser.add_argument("--version", action="version", version=f"TamilPatch Universal {__version__}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("gui", help="Launch the desktop GUI (default)")
    sub.add_parser("profiles", help="List available game profiles and platform support")
    sub.add_parser("hardware", help="Show detected GPU/CPU hardware capabilities")

    pf = sub.add_parser("preflight", help="Check build dependencies for a game profile")
    pf.add_argument("game_id", help="Game profile ID (e.g. rdr1_ps5_ppsa30528, re3_remake)")
    pf.add_argument("--mode", default="build_existing", choices=["build_existing", "translate_new", "native_font"])

    args = parser.parse_args(argv)

    if args.command in (None, "gui"):
        from tamilpatch.ui.app import main as gui_main
        return gui_main()

    if args.command == "profiles":
        for p in list_profiles():
            plats = ", ".join(f"{k.upper()}:{v.status}" for k, v in p.platforms.items())
            print(f"{p.game_id:22s} [{p.status:10s}] {p.title} ({p.engine}) — {plats}")
        return 0

    if args.command == "hardware":
        hw = detect_hardware()
        print(json.dumps(hw.__dict__, indent=2))
        return 0

    if args.command == "preflight":
        profile = load_profile(args.game_id)
        engine = PreflightEngine()
        adapter = create_adapter(profile, preflight=engine)
        report = engine.check_all(adapter.required_dependencies(args.mode))
        for r in report.results:
            print(f"[{r.status.upper():17s}] {r.spec.display_name}: {r.message}")
        return 0 if report.ok else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
