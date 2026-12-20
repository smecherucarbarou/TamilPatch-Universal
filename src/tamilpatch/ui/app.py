"""TamilPatch Universal — Modern 6-Step Guided Desktop Application."""
from __future__ import annotations

from pathlib import Path
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from tamilpatch import APP_NAME, __version__
from tamilpatch.core.adapter_api import (
    GameAdapter,
    GameProfile,
    PlatformName,
    ResourceManifest,
    ScriptMode,
)
from tamilpatch.core.db import TranslationDB
from tamilpatch.core.glossary import flatten_glossary_terms
from tamilpatch.core.pipeline import BuildRunResult, PreflightBlockedError, UniversalPipeline
from tamilpatch.core.portability import (
    DiagnosticsLogger,
    backup_sqlite_db,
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
from tamilpatch.translation.models import DEFAULT_MODEL, GUI_MODELS, MODELS, detect_hardware, model_status
from tamilpatch.translation.styles import DEFAULT_STYLE_ID, STYLE_PRESETS
from tamilpatch.ui.advanced_editor import AdvancedEditorWindow
from tamilpatch.ui.model_consent_dialog import ModelConsentDialog
from tamilpatch.ui.preflight_dialog import PreflightDialog
from tamilpatch.ui.themes import DARK_THEME, LIGHT_THEME, ThemePalette, apply_ttk_theme, enable_high_dpi

WIZARD_STEPS = (
    ("Select Game", "Choose a supported game & folder"),
    ("Platform & Language", "Target platform & style"),
    ("Prepare Localization", "Preflight checks & catalog"),
    ("Translate or Import", "Import DB/CSV or run offline AI"),
    ("Build & Verify", "Package & verify output"),
    ("Finished", "Coverage dashboard & report"),
)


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
        self.app_dir = Path(app_dir) if app_dir else Path.cwd()
        self.config_dir = Path(config_dir) if config_dir else default_user_config_dir(self.app_dir)
        self.models_root = self.config_dir / "ai_models"
        self.workspace_db_dir = self.config_dir / "catalogs"
        safe_mkdir(self.workspace_db_dir)

        self.logger = DiagnosticsLogger(self.config_dir / "logs")
        self.preflight = PreflightEngine(app_dir=self.app_dir, config_dir=self.config_dir)
        self.profiles: list[GameProfile] = list_profiles()
        self.hardware = detect_hardware()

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
        self._translating = False

        self.root.title(f"{APP_NAME} v{__version__}")
        self.root.geometry("1180x820")
        self.root.minsize(980, 700)

        self._apply_theme()
        self._build_shell()
        self.go_to_step(0)

    def _apply_theme(self) -> None:
        self.root.configure(bg=self.palette.bg_canvas)
        self.style = apply_ttk_theme(self.root, self.palette)

    def toggle_theme(self) -> None:
        self.palette = DARK_THEME if self.palette.name == "light" else LIGHT_THEME
        self._apply_theme()
        for w in self.root.winfo_children():
            w.destroy()
        self._build_shell()
        self.go_to_step(self.step_index)

    def _build_shell(self) -> None:
        p = self.palette
        self.shell = tk.Frame(self.root, bg=p.bg_canvas)
        self.shell.pack(fill="both", expand=True)

        # Left Sidebar
        self.sidebar = tk.Frame(self.shell, bg=p.bg_sidebar, width=250)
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
        self.footer_info = tk.Label(self.footer, text="", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_muted)
        self.footer_info.pack(side="left")
        self.next_btn = ttk.Button(self.footer, text="Next ->", style="Accent.TButton", command=self.next_step)
        self.next_btn.pack(side="right", padx=(8, 0))
        self.back_btn = ttk.Button(self.footer, text="<- Back", style="Secondary.TButton", command=self.prev_step)
        self.back_btn.pack(side="right")

        # Content area
        self.content = tk.Frame(right, bg=p.bg_canvas, padx=28, pady=18)
        self.content.pack(fill="both", expand=True)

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

        for w in self.content.winfo_children():
            w.destroy()

        builders = [
            self._render_step_1_game,
            self._render_step_2_platform_lang,
            self._render_step_3_prepare,
            self._render_step_4_translate,
            self._render_step_5_build,
            self._render_step_6_finished,
        ]
        builders[self.step_index]()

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
        self.selected_profile = profile
        self.adapter = create_adapter(profile, preflight=self.preflight)
        self.db_path = self.workspace_db_dir / f"{profile.game_id}.sqlite"
        # Pick first verified platform
        for plat in ("ps5", "pc", "ps4"):
            if plat in profile.platforms and profile.platforms[plat].status == "verified":  # type: ignore[index]
                self.selected_platform = plat  # type: ignore[assignment]
                break
        self.resources = None
        self.go_to_step(0)

    # ---------------- Step 1: Select Game ----------------
    def _render_step_1_game(self) -> None:
        p = self.palette
        tk.Label(self.content, text="1. Select Game", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        tk.Label(
            self.content,
            text="Choose a verified game below. Planned profiles are clearly labeled and will be enabled after individual verification.",
            font=("Segoe UI", 10),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
        ).pack(anchor="w", pady=(4, 14))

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
            grid.columnconfigure(c, weight=1)

            top = tk.Frame(card, bg=p.bg_card)
            top.pack(fill="x")
            tk.Label(top, text=prof.title, font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(side="left")

            s_bg = p.success_bg if prof.status == "verified" else p.badge_planned_bg
            s_fg = p.success_fg if prof.status == "verified" else p.badge_planned_fg
            tk.Label(top, text=f" {prof.status.upper()} ", font=("Segoe UI", 8, "bold"), bg=s_bg, fg=s_fg, pady=1).pack(side="right")

            tk.Label(
                card,
                text=f"Engine: {prof.engine.upper()}  •  {prof.version_hint}",
                font=("Segoe UI", 8),
                bg=p.bg_card,
                fg=p.fg_muted,
            ).pack(anchor="w", pady=(2, 6))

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

            tk.Label(
                card,
                text=prof.summary,
                font=("Segoe UI", 8),
                bg=p.bg_card,
                fg=p.fg_secondary,
                wraplength=390,
                justify="left",
            ).pack(anchor="w")

            def _bind_card_click(widget: tk.Misc, pr: GameProfile = prof) -> None:
                widget.bind("<Button-1>", lambda _e, selected=pr: self._select_profile(selected))
                for child in widget.winfo_children():
                    _bind_card_click(child, pr)

            _bind_card_click(card)

    # ---------------- Step 2: Platform & Language ----------------
    def _render_step_2_platform_lang(self) -> None:
        p = self.palette
        tk.Label(self.content, text="2. Platform & Language Style", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        tk.Label(
            self.content,
            text=f"Configure target platform, language script, and optional offline AI settings for {self.selected_profile.title}.",
            font=("Segoe UI", 10),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
        ).pack(anchor="w", pady=(4, 16))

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
                command=lambda: setattr(self, "selected_style_id", self.style_var.get()),
            ).pack(anchor="w", pady=2)

        # Hardware & AI Model Card
        card3 = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card3.pack(fill="x")
        tk.Label(card3, text="Offline AI Translation Model (Optional — Not Needed for Existing Translations)", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 4))
        tk.Label(
            card3,
            text=f"Detected Hardware: {self.hardware.gpu_name}  •  Recommended Inference: {self.hardware.recommended_device.upper()}",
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
        ttk.Button(row, text="Check / Download Model (Consent Required)...", style="Secondary.TButton", command=self._open_model_consent).pack(side="left")

        st = model_status(self.models_root, self.selected_model_id)
        self.model_status_lbl = tk.Label(
            card3,
            text=f"Status: {'Ready for offline translation' if st.ready_for_cpu else 'Not downloaded (optional)'}  •  Size: {st.model.size_gb:.2f} GB",
            font=("Segoe UI", 9),
            bg=p.bg_card,
            fg=p.success_fg if st.ready_for_cpu else p.fg_muted,
        )
        self.model_status_lbl.pack(anchor="w", pady=(8, 0))

    def _on_model_changed(self) -> None:
        self.selected_model_id = self.model_var.get()
        st = model_status(self.models_root, self.selected_model_id)
        self.model_status_lbl.config(
            text=f"Status: {'Ready for offline translation' if st.ready_for_cpu else 'Not downloaded (optional)'}  •  Size: {st.model.size_gb:.2f} GB",
            fg=self.palette.success_fg if st.ready_for_cpu else self.palette.fg_muted,
        )

    def _open_model_consent(self) -> None:
        dlg = ModelConsentDialog(self.root, self.models_root, self.selected_model_id, palette=self.palette)
        self.root.wait_window(dlg)
        self._on_model_changed()

    # ---------------- Step 3: Prepare Localization ----------------
    def _render_step_3_prepare(self) -> None:
        p = self.palette
        tk.Label(self.content, text="3. Prepare Localization & Preflight Check", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        tk.Label(
            self.content,
            text="Verify required build tools first, then select your authorized game and localization resource folders.",
            font=("Segoe UI", 10),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
        ).pack(anchor="w", pady=(4, 14))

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

        self.prep_status_lbl = tk.Label(f_card, text="", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.info_fg)
        self.prep_status_lbl.pack(anchor="w", pady=(8, 8))
        ttk.Button(f_card, text="Verify & Prepare Catalog", style="Accent.TButton", command=self._prepare_catalog).pack(anchor="w")

    def _path_row(self, parent: tk.Misc, label: str, var: tk.StringVar) -> None:
        p = self.palette
        tk.Label(parent, text=label, font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(6, 2))
        r = tk.Frame(parent, bg=p.bg_card)
        r.pack(fill="x")
        tk.Entry(r, textvariable=var, bg=p.bg_input, fg=p.fg_primary, insertbackground=p.fg_primary).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(r, text="Browse...", style="Secondary.TButton", command=lambda v=var: self._browse_dir(v)).pack(side="right")

    def _browse_dir(self, var: tk.StringVar) -> None:
        chosen = filedialog.askdirectory(parent=self.root)
        if chosen:
            var.set(chosen)

    def _open_preflight(self) -> None:
        specs = self.adapter.required_dependencies("build_existing")
        dlg = PreflightDialog(self.root, self.preflight, specs, palette=self.palette)
        self.root.wait_window(dlg)
        self.go_to_step(self.step_index)

    def _prepare_catalog(self) -> None:
        res_dir = Path(self.resources_dir_var.get().strip())
        game_dir = Path(self.game_dir_var.get().strip()) if self.game_dir_var.get().strip() else res_dir
        if not str(res_dir).strip() or not win_path(res_dir).is_dir():
            messagebox.showerror("Missing Folder", "Please select a valid localization resources folder first.", parent=self.root)
            return
        if self.selected_profile.engine == "rage":
            det = self.adapter.detect(game_dir)
            if not det.ok:
                messagebox.showerror("Game Folder Check Failed", det.summary + "\n\n" + "\n".join(det.details), parent=self.root)
                return

        self.prep_status_lbl.config(text="Scanning and importing catalog...", fg=self.palette.info_fg)
        self.root.update_idletasks()
        try:
            pipeline = UniversalPipeline(self.adapter, self.preflight, self.logger)
            style = STYLE_PRESETS[self.selected_style_id]
            with TranslationDB(
                self.db_path,
                mode=style.script_mode,  # type: ignore[arg-type]
                game_id=self.selected_profile.game_id,
                platform=self.selected_platform,
                validation_profile=self.selected_profile.validation,
            ) as db:
                self.resources, stats = pipeline.prepare_catalog(game_dir, db, exports_dir=res_dir)
            self.prep_status_lbl.config(
                text=f"Catalog ready! {stats['total']:,} entries loaded ({stats['inserted']:,} newly added).",
                fg=self.palette.success_fg,
            )
        except Exception as exc:
            self.logger.log_exception("prepare_catalog", exc)
            self.prep_status_lbl.config(text=f"Error: {exc}", fg=self.palette.error_fg)
            messagebox.showerror("Prepare Catalog Failed", str(exc), parent=self.root)

    # ---------------- Step 4: Translate or Import ----------------
    def _render_step_4_translate(self) -> None:
        p = self.palette
        tk.Label(self.content, text="4. Translate or Import Existing Translations", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        tk.Label(
            self.content,
            text="Import an existing SQLite/CSV/JSON translation catalog (no AI model required) OR translate untranslated strings offline.",
            font=("Segoe UI", 10),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
        ).pack(anchor="w", pady=(4, 14))

        # Status card
        stats = self._current_db_stats()
        s_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        s_card.pack(fill="x", pady=(0, 12))
        self.db_stats_lbl = tk.Label(
            s_card,
            text=f"Active Catalog ({self.db_path.name}):  Total: {stats['total']:,}  |  Ready: {stats['ready']:,}  |  Untranslated: {stats['by_status'].get('untranslated', 0):,}",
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
        ttk.Button(ib, text="Load Existing SQLite Database...", style="Secondary.TButton", command=self._import_sqlite).pack(side="left", padx=(0, 8))
        ttk.Button(ib, text="Import CSV / JSON...", style="Secondary.TButton", command=self._import_csv_json).pack(side="left", padx=(0, 8))
        ttk.Button(ib, text="Open Advanced Editor", style="Secondary.TButton", command=self.open_advanced_editor).pack(side="left")

        # Option B: Offline AI Translation
        ai_card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=12, highlightbackground=p.border, highlightthickness=1)
        ai_card.pack(fill="x")
        tk.Label(ai_card, text=f"Option B — Offline AI Translation ({MODELS[self.selected_model_id].display_name})", font=("Segoe UI", 11, "bold"), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=(0, 6))

        self.tr_progress = tk.DoubleVar(value=0.0)
        ttk.Progressbar(ai_card, variable=self.tr_progress, maximum=100.0).pack(fill="x", pady=(4, 6))
        self.tr_status_lbl = tk.Label(ai_card, text="Idle. Click Start Offline Translation to translate pending rows.", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary)
        self.tr_status_lbl.pack(anchor="w", pady=(0, 8))

        ab = tk.Frame(ai_card, bg=p.bg_card)
        ab.pack(fill="x")
        self.start_tr_btn = ttk.Button(ab, text="Start Offline Translation", style="Accent.TButton", command=self._start_translation)
        self.start_tr_btn.pack(side="left", padx=(0, 8))
        self.pause_tr_btn = ttk.Button(ab, text="Pause", style="Secondary.TButton", command=self._toggle_pause)
        self.pause_tr_btn.pack(side="left", padx=(0, 8))
        self.cancel_tr_btn = ttk.Button(ab, text="Cancel", style="Secondary.TButton", command=self._cancel_translation)
        self.cancel_tr_btn.pack(side="left")

    def _current_db_stats(self) -> dict[str, Any]:
        if not win_path(self.db_path).is_file():
            return {"total": 0, "ready": 0, "by_status": {}, "by_category": {}, "cache_entries": 0}
        with TranslationDB(self.db_path) as db:
            return db.stats()

    def _import_sqlite(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self.root,
            title="Select Existing Translation SQLite Database",
            filetypes=[("SQLite Database", "*.sqlite *.db"), ("All files", "*.*")],
        )
        if not chosen:
            return
        try:
            backup_sqlite_db(Path(chosen), self.db_path)
            with TranslationDB(self.db_path) as db:
                st = db.stats()
            self.db_stats_lbl.config(
                text=f"Active Catalog ({self.db_path.name}):  Total: {st['total']:,}  |  Ready: {st['ready']:,}  |  Untranslated: {st['by_status'].get('untranslated', 0):,}"
            )
            messagebox.showinfo("Database Imported", f"Loaded {st['ready']:,} ready translations (zero AI model required).", parent=self.root)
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
                st = db.stats()
            self.db_stats_lbl.config(
                text=f"Active Catalog ({self.db_path.name}):  Total: {st['total']:,}  |  Ready: {st['ready']:,}  |  Untranslated: {st['by_status'].get('untranslated', 0):,}"
            )
            messagebox.showinfo("Import Complete", f"Updated {res['updated']:,} translations.", parent=self.root)
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc), parent=self.root)

    def _start_translation(self) -> None:
        if self._translating:
            return
        st = model_status(self.models_root, self.selected_model_id)
        if not st.ready_for_cpu:
            dlg = ModelConsentDialog(self.root, self.models_root, self.selected_model_id, palette=self.palette)
            self.root.wait_window(dlg)
            if not dlg.completed:
                return

        self._translating = True
        self._pause_ev.clear()
        self._cancel_ev.clear()
        self.start_tr_btn.state(["disabled"])

        def on_prog(prog: TranslationProgress) -> None:
            pct = (100.0 * prog.done / prog.total) if prog.total else 100.0
            eta_m, eta_s = divmod(int(prog.eta_seconds), 60)
            txt = (
                f"[{prog.device}] {prog.done:,}/{prog.total:,} ({pct:.1f}%)  •  "
                f"New: {prog.new_translations:,}  Cache: {prog.cache_hits:,}  Failed: {prog.failures:,}  •  "
                f"ETA: {eta_m}m {eta_s:02d}s"
            )
            self.root.after(0, lambda: (self.tr_progress.set(pct), self.tr_status_lbl.config(text=txt)))

        def worker() -> None:
            try:
                style = STYLE_PRESETS[self.selected_style_id]
                terms = flatten_glossary_terms(self.selected_profile.glossary) if self.selected_profile.glossary else {}
                engine = LlamaCppEngine(self.models_root, self.selected_model_id, device="auto", cancel=self._cancel_ev)
                with TranslationDB(
                    self.db_path,
                    mode=style.script_mode,  # type: ignore[arg-type]
                    game_id=self.selected_profile.game_id,
                    platform=self.selected_platform,
                    validation_profile=self.selected_profile.validation,
                ) as db:
                    translate_database(
                        db,
                        engine,
                        terms=terms,
                        style=style,
                        pause=self._pause_ev,
                        cancel=self._cancel_ev,
                        progress_cb=on_prog,
                        validation_profile=self.selected_profile.validation,
                        script_mode=style.script_mode,  # type: ignore[arg-type]
                    )
                self.root.after(0, self._on_translation_done)
            except Exception as exc:
                self.logger.log_exception("translation_job", exc)
                self.root.after(0, lambda: self._on_translation_error(str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_pause(self) -> None:
        if not self._translating:
            return
        if self._pause_ev.is_set():
            self._pause_ev.clear()
            self.pause_tr_btn.config(text="Pause")
        else:
            self._pause_ev.set()
            self.pause_tr_btn.config(text="Resume")

    def _cancel_translation(self) -> None:
        if self._translating:
            self._cancel_ev.set()

    def _on_translation_done(self) -> None:
        self._translating = False
        self.start_tr_btn.state(["!disabled"])
        self.tr_status_lbl.config(text="Translation job finished or paused safely (progress saved in SQLite).", fg=self.palette.success_fg)

    def _on_translation_error(self, err: str) -> None:
        self._translating = False
        self.start_tr_btn.state(["!disabled"])
        self.tr_status_lbl.config(text=f"Error: {err}", fg=self.palette.error_fg)
        messagebox.showerror("Translation Error", err, parent=self.root)

    # ---------------- Step 5: Build & Verify ----------------
    def _render_step_5_build(self) -> None:
        p = self.palette
        tk.Label(self.content, text="5. Build & Verify Patch", font=("Segoe UI", 18, "bold"), bg=p.bg_canvas, fg=p.fg_primary).pack(anchor="w")
        tk.Label(
            self.content,
            text="Builds always write into a fresh output folder and never modify your stock game installation.",
            font=("Segoe UI", 10),
            bg=p.bg_canvas,
            fg=p.fg_secondary,
        ).pack(anchor="w", pady=(4, 14))

        card = tk.Frame(self.content, bg=p.bg_card, padx=16, pady=14, highlightbackground=p.border, highlightthickness=1)
        card.pack(fill="x")

        self._path_row(card, "Fresh Output Folder (will be created):", self.output_dir_var)
        self.build_progress = tk.DoubleVar(value=0.0)
        ttk.Progressbar(card, variable=self.build_progress, maximum=100.0).pack(fill="x", pady=(14, 6))
        self.build_status_lbl = tk.Label(card, text="Ready to run preflight check and build.", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary)
        self.build_status_lbl.pack(anchor="w", pady=(0, 10))
        self.build_btn = ttk.Button(card, text="Build & Verify Patch", style="Accent.TButton", command=self._run_build)
        self.build_btn.pack(anchor="w")

    def _run_build(self) -> None:
        out_str = self.output_dir_var.get().strip()
        if not out_str:
            messagebox.showerror("Output Folder Required", "Choose a fresh output folder first.", parent=self.root)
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

        self.build_btn.state(["disabled"])
        out_dir = Path(out_str)
        game_dir = Path(self.game_dir_var.get().strip()) if self.game_dir_var.get().strip() else None
        style = STYLE_PRESETS[self.selected_style_id]

        def on_prog(_stage: str, msg: str, pct: float) -> None:
            self.root.after(0, lambda: (self.build_progress.set(pct), self.build_status_lbl.config(text=msg)))

        def worker() -> None:
            try:
                pipeline = UniversalPipeline(self.adapter, self.preflight, self.logger)
                with TranslationDB(
                    self.db_path,
                    mode=style.script_mode,  # type: ignore[arg-type]
                    game_id=self.selected_profile.game_id,
                    platform=self.selected_platform,
                    validation_profile=self.selected_profile.validation,
                ) as db:
                    res = pipeline.build_patch(
                        db=db,
                        resources=self.resources,  # type: ignore[arg-type]
                        output_dir=out_dir,
                        game_dir=game_dir,
                        script_mode=style.script_mode,  # type: ignore[arg-type]
                        progress_cb=on_prog,
                    )
                self.last_build = res
                self.root.after(0, lambda: (self.build_btn.state(["!disabled"]), self.go_to_step(5)))
            except PreflightBlockedError as exc:
                self.root.after(0, lambda: self._on_build_error(str(exc)))
            except Exception as exc:
                self.logger.log_exception("build_patch", exc)
                self.root.after(0, lambda: self._on_build_error(str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_build_error(self, err: str) -> None:
        self.build_btn.state(["!disabled"])
        self.build_status_lbl.config(text=f"Build failed: {err}", fg=self.palette.error_fg)
        messagebox.showerror("Build Failed", err, parent=self.root)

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
        status_txt = "VERIFIED — ROUND-TRIP INTEGRITY PASSED" if ver.ok else "VERIFICATION WARNINGS FOUND"
        tk.Label(
            card,
            text=status_txt,
            font=("Segoe UI", 11, "bold"),
            bg=p.success_bg if ver.ok else p.error_bg,
            fg=p.success_fg if ver.ok else p.error_fg,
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
            tk.Label(card, text=ln, font=("Segoe UI", 10), bg=p.bg_card, fg=p.fg_primary).pack(anchor="w", pady=2)

        if art.output_files:
            tk.Label(card, text="SHA-256 Output Checksums:", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).pack(anchor="w", pady=(10, 4))
            for rel, digest in list(art.output_files.items())[:8]:
                tk.Label(card, text=f"  • {rel}: {digest}", font=("Consolas", 8), bg=p.bg_card, fg=p.fg_secondary).pack(anchor="w")

    # ---------------- Shared Utilities ----------------
    def open_advanced_editor(self) -> None:
        style = STYLE_PRESETS[self.selected_style_id]
        db = TranslationDB(
            self.db_path,
            mode=style.script_mode,  # type: ignore[arg-type]
            game_id=self.selected_profile.game_id,
            platform=self.selected_platform,
            validation_profile=self.selected_profile.validation,
        )
        win = AdvancedEditorWindow(self.root, db, self.selected_profile, palette=self.palette)
        win.protocol("WM_DELETE_WINDOW", lambda: (db.close(), win.destroy()))

    def copy_diagnostics(self) -> None:
        report = self.logger.format_diagnostics(
            {
                "Active Game": self.selected_profile.game_id,
                "Platform": self.selected_platform,
                "Theme": self.palette.name,
                "Hardware": self.hardware.gpu_name,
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
