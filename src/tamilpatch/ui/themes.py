"""Light and Dark theme palettes and Windows high-DPI configuration for TamilPatch Universal."""
from __future__ import annotations

from dataclasses import dataclass
import os
import tkinter as tk
from tkinter import ttk


@dataclass(frozen=True)
class ThemePalette:
    name: str
    bg_canvas: str
    bg_card: str
    bg_card_hover: str
    bg_sidebar: str
    bg_sidebar_active: str
    bg_input: str
    fg_primary: str
    fg_secondary: str
    fg_muted: str
    fg_sidebar: str
    fg_sidebar_muted: str
    accent: str
    accent_hover: str
    accent_fg: str
    border: str
    success_bg: str
    success_fg: str
    warn_bg: str
    warn_fg: str
    error_bg: str
    error_fg: str
    info_bg: str
    info_fg: str
    badge_planned_bg: str
    badge_planned_fg: str


LIGHT_THEME = ThemePalette(
    name="light",
    bg_canvas="#F1F5F9",
    bg_card="#FFFFFF",
    bg_card_hover="#F8FAFC",
    bg_sidebar="#0F172A",
    bg_sidebar_active="#1E293B",
    bg_input="#FFFFFF",
    fg_primary="#0F172A",
    fg_secondary="#334155",
    fg_muted="#64748B",
    fg_sidebar="#F8FAFC",
    fg_sidebar_muted="#94A3B8",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_fg="#FFFFFF",
    border="#CBD5E1",
    success_bg="#DCFCE7",
    success_fg="#166534",
    warn_bg="#FEF3C7",
    warn_fg="#92400E",
    error_bg="#FEE2E2",
    error_fg="#991B1B",
    info_bg="#EFF6FF",
    info_fg="#1E40AF",
    badge_planned_bg="#E2E8F0",
    badge_planned_fg="#475569",
)

DARK_THEME = ThemePalette(
    name="dark",
    bg_canvas="#0B1120",
    bg_card="#111827",
    bg_card_hover="#1F2937",
    bg_sidebar="#030712",
    bg_sidebar_active="#1E293B",
    bg_input="#1F2937",
    fg_primary="#F8FAFC",
    fg_secondary="#CBD5E1",
    fg_muted="#94A3B8",
    fg_sidebar="#F8FAFC",
    fg_sidebar_muted="#64748B",
    accent="#3B82F6",
    accent_hover="#2563EB",
    accent_fg="#FFFFFF",
    border="#334155",
    success_bg="#052E16",
    success_fg="#86EFAC",
    warn_bg="#451A03",
    warn_fg="#FDE68A",
    error_bg="#450A0A",
    error_fg="#FCA5A5",
    info_bg="#172554",
    info_fg="#93C5FD",
    badge_planned_bg="#1E293B",
    badge_planned_fg="#94A3B8",
)


def enable_high_dpi() -> None:
    """Enable per-monitor high-DPI awareness on Windows so text and controls stay razor-sharp."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def apply_ttk_theme(root: tk.Tk, palette: ThemePalette) -> ttk.Style:
    scale = max(root.winfo_fpixels("1i") / 96.0, 1.0)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("TFrame", background=palette.bg_canvas)
    style.configure("Card.TFrame", background=palette.bg_card)
    style.configure("TLabel", background=palette.bg_canvas, foreground=palette.fg_primary, font=("Segoe UI", 10))
    style.configure("Card.TLabel", background=palette.bg_card, foreground=palette.fg_primary, font=("Segoe UI", 10))
    style.configure("Muted.TLabel", background=palette.bg_card, foreground=palette.fg_muted, font=("Segoe UI", 9))
    style.configure("Heading.TLabel", background=palette.bg_canvas, foreground=palette.fg_primary, font=("Segoe UI", 16, "bold"))
    style.configure("Subheading.TLabel", background=palette.bg_canvas, foreground=palette.fg_secondary, font=("Segoe UI", 10))

    style.configure(
        "Accent.TButton",
        background=palette.accent,
        foreground=palette.accent_fg,
        borderwidth=0,
        padding=(14, 8),
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", palette.border), ("active", palette.accent_hover)],
        foreground=[("disabled", palette.fg_muted)],
    )

    style.configure(
        "Secondary.TButton",
        background=palette.bg_card,
        foreground=palette.fg_primary,
        bordercolor=palette.border,
        borderwidth=1,
        padding=(12, 7),
        font=("Segoe UI", 9),
    )
    style.map(
        "Secondary.TButton",
        background=[("disabled", palette.bg_canvas), ("active", palette.bg_card_hover)],
        foreground=[("disabled", palette.fg_muted)],
    )
    style.configure("TCombobox", foreground=palette.fg_primary, arrowcolor=palette.fg_primary)
    style.map("TCombobox", fieldbackground=[("readonly", palette.bg_input)], foreground=[("readonly", palette.fg_primary)])
    style.configure("TScrollbar", background=palette.border, troughcolor=palette.bg_canvas, arrowcolor=palette.fg_muted)

    style.configure(
        "Horizontal.TProgressbar",
        troughcolor=palette.border,
        background=palette.accent,
        thickness=12,
    )
    style.configure(
        "Treeview",
        background=palette.bg_card,
        foreground=palette.fg_primary,
        fieldbackground=palette.bg_card,
        rowheight=int(26 * scale),
        font=("Segoe UI", 9),
    )
    style.configure(
        "Treeview.Heading",
        background=palette.bg_canvas,
        foreground=palette.fg_primary,
        font=("Segoe UI", 9, "bold"),
    )
    return style
