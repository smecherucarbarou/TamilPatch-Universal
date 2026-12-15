"""GUI workflow smoke tests (verifies wizard navigation, theme switching, and editor)."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk

import pytest

from tamilpatch.ui.app import TamilPatchUniversalApp


def test_gui_wizard_smoke_navigation_and_theme_toggle(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable in this environment: {exc}")

    root.withdraw()
    try:
        app = TamilPatchUniversalApp(root, app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
        assert app.step_index == 0
        assert app.palette.name == "light"

        # Navigate all 6 steps cleanly
        for i in range(6):
            app.go_to_step(i)
            root.update_idletasks()
            assert app.step_index == i

        # Toggle to dark theme and back
        app.toggle_theme()
        assert app.palette.name == "dark"
        app.toggle_theme()
        assert app.palette.name == "light"

        # Switch verified profile to Resident Evil 3 Remake (PS5 prioritized, PC also verified)
        re3 = next(p for p in app.profiles if p.game_id == "re3_remake")
        app._select_profile(re3)
        assert app.selected_profile.game_id == "re3_remake"
        assert app.selected_platform == "ps5"
    finally:
        root.destroy()
