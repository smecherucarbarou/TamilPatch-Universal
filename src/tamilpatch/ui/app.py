"""TamilPatch Universal — Modern 6-Step Guided Desktop Application."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from tamilpatch import APP_NAME, __version__
from tamilpatch.core.adapter_api import (
    GameAdapter,
    GameProfile,
    PlatformName,
    ResourceManifest,
)
from tamilpatch.core.db import TranslationDB, inspect_translation_db
from tamilpatch.core.glossary import flatten_glossary_terms
from tamilpatch.core.pipeline import BuildRunResult, UniversalPipeline
from tamilpatch.core.portability import (
    DiagnosticsLogger,
    backup_sqlite_db,
    default_app_dir,
    default_user_config_dir,
    display_path,
    safe_mkdir,
    win_path,
)
from tamilpatch.dependencies.preflight import PreflightEngine
from tamilpatch.engines.registry import create_adapter
from tamilpatch.profiles.loader import list_profiles
from tamilpatch.translation.jobs import TranslationProgress, translate_database
from tamilpatch.translation.llm_engine import LlamaCppEngine
from tamilpatch.translation.models import DEFAULT_MODEL, GUI_MODELS, HardwareInfo, MODELS, detect_hardware, model_status
from tamilpatch.translation.styles import DEFAULT_STYLE_ID, STYLE_PRESETS
from tamilpatch.ui.advanced_editor import AdvancedEditorWindow
from tamilpatch.ui.model_consent_dialog import ModelConsentDialog
from tamilpatch.ui.preflight_dialog import PreflightDialog
from tamilpatch.ui.themes import DARK_THEME, LIGHT_THEME, ThemePalette, apply_ttk_theme, enable_high_dpi
from tamilpatch.ui.widgets import ScrollFrame, UiQueue, size_window, ui_scale, wrap_label

WIZARD_STEPS = (
    ("Select Game", "Choose a supported game & folder"),
    ("Platform & Language", "Target platform & style"),
    ("Prepare Localization", "Preflight checks & catalog"),
    ("Translate or Import", "Import DB/CSV or run offline AI"),
    ("Build & Verify", "Package & verify output"),
    ("Finished", "Coverage dashboard & report"),
)

JOB_NAMES = {"prepare": "preparing the catalog", "translate": "translating", "build": "building the patch"}


@dataclass
class JobView:
    """What a job shows on its page. Kept outside the widgets so pages can be rebuilt at any time."""

    text: str
    tone: str = "fg_secondary"
    pct: float = 0.0
    busy: bool = False  # moving bar for steps without a known length


def fresh_output_dir(chosen: Path, game_id: str) -> Path:
    """Builds need a folder that does not exist yet; derive one when an existing folder is chosen."""
    if not win_path(chosen).exists():
        return chosen
    is_old_build = any(win_path(chosen / name).exists() for name in ("coverage.json", ".building"))
    base = chosen if is_old_build else chosen / f"TamilPatch-{game_id}"
    candidate, n = base, 2
    while win_path(candidate).exists():
        candidate, n = base.with_name(f"{base.name}-{n}"), n + 1
    return candidate


class TamilPatchUniversalApp:
    """Guided 6-step desktop localization platform for non-technical and power users."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        app_dir: Path | None = None,
        config_dir: Path | None = None,
        dark_mode: bool = False,
    ) -> None:
        self.root = root
        self.app_dir = Path(app_dir) if app_dir else default_app_dir()
        self.config_dir = Path(config_dir) if config_dir else default_user_config_dir(self.app_dir)
        self.models_root = self.config_dir / "ai_models"
        self.workspace_db_dir = self.config_dir / "catalogs"
        safe_mkdir(self.workspace_db_dir)

        self.logger = DiagnosticsLogger(self.config_dir / "logs")
        self.preflight = PreflightEngine(app_dir=self.app_dir, config_dir=self.config_dir)
        self.profiles: list[GameProfile] = list_profiles()
        self.hardware: HardwareInfo | None = None
        self.ui = UiQueue(root)

        self.palette: ThemePalette = DARK_THEME if dark_mode else LIGHT_THEME
        self.step_index: int = 0

        # Active session state
        self.selected_profile: GameProfile = self.profiles[0]
        self.adapter: GameAdapter = create_adapter(self.selected_profile, preflight=self.preflight)
        self.selected_platform: PlatformName = "ps5" if "ps5" in self.selected_profile.platforms and self.selected_profile.platforms["ps5"].status == "verified" else "pc"
        self.selected_style_id: str = DEFAULT_STYLE_ID
        self.selected_model_id: str = DEFAULT_MODEL
        self.game_dir_var = tk.StringVar()
        self.resources_dir_var = tk.StringVar()
        self.output_dir_var = tk.StringVar()
        self.db_path: Path = self.workspace_db_dir / f"{self.selected_profile.game_id}.sqlite"
        self.resources: ResourceManifest | None = None
        self.last_build: BuildRunResult | None = None

        # Translation job controls
        self._pause_ev = threading.Event()
        self._cancel_ev = threading.Event()
        self._engine: LlamaCppEngine | None = None
        self.job: str | None = None  # the one background job that may run at a time
        self.views = self._idle_views()
        self._status_widgets: dict[str, tuple[tk.Label, ttk.Progressbar]] = {}
        self._job_buttons: list[ttk.Button] = []
        self._editor: AdvancedEditorWindow | None = None
        self._showing_error = False

        self.root.title(f"{APP_NAME} v{__version__}")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.report_callback_exception = self._on_tk_error  # type: ignore[method-assign]

        self._apply_theme()
        self._build_shell()
        self.go_to_step(0)
        size_window(self.root, 1180, 820, min_size=(820, 520))
        threading.Thread(target=lambda: self.ui.post(self._on_hardware, detect_hardware()), daemon=True).start()

    @staticmethod
    def _idle_views() -> dict[str, JobView]:
        return {
            "prepare": JobView("Choose the folder, then click Verify & Prepare Catalog."),
            "translate": JobView("Idle. Click Start Offline Translation to translate pending rows."),
            "build": JobView("Ready to run preflight check and build."),
        }

    def _on_hardware(self, hardware: HardwareInfo) -> None:
        self.hardware = hardware
        if self.step_index == 1:
            self.go_to_step(1)

    def _on_tk_error(self, _exc_type: Any, exc: BaseException, _tb: Any) -> None:
        """Without this, errors in button handlers vanish because the packaged app has no console."""
        self.logger.log_exception("ui_callback", exc)
        if self._showing_error:
            return
        self._showing_error = True
        try:
            messagebox.showerror(
                "Unexpected Error",
                f"{type(exc).__name__}: {exc}\n\nClick Copy Diagnostics to report this problem.",
                parent=self.root,
            )
        finally:
            self._showing_error = False

    def _on_close(self) -> None:
        if self.job and not messagebox.askyesno(
            "Close TamilPatch?",
            f"TamilPatch is still {JOB_NAMES[self.job]}. Stop and close?\n\nSaved translations are kept.",
            parent=self.root,
        ):
            return
        self._cancel_ev.set()
        if self._engine:
            self._engine.close()
        if self._editor and self._editor.winfo_exists():
            self._editor.close()
        self.root.destroy()

    # ---------------- Background jobs ----------------
    def _start_job(
        self,
        kind: str,
        work: Callable[[], Any],
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self.job = kind
        self._sync_controls()

        def worker() -> None:
            try:
                result = work()
            except Exception as exc:
                self.logger.log_exception(f"{kind}_job", exc)
                self.ui.post(self._finish_job, on_error, exc)
            else:
                self.ui.post(self._finish_job, on_done, result)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_job(self, callback: Callable[[Any], None], outcome: Any) -> None:
        self.job = None
        self._sync_controls()
        callback(outcome)

    def _blocked_by_job(self) -> bool:
        if self.job:
            messagebox.showinfo(
                "Please Wait", f"TamilPatch is still {JOB_NAMES[self.job]}. Wait for it to finish first.", parent=self.root
            )
        return self.job is not None

    def _set_view(self, kind: str, text: str, tone: str = "fg_secondary", pct: float = 0.0, busy: bool = False) -> None:
        self.views[kind] = JobView(text, tone, pct, busy)
        self._show_view(kind)

    def _show_view(self, kind: str) -> None:
        if kind not in self._status_widgets:
            return  # Its page is not open; go_to_step shows the latest state when it is.
        label, bar = self._status_widgets[kind]
        view = self.views[kind]
        label.config(text=view.text, fg=getattr(self.palette, view.tone))
        moving = str(bar.cget("mode")) == "indeterminate"
        if view.busy and not moving:
            bar.configure(mode="indeterminate")
            bar.start(15)
        elif not view.busy:
            if moving:
                bar.stop()
                bar.configure(mode="determinate")
            bar.configure(value=view.pct)

    def _status_area(self, parent: tk.Misc, kind: str) -> None:
        bar = ttk.Progressbar(parent, maximum=100.0)
        bar.pack(fill="x", pady=(10, 6))
        label = wrap_label(tk.Label(parent, font=("Segoe UI", 9, "bold"), bg=self.palette.bg_card), 600)
        label.pack(fill="x", pady=(0, 10))
        self._status_widgets[kind] = (label, bar)
        self._show_view(kind)

    def _job_button(self, parent: tk.Misc, text: str, command: Callable[[], None], style: str = "Accent.TButton") -> ttk.Button:
        """A button that is only available while no background job is running."""
        btn = ttk.Button(parent, text=text, style=style, command=command)
        self._job_buttons.append(btn)
        return btn

    def _sync_controls(self) -> None:
        for btn in self._job_buttons:
            btn.state(["disabled" if self.job else "!disabled"])
        if "translate" in self._status_widgets:
            active = self.job == "translate" and not self._cancel_ev.is_set()
            for btn in (self.pause_tr_btn, self.cancel_tr_btn):
                btn.state(["!disabled" if active else "disabled"])
            self.pause_tr_btn.config(text="Resume" if active and self._pause_ev.is_set() else "Pause")

    # ---------------- Shell ----------------
    def _apply_theme(self) -> None:
        self.root.configure(bg=self.palette.bg_canvas)
        self.style = apply_ttk_theme(self.root, self.palette)

    def toggle_theme(self) -> None:
        self.palette = DARK_THEME if self.palette.name == "light" else LIGHT_THEME
        self._apply_theme()
        self.shell.destroy()  # Not every child: open dialogs and the editor must survive.
        self._build_shell()
        self.go_to_step(self.step_index)

    def _build_shell(self) -> None:
        p = self.palette
        self.shell = tk.Frame(self.root, bg=p.bg_canvas)
        self.shell.pack(fill="both", expand=True)

        # Left Sidebar
        self.sidebar = tk.Frame(self.shell, bg=p.bg_sidebar, width=int(250 * ui_scale(self.root)))
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=p.bg_sidebar, padx=20, pady=22)
        brand.pack(fill="x")
        tk.Label(
            brand,
            text="TamilPatch",
            font=("Segoe UI", 18, "bold"),
            bg=p.bg_sidebar,
            fg=p.fg_sidebar,
        ).pack(anchor="w")
        tk.Label(
            brand,
            text=f"Universal v{__version__}",
            font=("Segoe UI", 9, "bold"),
            bg=p.bg_sidebar,
            fg="#60A5FA",
        ).pack(anchor="w")

        self.step_widgets: list[tuple[tk.Frame, tk.Label, tk.Label]] = []
        steps_wrap = tk.Frame(self.sidebar, bg=p.bg_sidebar, padx=12)
        steps_wrap.pack(fill="x", pady=(8, 0))
        for idx, (title, sub) in enumerate(WIZARD_STEPS):
            row = tk.Frame(steps_wrap, bg=p.bg_sidebar, padx=10, pady=9, cursor="hand2")
            row.pack(fill="x", pady=2)
            t_lbl = tk.Label(row, text=f"{idx + 1}. {title}", font=("Segoe UI", 10, "bold"), bg=p.bg_sidebar, fg=p.fg_sidebar, anchor="w")
            t_lbl.pack(fill="x")
            s_lbl = tk.Label(row, text=sub, font=("Segoe UI", 8), bg=p.bg_sidebar, fg=p.fg_sidebar_muted, anchor="w")
            s_lbl.pack(fill="x")
            for w in (row, t_lbl, s_lbl):
                w.bind("<Button-1>", lambda _e, i=idx: self.go_to_step(i))
            self.step_widgets.append((row, t_lbl, s_lbl))

        # Sidebar bottom utilities
        bottom = tk.Frame(self.sidebar, bg=p.bg_sidebar, padx=14, pady=16)
        bottom.pack(side="bottom", fill="x")
        theme_label = "Switch to Dark Theme" if p.name == "light" else "Switch to Light Theme"
        ttk.Button(bottom, text=theme_label, style="Secondary.TButton", command=self.toggle_theme).pack(fill="x", pady=(0, 6))
        ttk.Button(bottom, text="Advanced Editor", style="Secondary.TButton", command=self.open_advanced_editor).pack(fill="x", pady=(0, 6))
        ttk.Button(bottom, text="Copy Diagnostics", style="Secondary.TButton", command=self.copy_diagnostics).pack(fill="x")

        # Main right pane
        right = tk.Frame(self.shell, bg=p.bg_canvas)
        right.pack(side="left", fill="both", expand=True)

        # Navigation footer (packed BEFORE content so it is never clipped)
        self.footer = tk.Frame(right, bg=p.bg_card, padx=24, pady=12, highlightbackground=p.border, highlightthickness=1)
        self.footer.pack(fill="x", side="bottom")
        self.next_btn = ttk.Button(self.footer, text="Next ->", style="Accent.TButton", command=self.next_step)
        self.next_btn.pack(side="right", padx=(8, 0))
        self.back_btn = ttk.Button(self.footer, text="<- Back", style="Secondary.TButton", command=self.prev_step)
        self.back_btn.pack(side="right")
        self.footer_info = tk.Label(self.footer, text="", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_muted)
        self.footer_info.pack(side="left")

        # Content area
        self.page = ScrollFrame(right, bg=p.bg_canvas, padx=28, pady=18)
        self.page.pack(fill="both", expand=True)
        self.content = self.page.body

    def go_to_step(self, index: int) -> None:
        self.step_index = max(0, min(len(WIZARD_STEPS) - 1, index))
        p = self.palette
        for i, (row, t_lbl, s_lbl) in enumerate(self.step_widgets):
            active = i == self.step_index
            bg = p.bg_sidebar_active if active else p.bg_sidebar
            fg = "#FFFFFF" if active else p.fg_sidebar_muted
            row.configure(bg=bg)
            t_lbl.configure(bg=bg, fg=fg)
            s_lbl.configure(bg=bg, fg="#93C5FD" if active else p.fg_sidebar_muted)

        self._status_widgets.clear()
        self._job_buttons.clear()
        for w in self.content.winfo_children():
            w.destroy()
        self.page.scroll_to_top()

        builders = [
            self._render_step_1_game,
            self._render_step_2_platform_lang,
            self._render_step_3_prepare,
            self._render_step_4_translate,
            self._render_step_5_build,
            self._render_step_6_finished,
        ]
        builders[self.step_index]()
        self._sync_controls()

        self.footer_info.config(
            text=f"Game: {self.selected_profile.title}  •  Platform: {self.selected_platform.upper()}  •  Step {self.step_index + 1} of {len(WIZARD_STEPS)}"
        )
        if self.step_index == 0:
            self.back_btn.state(["disabled"])
        else:
            self.back_btn.state(["!disabled"])
        if self.step_index == len(WIZARD_STEPS) - 1:
            self.next_btn.state(["disabled"])
        else:
            self.next_btn.state(["!disabled"])

    def next_step(self) -> None:
        if self.step_index < len(WIZARD_STEPS) - 1:
            self.go_to_step(self.step_index + 1)

    def prev_step(self) -> None:
        if self.step_index > 0:
            self.go_to_step(self.step_index - 1)

    def _select_profile(self, profile: GameProfile) -> None:
        if profile.status != "verified":
            messagebox.showinfo(
                "Planned Game Profile",
                f"{profile.title} is currently marked as '{profile.status.upper()}'.\n\n"
                f"{profile.summary}\n\n"
                "TamilPatch Universal never claims support for games that have not been individually tested.",
                parent=self.root,
            )
            return
        if profile.game_id == self.selected_profile.game_id or self._blocked_by_job():
            return
        self.selected_profile = profile
        self.adapter = create_adapter(profile, preflight=self.preflight)
        self.db_path = self.workspace_db_dir / f"{profile.game_id}.sqlite"
        # Pick first verified platform
        for plat in ("ps5", "pc", "ps4"):
            if plat in profile.platforms and profile.platforms[plat].status == "verified":  # type: ignore[index]
                self.selected_platform = plat  # type: ignore[assignment]
                break
        # Nothing from the previous game may carry over.
        self.resources = None
        self.last_build = None
        self.views = self._idle_views()
        for var in (self.game_dir_var, self.resources_dir_var, self.output_dir_var):
            var.set("")
        self.go_to_step(0)

    # ---------------- Step 1: Select Game ----------------
    def _render_step_1_game(self) -> None:
        p = self.palette
        tk.Label(self.content, text="1. Select Game", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        wrap_label(
            tk.Label(self.content, text="Choose a verified game below. Planned profiles are clearly labeled and will be enabled after individual verification.", font=("Segoe UI", 10), bg=p.bg_canvas, fg=p.fg_secondary), 600
        ).pack(fill="x", pady=(4, 14))

        grid = tk.Frame(self.content, bg=p.bg_canvas)
        grid.pack(fill="both", expand=True)

        for idx, prof in enumerate(self.profiles):
            r, c = divmod(idx, 2)
            is_selected = prof.game_id == self.selected_profile.game_id
            border_color = p.accent if is_selected else p.border
            card = tk.Frame(
                grid,
                bg=p.bg_card,
                padx=12,
                pady=9,
                highlightbackground=border_color,
                highlightthickness=2 if is_selected else 1,
                cursor="hand2",
            )
            card.grid(row=r, column=c, sticky="nsew", padx=6, pady=4)
            grid.columnconfigure(c, weight=1, uniform="cards")

            top = tk.Frame(card, bg=p.bg_card)
            top.pack(fill="x")
            s_bg = p.success_bg if prof.status == "verified" else p.badge_planned_bg
            s_fg = p.success_fg if prof.status == "verified" else p.badge_planned_fg
            tk.Label(top, text=f" {prof.status.upper()} ", font=("Segoe UI", 8, "bold"), bg=s_bg, fg=s_fg, pady=1).pack(side="right", anchor="n")
            wrap_label(
                tk.Label(top, text=prof.title, font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary), 200
            ).pack(side="left", fill="x", expand=True)

            wrap_label(
                tk.Label(
                    card,
                    text=f"Engine: {prof.engine.upper()}  •  {prof.version_hint}",
                    font=("Segoe UI", 8),
                    bg=p.bg_card,
                    fg=p.fg_muted,
                ),
                200,
            ).pack(fill="x", pady=(2, 6))

            # Platform badges
            badges = tk.Frame(card, bg=p.bg_card)
            badges.pack(anchor="w", pady=(0, 6))
            for pname in ("ps5", "pc", "ps4"):
                cap = prof.platforms.get(pname)  # type: ignore[arg-type]
                if not cap:
                    continue
                if cap.status == "verified":
                    bg_b, fg_b = p.success_bg, p.success_fg
                elif cap.status == "theoretical":
                    bg_b, fg_b = p.warn_bg, p.warn_fg
                else:
                    bg_b, fg_b = p.badge_planned_bg, p.badge_planned_fg
                tk.Label(
                    badges,
                    text=f" {pname.upper()}: {cap.status.title()} ",
                    font=("Segoe UI", 8, "bold"),
                    bg=bg_b,
                    fg=fg_b,
                ).pack(side="left", padx=(0, 6))

            wrap_label(
                tk.Label(card, text=prof.summary, font=("Segoe UI", 8), bg=p.bg_card, fg=p.fg_secondary), 200
            ).pack(fill="x")

            def _bind_card_click(widget: tk.Misc, pr: GameProfile = prof) -> None:
                widget.bind("<Button-1>", lambda _e, selected=pr: self._select_profile(selected))
                for child in widget.winfo_children():
                    _bind_card_click(child, pr)

            _bind_card_click(card)

    # ---------------- Step 2: Platform & Language ----------------
    def _render_step_2_platform_lang(self) -> None:
        p = self.palette
        tk.Label(self.content, text="2. Platform & Language Style", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        wrap_label(
            tk.Label(self.content, text=f"Configure target platform, language script, and optional offline AI settings for {self.selected_profile.title}.", font=("Segoe UI", 10), bg=p.bg_canvas, fg=p.fg_secondary), 600
        ).pack(fill="x", pady=(4, 16))

        # Platform Card
        card1 = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card1.pack(fill="x", pady=(0, 12))
        tk.Label(card1, text="Target Platform", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 6))
        self.plat_var = tk.StringVar(value=self.selected_platform)
        for pname, cap in self.selected_profile.platforms.items():
            state = "normal" if cap.status == "verified" else "disabled"
            tk.Radiobutton(
                card1,
                text=f"{pname.upper()} ({cap.status.title()}) — {cap.notes}",
                variable=self.plat_var,
                value=pname,
                state=state,
                bg=p.bg_card,
                fg=p.fg_primary,
                selectcolor=p.bg_canvas,
                activebackground=p.bg_card,
                activeforeground=p.fg_primary,
                justify="left",
                wraplength=int(760 * ui_scale(self.root)),
                command=lambda: setattr(self, "selected_platform", self.plat_var.get()),
            ).pack(anchor="w", pady=2)

        # Style Card
        card2 = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card2.pack(fill="x", pady=(0, 12))
        tk.Label(card2, text="Language & Translation Style", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 6))
        self.style_var = tk.StringVar(value=self.selected_style_id)
        for sid, st in STYLE_PRESETS.items():
            allowed = st.script_mode in self.selected_profile.supported_scripts
            tk.Radiobutton(
                card2,
                text=f"{st.display_name}" + ("" if allowed else " (Not yet verified for this game)"),
                variable=self.style_var,
                value=sid,
                state="normal" if allowed else "disabled",
                bg=p.bg_card,
                fg=p.fg_primary,
                selectcolor=p.bg_canvas,
                activebackground=p.bg_card,
                activeforeground=p.fg_primary,
                justify="left",
                wraplength=int(760 * ui_scale(self.root)),
                command=lambda: setattr(self, "selected_style_id", self.style_var.get()),
            ).pack(anchor="w", pady=2)

        # Hardware & AI Model Card
        card3 = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card3.pack(fill="x")
        tk.Label(card3, text="Offline AI Translation Model (Optional — Not Needed for Existing Translations)", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 4))
        tk.Label(
            card3,
            text=self._hardware_text(),
            font=("Segoe UI", 9),
            bg=p.bg_card,
            fg=p.info_fg,
        ).pack(anchor="w", pady=(0, 8))

        row = tk.Frame(card3, bg=p.bg_card)
        row.pack(fill="x")
        self.model_var = tk.StringVar(value=self.selected_model_id)
        cb = ttk.Combobox(row, textvariable=self.model_var, values=list(GUI_MODELS), state="readonly", width=24)
        cb.pack(side="left", padx=(0, 10))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._on_model_changed())
        ttk.Button(row, text="Check / Download Model...", style="Secondary.TButton", command=self._open_model_consent).pack(side="left")

        st = model_status(self.models_root, self.selected_model_id)
        self.model_status_lbl = tk.Label(
            card3,
            text=f"Status: {'Ready for offline translation' if st.ready_for_cpu else 'Not downloaded (optional)'}  •  Size: {st.model.size_gb:.2f} GB",
            font=("Segoe UI", 9),
            bg=p.bg_card,
            fg=p.success_fg if st.ready_for_cpu else p.fg_muted,
        )
        self.model_status_lbl.pack(anchor="w", pady=(8, 0))

    def _hardware_text(self) -> str:
        hw = self.hardware
        if hw is None:
            return "Detecting graphics hardware..."
        return f"Detected Hardware: {hw.gpu_name}  •  Recommended Inference: {hw.recommended_device.upper()}"

    def _ask_model_consent(self) -> bool:
        dlg = ModelConsentDialog(
            self.root, self.models_root, self.selected_model_id, palette=self.palette, hardware=self.hardware
        )
        self.root.wait_window(dlg)
        return dlg.completed

    def _on_model_changed(self) -> None:
        self.selected_model_id = self.model_var.get()
        st = model_status(self.models_root, self.selected_model_id)
        self.model_status_lbl.config(
            text=f"Status: {'Ready for offline translation' if st.ready_for_cpu else 'Not downloaded (optional)'}  •  Size: {st.model.size_gb:.2f} GB",
            fg=self.palette.success_fg if st.ready_for_cpu else self.palette.fg_muted,
        )

    def _open_model_consent(self) -> None:
        self._ask_model_consent()
        self._on_model_changed()

    # ---------------- Step 3: Prepare Localization ----------------
    def _render_step_3_prepare(self) -> None:
        p = self.palette
        tk.Label(self.content, text="3. Prepare Localization & Preflight Check", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        wrap_label(
            tk.Label(self.content, text="Verify required build tools first, then select your authorized game and localization resource folders.", font=("Segoe UI", 10), bg=p.bg_canvas, fg=p.fg_secondary), 600
        ).pack(fill="x", pady=(4, 14))

        # Preflight Card
        specs = self.adapter.required_dependencies("build_existing")
        pf_report = self.preflight.check_all(specs)
        pf_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        pf_card.pack(fill="x", pady=(0, 12))
        pf_top = tk.Frame(pf_card, bg=p.bg_card)
        pf_top.pack(fill="x")
        tk.Label(pf_top, text="Prerequisite Tools (Tier 1 — Build Existing)", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(side="left")
        badge_bg = p.success_bg if pf_report.ok else p.warn_bg
        badge_fg = p.success_fg if pf_report.ok else p.warn_fg
        badge_txt = "ALL VERIFIED" if pf_report.ok else f"{len(pf_report.blocking_failures)} MISSING"
        tk.Label(pf_top, text=f" {badge_txt} ", font=("Segoe UI", 8, "bold"), bg=badge_bg, fg=badge_fg).pack(side="right")

        msg = (
            "No external tools required for this engine (pure Python)."
            if not specs
            else ("All required tools are verified and ready." if pf_report.ok else "Click 'Resolve Dependencies...' to locate required tools before building.")
        )
        tk.Label(pf_card, text=msg, font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary).pack(anchor="w", pady=(4, 8))
        if specs:
            ttk.Button(pf_card, text="Resolve Dependencies...", style="Secondary.TButton", command=self._open_preflight).pack(anchor="w")

        # Folder Picker Card
        f_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        f_card.pack(fill="x", pady=(0, 12))

        if self.selected_profile.engine == "rage":
            self._path_row(f_card, "Stock RDR1 PS5 Game Folder (contains game/strings_ps5.rpf):", self.game_dir_var)
            self._path_row(f_card, "Authorized Exported Strings Folder (samples/strings):", self.resources_dir_var)
        else:
            self._path_row(f_card, "RE Engine Game Folder (re_chunk_000.pak) or Loose .msg Folder:", self.resources_dir_var)

        self._status_area(f_card, "prepare")
        self._job_button(f_card, "Verify & Prepare Catalog", self._prepare_catalog).pack(anchor="w")

    def _path_row(
        self, parent: tk.Misc, label: str, var: tk.StringVar, browse: Callable[[], None] | None = None
    ) -> None:
        p = self.palette
        tk.Label(parent, text=label, font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(6, 2))
        r = tk.Frame(parent, bg=p.bg_card)
        r.pack(fill="x")
        ttk.Button(r, text="Browse...", style="Secondary.TButton", command=browse or (lambda: self._browse_dir(var))).pack(side="right")
        tk.Entry(r, textvariable=var, bg=p.bg_input, fg=p.fg_primary, insertbackground=p.fg_primary).pack(side="left", fill="x", expand=True, padx=(0, 8))

    def _browse_dir(self, var: tk.StringVar) -> None:
        chosen = filedialog.askdirectory(parent=self.root)
        if chosen:
            var.set(chosen)

    def _browse_output(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, title="Choose where to create the patch folder")
        if chosen:
            self.output_dir_var.set(str(fresh_output_dir(Path(chosen), self.selected_profile.game_id)))

    def _open_preflight(self) -> None:
        specs = self.adapter.required_dependencies("build_existing")
        dlg = PreflightDialog(self.root, self.preflight, specs, palette=self.palette)
        self.root.wait_window(dlg)
        self.go_to_step(self.step_index)

    def _open_db(self) -> TranslationDB:
        return TranslationDB(
            self.db_path,
            mode=STYLE_PRESETS[self.selected_style_id].script_mode,  # type: ignore[arg-type]
            game_id=self.selected_profile.game_id,
            platform=self.selected_platform,
            validation_profile=self.selected_profile.validation,
        )

    def _prepare_catalog(self) -> None:
        if self._blocked_by_job():
            return
        res_text = self.resources_dir_var.get().strip()
        game_text = self.game_dir_var.get().strip()
        if not res_text or not win_path(res_text).is_dir():
            messagebox.showerror("Missing Folder", "Please select a valid localization resources folder first.", parent=self.root)
            return
        is_rage = self.selected_profile.engine == "rage"
        if is_rage and (not game_text or not win_path(game_text).is_dir()):
            messagebox.showerror("Missing Folder", "Please select your stock game folder first.", parent=self.root)
            return
        res_dir = Path(res_text)
        game_dir = Path(game_text) if game_text else res_dir

        def work() -> tuple[ResourceManifest, dict[str, int]]:
            if is_rage:
                det = self.adapter.detect(game_dir)
                if not det.ok:
                    raise ValueError("\n".join([det.summary, *det.details]))
            with self._open_db() as db:
                # Only entries from this folder stay active; others keep their translations for later.
                return UniversalPipeline(self.adapter, self.preflight, self.logger).prepare_catalog(
                    game_dir, db, exports_dir=res_dir, replace_selection=True
                )

        self.resources = None
        self._set_view("prepare", "Scanning game files and preparing the catalog...", "info_fg", busy=True)
        self._start_job("prepare", work, self._on_prepared, self._on_prepare_error)

    def _on_prepared(self, result: tuple[ResourceManifest, dict[str, int]]) -> None:
        self.resources, stats = result
        text = f"Catalog ready! {stats['total']:,} entries loaded ({stats['inserted']:,} newly added)."
        if ignored := self.resources.metadata.get("ignored_patches"):
            text += f" Your installed TamilPatch patch ({', '.join(ignored)}) was skipped, so the original text is used."
        self._set_view("prepare", text, "success_fg", pct=100.0)

    def _on_prepare_error(self, exc: Exception) -> None:
        self._set_view("prepare", f"Error: {exc}", "error_fg")
        messagebox.showerror("Prepare Catalog Failed", str(exc), parent=self.root)

    # ---------------- Step 4: Translate or Import ----------------
    def _render_step_4_translate(self) -> None:
        p = self.palette
        tk.Label(self.content, text="4. Translate or Import Existing Translations", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        wrap_label(
            tk.Label(self.content, text="Import an existing SQLite/CSV/JSON translation catalog (no AI model required) OR translate untranslated strings offline.", font=("Segoe UI", 10), bg=p.bg_canvas, fg=p.fg_secondary), 600
        ).pack(fill="x", pady=(4, 14))

        # Status card
        s_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        s_card.pack(fill="x", pady=(0, 12))
        self.db_stats_lbl = tk.Label(
            s_card,
            text=self._db_stats_text(),
            font=("Segoe UI", 10, "bold"),
            bg=p.bg_card,
            fg=p.fg_primary,
        )
        self.db_stats_lbl.pack(anchor="w")

        # Option A: Zero-Model Import
        imp_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        imp_card.pack(fill="x", pady=(0, 12))
        tk.Label(imp_card, text="Option A — Use Existing Translations (Zero AI Model Download)", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 6))
        ib = tk.Frame(imp_card, bg=p.bg_card)
        ib.pack(fill="x")
        self._job_button(ib, "Load Existing SQLite Database...", self._import_sqlite, "Secondary.TButton").pack(side="left", padx=(0, 8))
        self._job_button(ib, "Import CSV / JSON...", self._import_csv_json, "Secondary.TButton").pack(side="left", padx=(0, 8))
        ttk.Button(ib, text="Open Advanced Editor", style="Secondary.TButton", command=self.open_advanced_editor).pack(side="left")

        # Option B: Offline AI Translation
        ai_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        ai_card.pack(fill="x")
        tk.Label(ai_card, text=f"Option B — Offline AI Translation: {MODELS[self.selected_model_id].display_name}", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 6))

        ab = tk.Frame(ai_card, bg=p.bg_card)
        ab.pack(fill="x")
        self.start_tr_btn = self._job_button(ab, "Start Offline Translation", self._start_translation)
        self.start_tr_btn.pack(side="left", padx=(0, 8))
        self.pause_tr_btn = ttk.Button(ab, text="Pause", style="Secondary.TButton", command=self._toggle_pause)
        self.pause_tr_btn.pack(side="left", padx=(0, 8))
        self.cancel_tr_btn = ttk.Button(ab, text="Cancel", style="Secondary.TButton", command=self._cancel_translation)
        self.cancel_tr_btn.pack(side="left")
        self._status_area(ai_card, "translate")

    def _current_db_stats(self) -> dict[str, Any]:
        if not win_path(self.db_path).is_file():
            return {"total": 0, "ready": 0, "by_status": {}, "by_category": {}, "cache_entries": 0}
        with TranslationDB(self.db_path) as db:
            return db.stats()

    def _db_stats_text(self) -> str:
        st = self._current_db_stats()
        return (
            f"Active Catalog ({self.db_path.name}):  Total: {st['total']:,}  |  Ready: {st['ready']:,}  |  "
            f"Untranslated: {st['by_status'].get('untranslated', 0):,}"
        )

    def _refresh_db_stats(self) -> None:
        if self.step_index == 3:
            self.db_stats_lbl.config(text=self._db_stats_text())

    def _import_sqlite(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Select Existing Translation SQLite Database",
            filetypes=[("SQLite Database", "*.sqlite *.db"), ("All files", "*.*")],
        )
        if not chosen:
            return
        try:
            incoming = inspect_translation_db(Path(chosen), self.selected_profile.game_id)
            if Path(chosen).resolve() == self.db_path.resolve():
                messagebox.showinfo("Already Loaded", "This database is already the active catalog.", parent=self.root)
                return
            note = ""
            current = self._current_db_stats()
            if current["total"]:
                if not messagebox.askyesno(
                    "Replace Current Catalog?",
                    f"This replaces your current catalog ({current['ready']:,} ready translations) with "
                    f"{Path(chosen).name} ({incoming['ready']:,} ready translations).\n\n"
                    "A backup of the current catalog is saved first. Continue?",
                    parent=self.root,
                ):
                    return
                if self._editor and self._editor.winfo_exists():
                    self._editor.close()
                backup = self.workspace_db_dir / "backups" / f"{self.db_path.stem}-{time.strftime('%Y%m%d-%H%M%S')}.sqlite"
                backup_sqlite_db(self.db_path, backup)
                note = f"\n\nYour previous catalog was saved to:\n{display_path(backup)}"
            backup_sqlite_db(Path(chosen), self.db_path)
            self._refresh_db_stats()
            messagebox.showinfo(
                "Database Imported",
                f"Loaded {incoming['ready']:,} ready translations (zero AI model required).{note}",
                parent=self.root,
            )
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc), parent=self.root)

    def _import_csv_json(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Import Translations (CSV or JSON)",
            filetypes=[("CSV / JSON", "*.csv *.json"), ("All files", "*.*")],
        )
        if not chosen:
            return
        try:
            with TranslationDB(self.db_path, validation_profile=self.selected_profile.validation) as db:
                res = db.import_translations_file(Path(chosen))
            self._refresh_db_stats()
            messagebox.showinfo(
                "Import Complete",
                f"Updated: {res['updated']:,}\nFailed validation: {res['failed_validation']:,}\n"
                f"Skipped (empty or not in this catalog): {res['skipped']:,}",
                parent=self.root,
            )
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc), parent=self.root)

    def _start_translation(self) -> None:
        if self._blocked_by_job():
            return
        if not self._current_db_stats()["total"]:
            messagebox.showinfo("Prepare Catalog First", "Go back to Step 3 and prepare your localization resources first.", parent=self.root)
            return
        if not model_status(self.models_root, self.selected_model_id).ready_for_cpu and not self._ask_model_consent():
            return

        self._pause_ev.clear()
        self._cancel_ev.clear()
        style = STYLE_PRESETS[self.selected_style_id]
        profile = self.selected_profile
        self._engine = LlamaCppEngine(
            self.models_root,
            self.selected_model_id,
            device="auto",
            note=lambda msg: self.ui.post(self._on_engine_note, msg),
            cancel=self._cancel_ev,
        )

        def work() -> TranslationProgress:
            with self._open_db() as db:
                return translate_database(
                    db,
                    self._engine,
                    terms=flatten_glossary_terms(profile.glossary) if profile.glossary else {},
                    style=style,
                    pause=self._pause_ev,
                    cancel=self._cancel_ev,
                    progress_cb=lambda prog: self.ui.post(self._on_translation_progress, prog),
                    validation_profile=profile.validation,
                    script_mode=style.script_mode,  # type: ignore[arg-type]
                )

        self._set_view("translate", "Loading pending rows...", "info_fg", busy=True)
        self._start_job("translate", work, self._on_translation_done, self._on_translation_error)

    def _on_engine_note(self, msg: str) -> None:
        if self.job == "translate" and not self._cancel_ev.is_set():
            self._set_view("translate", msg, "info_fg", busy=True)

    def _on_translation_progress(self, prog: TranslationProgress) -> None:
        self._refresh_db_stats()
        if self._cancel_ev.is_set():
            return
        pct = (100.0 * prog.done / prog.total) if prog.total else 100.0
        eta_m, eta_s = divmod(int(prog.eta_seconds), 60)
        self._set_view(
            "translate",
            ("PAUSED  •  " if self._pause_ev.is_set() else "")
            + f"[{prog.device}] {prog.done:,}/{prog.total:,} ({pct:.1f}%)  •  "
            f"New: {prog.new_translations:,}  Cache: {prog.cache_hits:,}  Failed: {prog.failures:,}  •  "
            f"ETA: {eta_m}m {eta_s:02d}s",
            pct=pct,
        )

    def _toggle_pause(self) -> None:
        if self.job != "translate":
            return
        view = self.views["translate"]
        if self._pause_ev.is_set():
            self._pause_ev.clear()
            self._set_view("translate", view.text.removeprefix("PAUSED  •  "), pct=view.pct, busy=view.busy)
        else:
            self._pause_ev.set()
            self._set_view("translate", f"PAUSED  •  {view.text}", pct=view.pct)
        self._sync_controls()

    def _cancel_translation(self) -> None:
        if self.job != "translate":
            return
        self._cancel_ev.set()
        self._set_view("translate", "Stopping...", "info_fg", busy=True)
        self._sync_controls()
        if self._engine:
            self._engine.close()  # Ends the request in progress instead of waiting for the model.

    def _on_translation_done(self, prog: TranslationProgress) -> None:
        self._refresh_db_stats()
        counts = f"{prog.done:,} of {prog.total:,} rows processed, {prog.failures:,} failed validation"
        if self._cancel_ev.is_set():
            text, tone = f"Stopped. {counts}. Progress is saved; click Start to continue.", "warn_fg"
        elif prog.total == 0:
            text, tone = "Nothing left to translate.", "success_fg"
        else:
            text, tone = f"Finished. {counts}.", "success_fg"
        self._set_view("translate", text, tone, pct=100.0 * prog.done / prog.total if prog.total else 100.0)

    def _on_translation_error(self, exc: Exception) -> None:
        self._refresh_db_stats()
        self._set_view("translate", f"Error: {exc}", "error_fg")
        messagebox.showerror("Translation Error", str(exc), parent=self.root)

    # ---------------- Step 5: Build & Verify ----------------
    def _render_step_5_build(self) -> None:
        p = self.palette
        tk.Label(self.content, text="5. Build & Verify Patch", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        wrap_label(
            tk.Label(self.content, text="Builds always write into a fresh output folder and never modify your stock game installation.", font=("Segoe UI", 10), bg=p.bg_canvas, fg=p.fg_secondary), 600
        ).pack(fill="x", pady=(4, 14))

        card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card.pack(fill="x")

        self._path_row(card, "Output Folder (a new folder is always created):", self.output_dir_var, self._browse_output)
        self._status_area(card, "build")
        self.build_btn = self._job_button(card, "Build & Verify Patch", self._run_build)
        self.build_btn.pack(anchor="w")

    def _run_build(self) -> None:
        if self._blocked_by_job():
            return
        out_str = self.output_dir_var.get().strip()
        if not out_str:
            messagebox.showerror("Output Folder Required", "Choose an output folder first.", parent=self.root)
            return
        if self.resources is None:
            messagebox.showerror("Prepare Catalog First", "Go back to Step 3 and prepare your localization resources first.", parent=self.root)
            return

        # Mandatory Tier-1 preflight modal BEFORE starting worker thread
        specs = self.adapter.required_dependencies("build_existing")
        if specs and not self.preflight.check_all(specs).ok:
            dlg = PreflightDialog(self.root, self.preflight, specs, palette=self.palette)
            self.root.wait_window(dlg)
            if not dlg.resolved:
                return

        out_dir = fresh_output_dir(Path(out_str), self.selected_profile.game_id)
        self.output_dir_var.set(str(out_dir))
        game_text = self.game_dir_var.get().strip()
        resources = self.resources
        script_mode = STYLE_PRESETS[self.selected_style_id].script_mode

        def on_prog(_stage: str, msg: str, pct: float) -> None:
            self.ui.post(self._set_view, "build", msg, "fg_secondary", pct)

        def work() -> BuildRunResult:
            with self._open_db() as db:
                return UniversalPipeline(self.adapter, self.preflight, self.logger).build_patch(
                    db=db,
                    resources=resources,
                    output_dir=out_dir,
                    game_dir=Path(game_text) if game_text else None,
                    script_mode=script_mode,  # type: ignore[arg-type]
                    progress_cb=on_prog,
                )

        self._set_view("build", "Starting build...")
        self._start_job("build", work, self._on_build_done, self._on_build_error)

    def _on_build_done(self, result: BuildRunResult) -> None:
        self.last_build = result
        self._set_view("build", "Build finished. See Step 6 for the report.", "success_fg", pct=100.0)
        self.go_to_step(5)

    def _on_build_error(self, exc: Exception) -> None:
        self._set_view("build", f"Build failed: {exc}", "error_fg")
        messagebox.showerror("Build Failed", str(exc), parent=self.root)

    # ---------------- Step 6: Finished ----------------
    def _render_step_6_finished(self) -> None:
        p = self.palette
        tk.Label(self.content, text="6. Finished — Verified Build Report", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")

        card = tk.Frame(self.content, bg=p.bg_card, padx=18, pady=16, highlightbackground=p.border, highlightthickness=1)
        card.pack(fill="both", expand=True, pady=(12, 0))

        if self.last_build is None:
            tk.Label(
                card,
                text="No build has been run in this session yet. Complete Step 5 to view your verified coverage dashboard.",
                font=("Segoe UI", 10),
                bg=p.bg_card,
                fg=p.fg_secondary,
            ).pack(anchor="w")
            return

        art = self.last_build.artifact
        ver = self.last_build.verification
        passed = ver.ok and art.applied_rows > 0
        if not ver.ok:
            status_txt = "VERIFICATION WARNINGS FOUND"
        elif not passed:
            status_txt = "NO TRANSLATIONS FIT INTO THE GAME FILES"
        else:
            status_txt = "VERIFIED — ROUND-TRIP INTEGRITY PASSED"
        tk.Label(
            card,
            text=status_txt,
            font=("Segoe UI", 11, "bold"),
            bg=p.success_bg if passed else p.error_bg,
            fg=p.success_fg if passed else p.error_fg,
            padx=10,
            pady=6,
        ).pack(anchor="w", pady=(0, 12))

        lines = [
            f"Game: {self.selected_profile.title} ({self.selected_platform.upper()})",
            f"Output Folder: {display_path(art.output_dir)}",
            f"Translations Integrated: {art.applied_rows:,}",
            f"Capacity Overflow: {art.overflow_rows:,}   |   Rejected: {art.rejected_rows:,}",
            f"Verified Output Files: {ver.verified_files}",
        ]
        for ln in lines:
            wrap_label(tk.Label(card, text=ln, font=("Segoe UI", 10), bg=p.bg_card, fg=p.fg_primary), 600).pack(fill="x", pady=2)

        if art.output_files:
            tk.Label(card, text="SHA-256 Output Checksums:", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).pack(anchor="w", pady=(10, 4))
            for rel, digest in list(art.output_files.items())[:8]:
                tk.Label(card, text=f"  • {rel}: {digest}", font=("Consolas", 8), bg=p.bg_card, fg=p.fg_secondary).pack(anchor="w")

    # ---------------- Shared Utilities ----------------
    def open_advanced_editor(self) -> None:
        if self._editor and self._editor.winfo_exists():
            if self._editor.profile is self.selected_profile:
                self._editor.deiconify()
                self._editor.lift()
                self._editor.focus_force()
                return
            self._editor.close()
        self._editor = AdvancedEditorWindow(self.root, self._open_db(), self.selected_profile, palette=self.palette)

    def copy_diagnostics(self) -> None:
        report = self.logger.format_diagnostics(
            {
                "Active Game": self.selected_profile.game_id,
                "Platform": self.selected_platform,
                "Theme": self.palette.name,
                "Hardware": self.hardware.gpu_name if self.hardware else "detecting",
                "Catalog DB": display_path(self.db_path),
            }
        )
        self.root.clipboard_clear()
        self.root.clipboard_append(report)
        messagebox.showinfo("Diagnostics Copied", "Structured diagnostics have been copied to your clipboard.", parent=self.root)


def main() -> int:
    enable_high_dpi()
    root = tk.Tk()
    TamilPatchUniversalApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
