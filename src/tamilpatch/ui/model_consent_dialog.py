"""Explicit user consent dialog before downloading offline AI translation models."""
from __future__ import annotations

from pathlib import Path
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from tamilpatch.translation.models import (
    HardwareInfo,
    MODELS,
    detect_hardware,
    download_model_and_runtime,
    model_status,
)
from tamilpatch.ui.themes import LIGHT_THEME, ThemePalette


class ModelConsentDialog(tk.Toplevel):
    """Displays model size, disk space, license, hardware detection, and download progress."""

    def __init__(
        self,
        parent: tk.Misc,
        models_root: Path,
        model_id: str,
        palette: ThemePalette = LIGHT_THEME,
    ) -> None:
        super().__init__(parent)
        self.models_root = Path(models_root)
        self.model_id = model_id
        self.spec = MODELS[model_id]
        self.palette = palette
        self.hw: HardwareInfo = detect_hardware()
        self.status = model_status(self.models_root, model_id)
        self.completed = False

        self.title("Confirm Offline AI Model Download — TamilPatch Universal")
        self.geometry("620x430")
        self.resizable(False, False)
        self.configure(bg=palette.bg_canvas)
        self.transient(parent)  # type: ignore[arg-type]
        self.grab_set()

        self._build_ui()

    def _build_ui(self) -> None:
        p = self.palette
        wrap = tk.Frame(self, bg=p.bg_canvas, padx=22, pady=18)
        wrap.pack(fill="both", expand=True)

        tk.Label(
            wrap,
            text="Download Offline AI Translation Model?",
            font=("Segoe UI", 14, "bold"),
            bg=p.bg_canvas,
            fg=p.fg_primary,
        ).pack(anchor="w")

        tk.Label(
            wrap,
            text="AI models are ONLY needed to generate new translations. "
            "You never need to download a model when building from an existing translation database.",
            font=("Segoe UI", 9),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
            wraplength=560,
            justify="left",
        ).pack(anchor="w", pady=(4, 12))

        card = tk.Frame(wrap, bg=p.bg_card, padx=14, pady=12, highlightbackground=p.border, highlightthickness=1)
        card.pack(fill="x", pady=(0, 12))

        free_gb = self.status.available_disk_bytes / (1024**3)
        rows = [
            ("Model", f"{self.spec.display_name} ({self.spec.filename})"),
            ("License", f"{self.spec.license_name} (llama.cpp: MIT)"),
            ("Download Size", f"{self.spec.size_gb:.2f} GB (+ ~0.35 GB llama.cpp runtime)"),
            ("Available Disk Space", f"{free_gb:.2f} GB free"),
            ("Detected Hardware", f"{self.hw.gpu_name} -> Recommended: {self.hw.recommended_device.upper()}"),
            ("Current Status", "Ready" if self.status.ready_for_cpu else "Not downloaded yet"),
        ]
        for label, value in rows:
            row = tk.Frame(card, bg=p.bg_card)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=f"{label}:", width=20, anchor="w", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).pack(side="left")
            tk.Label(row, text=value, anchor="w", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_primary).pack(side="left", fill="x", expand=True)

        self.cuda_var = tk.BooleanVar(value=self.hw.cuda_available)
        tk.Checkbutton(
            wrap,
            text="Include NVIDIA CUDA acceleration runtime (recommended for NVIDIA GPUs)",
            variable=self.cuda_var,
            bg=p.bg_canvas,
            fg=p.fg_primary,
            selectcolor=p.bg_card,
            activebackground=p.bg_canvas,
        ).pack(anchor="w", pady=(0, 8))

        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(wrap, variable=self.progress_var, maximum=100.0)
        self.progress_bar.pack(fill="x", pady=(4, 4))

        self.msg_lbl = tk.Label(wrap, text="Waiting for your confirmation...", font=("Segoe UI", 9), bg=p.bg_canvas, fg=p.fg_secondary)
        self.msg_lbl.pack(anchor="w")

        btns = tk.Frame(wrap, bg=p.bg_canvas)
        btns.pack(fill="x", side="bottom", pady=(12, 0))
        self.dl_btn = ttk.Button(btns, text="I Consent — Download Model", style="Accent.TButton", command=self._start_download)
        self.dl_btn.pack(side="right", padx=(8, 0))
        self.cancel_btn = ttk.Button(btns, text="Cancel", style="Secondary.TButton", command=self.destroy)
        self.cancel_btn.pack(side="right")

    def _start_download(self) -> None:
        self.dl_btn.state(["disabled"])
        self.cancel_btn.state(["disabled"])

        def on_prog(msg: str, done: int, total: int) -> None:
            pct = (100.0 * done / total) if total > 0 else 0.0
            self.after(0, lambda: self._update_progress(msg, pct))

        def worker() -> None:
            try:
                download_model_and_runtime(
                    self.models_root,
                    self.model_id,
                    consent_granted=True,
                    cuda=self.cuda_var.get(),
                    progress_cb=on_prog,
                )
                self.after(0, self._on_done)
            except Exception as exc:
                self.after(0, lambda: self._on_error(str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _update_progress(self, msg: str, pct: float) -> None:
        self.msg_lbl.config(text=f"{msg} ({pct:.1f}%)")
        self.progress_var.set(pct)

    def _on_done(self) -> None:
        self.completed = True
        self.progress_var.set(100.0)
        self.msg_lbl.config(text="Model and runtime verified successfully!")
        messagebox.showinfo("Download Complete", f"{self.spec.display_name} is verified and ready for offline translation.", parent=self)
        self.destroy()

    def _on_error(self, err: str) -> None:
        self.dl_btn.state(["!disabled"])
        self.cancel_btn.state(["!disabled"])
        self.msg_lbl.config(text=f"Error: {err}", fg=self.palette.error_fg)
        messagebox.showerror("Download Failed", err, parent=self)
