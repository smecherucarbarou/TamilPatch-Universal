"""Plain-English Dependency Preflight Modal with Locate File, Official Link, and Consent Download."""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from tamilpatch.core.adapter_api import DependencySpec
from tamilpatch.dependencies.preflight import PreflightEngine, PreflightReport
from tamilpatch.ui.themes import LIGHT_THEME, ThemePalette
from tamilpatch.ui.widgets import ScrollFrame, UiQueue, make_modal, size_window, wrap_label


class PreflightDialog(tk.Toplevel):
    """Modal dialog that resolves missing or mismatched build dependencies before work starts."""

    def __init__(
        self,
        parent: tk.Misc,
        engine: PreflightEngine,
        specs: list[DependencySpec],
        palette: ThemePalette = LIGHT_THEME,
    ) -> None:
        super().__init__(parent)
        self.engine = engine
        self.specs = specs
        self.palette = palette
        self.report: PreflightReport = self.engine.check_all(specs)
        self.resolved = self.report.ok

        self.title("Dependency Preflight Check — TamilPatch Universal")
        self.configure(bg=palette.bg_canvas)
        self.ui = UiQueue(self)
        self._downloading = False

        self._build_ui()
        self._refresh()
        size_window(self, 760, 520, min_size=(560, 320), parent=parent)
        make_modal(self, parent)

    def _build_ui(self) -> None:
        p = self.palette
        header = tk.Frame(self, bg=p.bg_canvas, padx=20, pady=16)
        header.pack(fill="x")
        tk.Label(
            header,
            text="Required Tools & Dependencies Check",
            font=("Segoe UI", 15, "bold"),
            bg=p.bg_canvas,
            fg=p.fg_primary,
        ).pack(anchor="w")
        wrap_label(
            tk.Label(
                header,
                text="TamilPatch checks all required tools before processing any game files so no time is wasted.",
                font=("Segoe UI", 9),
                bg=p.bg_canvas,
                fg=p.fg_secondary,
            ),
            680,
        ).pack(fill="x", pady=(4, 0))

        footer = tk.Frame(self, bg=p.bg_card, padx=20, pady=12, highlightbackground=p.border, highlightthickness=1)
        footer.pack(fill="x", side="bottom")
        self.status_lbl = tk.Label(footer, text="", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_primary)
        self.status_lbl.pack(side="left")

        self.continue_btn = ttk.Button(footer, text="Continue", style="Accent.TButton", command=self._on_continue)
        self.continue_btn.pack(side="right", padx=(8, 0))
        ttk.Button(footer, text="Close", style="Secondary.TButton", command=self.destroy).pack(side="right")

        # Packed after the footer so the buttons always stay visible.
        page = ScrollFrame(self, bg=p.bg_canvas, padx=20)
        page.pack(fill="both", expand=True)
        self.cards_frame = page.body

    def _refresh(self) -> None:
        for w in self.cards_frame.winfo_children():
            w.destroy()

        self.report = self.engine.check_all(self.specs)
        self.resolved = self.report.ok
        p = self.palette

        for res in self.report.results:
            card = tk.Frame(
                self.cards_frame,
                bg=p.bg_card,
                padx=14,
                pady=12,
                highlightbackground=p.border,
                highlightthickness=1,
            )
            card.pack(fill="x", pady=6)

            top = tk.Frame(card, bg=p.bg_card)
            top.pack(fill="x")
            tk.Label(
                top,
                text=res.spec.display_name,
                font=("Segoe UI", 11, "bold"),
                bg=p.bg_card,
                fg=p.fg_primary,
            ).pack(side="left")

            badge_bg = p.success_bg if res.ok else (p.error_bg if res.status == "checksum_mismatch" else p.warn_bg)
            badge_fg = p.success_fg if res.ok else (p.error_fg if res.status == "checksum_mismatch" else p.warn_fg)
            badge_txt = "VERIFIED" if res.ok else res.status.replace("_", " ").upper()
            tk.Label(
                top,
                text=f"  {badge_txt}  ",
                font=("Segoe UI", 8, "bold"),
                bg=badge_bg,
                fg=badge_fg,
                pady=2,
            ).pack(side="right")

            tk.Label(
                card,
                text=f"License: {res.spec.license_name}  •  Tier: {res.spec.tier}",
                font=("Segoe UI", 8),
                bg=p.bg_card,
                fg=p.fg_muted,
            ).pack(anchor="w", pady=(2, 4))

            wrap_label(
                tk.Label(card, text=res.spec.reason_plain_english, font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary),
                640,
            ).pack(fill="x")

            wrap_label(
                tk.Label(
                    card,
                    text=res.message,
                    font=("Segoe UI", 9, "italic"),
                    bg=p.bg_card,
                    fg=p.success_fg if res.ok else p.error_fg,
                ),
                640,
            ).pack(fill="x", pady=(4, 8))

            btns = tk.Frame(card, bg=p.bg_card)
            btns.pack(fill="x")
            ttk.Button(
                btns,
                text="Locate File...",
                style="Secondary.TButton",
                command=lambda s=res.spec: self._locate(s),
            ).pack(side="left", padx=(0, 8))
            if res.spec.official_url:
                ttk.Button(
                    btns,
                    text="Open Official Page",
                    style="Secondary.TButton",
                    command=lambda url=res.spec.official_url: webbrowser.open(url),
                ).pack(side="left", padx=(0, 8))
            if res.spec.auto_download_allowed and res.spec.download_url and not res.ok:
                ttk.Button(
                    btns,
                    text="Download (With Consent)",
                    style="Accent.TButton",
                    command=lambda s=res.spec: self._download(s),
                ).pack(side="left")

        if self.report.ok:
            self.status_lbl.config(text="All required dependencies are verified and ready!", fg=p.success_fg)
            self.continue_btn.state(["!disabled"])
        else:
            cnt = len(self.report.blocking_failures)
            self.status_lbl.config(text=f"{cnt} required dependency item(s) still need attention.", fg=p.error_fg)
            self.continue_btn.state(["disabled"])

    def _locate(self, spec: DependencySpec) -> None:
        filetypes = [("All files", "*.*")]
        if spec.expected_filename and spec.expected_filename.lower().endswith(".zip"):
            filetypes = [("ZIP archive", "*.zip"), ("All files", "*.*")]
        chosen = filedialog.askopenfilename(
            parent=self,
            title=f"Locate {spec.display_name}",
            filetypes=filetypes,
        )
        if not chosen:
            return
        res = self.engine.set_user_path(spec, chosen)
        if not res.ok:
            messagebox.showerror("Verification Failed", res.message, parent=self)
        self._refresh()

    def _download(self, spec: DependencySpec) -> None:
        if self._downloading:
            return
        ok = messagebox.askyesno(
            "Confirm Authorized Download",
            f"Download {spec.display_name}?\n\n"
            f"License: {spec.license_name}\n"
            f"Source: {spec.download_url}\n\n"
            "Click Yes to grant consent and download.",
            parent=self,
        )
        if not ok:
            return

        self._downloading = True
        self.status_lbl.config(text=f"Downloading {spec.display_name}...", fg=self.palette.info_fg)

        def worker() -> None:
            try:
                res = self.engine.download_with_consent(spec, consent_granted=True)
            except Exception as exc:
                self.ui.post(self._after_download, False, str(exc))
            else:
                self.ui.post(self._after_download, res.ok, res.message)

        threading.Thread(target=worker, daemon=True).start()

    def _after_download(self, ok: bool, msg: str) -> None:
        self._downloading = False
        if not ok:
            messagebox.showerror("Download Failed", msg, parent=self)
        self._refresh()

    def _on_continue(self) -> None:
        if self.report.ok:
            self.resolved = True
            self.destroy()
