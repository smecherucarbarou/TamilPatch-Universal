"""Explicit user consent dialog before downloading offline AI translation models."""
from __future__ import annotations

from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from tamilpatch.translation.models import (
    DownloadCancelled,
    HardwareInfo,
    MODELS,
    detect_hardware,
    download_model_and_runtime,
    model_status,
)
from tamilpatch.ui.themes import LIGHT_THEME, ThemePalette
from tamilpatch.ui.widgets import ScrollFrame, UiQueue, make_modal, size_window, wrap_label


class ModelConsentDialog(tk.Toplevel):
    """Displays model size, disk space, license, hardware detection, and download progress."""

    def __init__(
        self,
        parent: tk.Misc,
        models_root: Path,
        model_id: str,
        palette: ThemePalette = LIGHT_THEME,
        hardware: HardwareInfo | None = None,
    ) -> None:
        super().__init__(parent)
        self.models_root = Path(models_root)
        self.model_id = model_id
        self.spec = MODELS[model_id]
        self.palette = palette
        self.hw = hardware or detect_hardware()
        self.status = model_status(self.models_root, model_id)
        self.completed = False
        self.downloading = False
        self._cancel_ev = threading.Event()
        self._last_progress = ("", 0.0)  # stage shown last, and when
        self.ui = UiQueue(self)

        self.title("Confirm Offline AI Model Download — TamilPatch Universal")
        self.configure(bg=palette.bg_canvas)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._build_ui()
        size_window(self, 640, 440, min_size=(480, 320), parent=parent)
        make_modal(self, parent)

    def _build_ui(self) -> None:
        p = self.palette
        # The action area is packed first so it is always visible, whatever the window size.
        actions = tk.Frame(self, bg=p.bg_card, padx=20, pady=12, highlightbackground=p.border, highlightthickness=1)
        actions.pack(side="bottom", fill="x")
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(actions, variable=self.progress_var, maximum=100.0)
        self.progress_bar.pack(fill="x", pady=(0, 6))
        self.msg_lbl = wrap_label(
            tk.Label(actions, text="Nothing is downloaded until you click the button below.", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary)
        )
        self.msg_lbl.pack(fill="x", pady=(0, 8))
        self.dl_btn = ttk.Button(actions, text="I Consent — Download Model", style="Accent.TButton", command=self._start_download)
        self.dl_btn.pack(side="right", padx=(8, 0))
        self.cancel_btn = ttk.Button(actions, text="Cancel", style="Secondary.TButton", command=self._close)
        self.cancel_btn.pack(side="right")

        page = ScrollFrame(self, bg=p.bg_canvas, padx=22, pady=16)
        page.pack(fill="both", expand=True)
        wrap = page.body
        wrap_label(
            tk.Label(wrap, text="Download Offline AI Translation Model?", font=("Segoe UI", 14, "bold"), bg=p.bg_canvas, fg=p.fg_primary)
        ).pack(fill="x")
        wrap_label(
            tk.Label(
                wrap,
                text="AI models are ONLY needed to generate new translations. "
                "You never need to download a model when building from an existing translation database.",
                font=("Segoe UI", 9),
                bg=p.bg_canvas,
                fg=p.fg_secondary,
            ),
            560,
        ).pack(fill="x", pady=(4, 12))

        card = tk.Frame(wrap, bg=p.bg_card, padx=14, pady=12, highlightbackground=p.border, highlightthickness=1)
        card.pack(fill="x", pady=(0, 12))
        card.columnconfigure(1, weight=1)
        free_gb = self.status.available_disk_bytes / (1024**3)
        rows = [
            ("Model", f"{self.spec.display_name} ({Path(self.spec.filename).name})"),
            ("License", f"{self.spec.license_name} (llama.cpp: MIT)"),
            ("Download Size", f"{self.spec.size_gb:.2f} GB (+ up to 0.65 GB llama.cpp runtime)"),
            ("Available Disk Space", f"{free_gb:.2f} GB free"),
            ("Detected Hardware", f"{self.hw.gpu_name} -> Recommended: {self.hw.recommended_device.upper()}"),
            ("Current Status", "Ready" if self.status.ready_for_cpu else "Not downloaded yet"),
        ]
        for r, (label, value) in enumerate(rows):
            tk.Label(card, text=f"{label}:", anchor="w", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).grid(
                row=r, column=0, sticky="nw", padx=(0, 14), pady=2
            )
            wrap_label(tk.Label(card, text=value, font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_primary)).grid(
                row=r, column=1, sticky="ew", pady=2
            )

        self.cuda_var = tk.BooleanVar(value=self.hw.cuda_available)
        self.cuda_check = tk.Checkbutton(
            wrap,
            text="Include NVIDIA CUDA acceleration (recommended for NVIDIA GPUs)",
            variable=self.cuda_var,
            bg=p.bg_canvas,
            fg=p.fg_primary,
            selectcolor=p.bg_card,
            activebackground=p.bg_canvas,
            activeforeground=p.fg_primary,
        )
        self.cuda_check.pack(anchor="w")

    def _start_download(self) -> None:
        if self.downloading:
            return
        self.downloading = True
        self._cancel_ev.clear()
        self.dl_btn.state(["disabled"])
        self.cuda_check.configure(state="disabled")
        self._show_progress("Starting...", 0, 0)
        cuda = self.cuda_var.get()

        def on_prog(msg: str, done: int, total: int) -> None:
            now = time.monotonic()
            stage, shown_at = self._last_progress
            if msg == stage and 0 < done < total and now - shown_at < 0.1:
                return
            self._last_progress = (msg, now)
            self.ui.post(self._show_progress, msg, done, total)

        def worker() -> None:
            try:
                download_model_and_runtime(
                    self.models_root,
                    self.model_id,
                    consent_granted=True,
                    cuda=cuda,
                    progress_cb=on_prog,
                    cancel=self._cancel_ev,
                )
            except DownloadCancelled:
                pass
            except Exception as exc:
                self.ui.post(self._on_error, str(exc) or type(exc).__name__)
            else:
                self.ui.post(self._on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _show_progress(self, msg: str, done: int, total: int) -> None:
        if total > 0:
            self._stop_pulse()
            pct = 100.0 * done / total
            self.progress_var.set(pct)
            self.msg_lbl.config(
                text=f"{msg}  •  {done / 1024**3:.2f} / {total / 1024**3:.2f} GB ({pct:.1f}%)",
                fg=self.palette.fg_secondary,
            )
        else:  # Connecting or verifying: keep the bar moving so it never looks frozen.
            if str(self.progress_bar.cget("mode")) != "indeterminate":
                self.progress_bar.configure(mode="indeterminate")
                self.progress_bar.start(15)
            self.msg_lbl.config(text=msg, fg=self.palette.fg_secondary)

    def _stop_pulse(self) -> None:
        if str(self.progress_bar.cget("mode")) == "indeterminate":
            self.progress_bar.stop()
            self.progress_bar.configure(mode="determinate")

    def _on_done(self) -> None:
        self.downloading = False
        self.completed = True
        self._stop_pulse()
        self.progress_var.set(100.0)
        self.msg_lbl.config(text="Model and runtime verified successfully!", fg=self.palette.success_fg)
        messagebox.showinfo("Download Complete", f"{self.spec.display_name} is verified and ready for offline translation.", parent=self)
        self.destroy()

    def _on_error(self, err: str) -> None:
        self.downloading = False
        self._stop_pulse()
        self.progress_var.set(0.0)
        self.dl_btn.state(["!disabled"])
        self.cuda_check.configure(state="normal")
        self.msg_lbl.config(text=f"Error: {err}", fg=self.palette.error_fg)
        messagebox.showerror("Download Failed", err, parent=self)

    def _close(self) -> None:
        if self.downloading and not messagebox.askyesno(
            "Stop Download?",
            "Stop downloading? What is already downloaded is kept, and the next download continues from there.",
            parent=self,
        ):
            return
        self._cancel_ev.set()
        if self.winfo_exists():  # The download may have finished while the question was open.
            self.destroy()
