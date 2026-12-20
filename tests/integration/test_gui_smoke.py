"""GUI workflow smoke tests (verifies wizard navigation, theme switching, and editor)."""
from __future__ import annotations

import re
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


def test_game_card_descendants_bind_click(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable in this environment: {exc}")

    root.withdraw()
    try:
        app = TamilPatchUniversalApp(root, app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
        app.go_to_step(0)
        root.update_idletasks()

        assert app.selected_profile.game_id == "rdr1_ps5_ppsa30528"

        # Find the grid frame inside step 1 content and inspect all card descendants.
        grid = next(w for w in app.content.winfo_children() if isinstance(w, tk.Frame))
        cards = [w for w in grid.winfo_children() if isinstance(w, tk.Frame)]
        assert len(cards) == len(app.profiles)

        def _collect_descendants(widget: tk.Misc) -> list[tk.Misc]:
            items: list[tk.Misc] = [widget]
            for child in widget.winfo_children():
                items.extend(_collect_descendants(child))
            return items

        # Every widget inside every game card (including labels and badges) must handle <Button-1>.
        for card in cards:
            for widget in _collect_descendants(card):
                assert widget.bind("<Button-1>"), f"Missing <Button-1> binding on {widget!r}"

        # Triggering <Button-1> directly on the RE3 summary label should select RE3 Remake.
        re3_idx = next(i for i, p in enumerate(app.profiles) if p.game_id == "re3_remake")
        re3_card = cards[re3_idx]
        summary_label = next(
            w
            for w in re3_card.winfo_children()
            if isinstance(w, tk.Label) and "RE Engine localization backend" in str(w.cget("text"))
        )
        script = summary_label.bind("<Button-1>")
        root.tk.eval(re.sub(r"%.", "0", script))
        root.update_idletasks()
        assert app.selected_profile.game_id == "re3_remake"
    finally:
        root.destroy()
