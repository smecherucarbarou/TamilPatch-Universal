"""Advanced Translation Editor, Coverage Dashboard, and CSV/JSON Manager."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any

from tamilpatch.core.adapter_api import GameProfile
from tamilpatch.core.db import TranslationDB
from tamilpatch.core.text_validation import check_subtitle_readability
from tamilpatch.ui.themes import LIGHT_THEME, ThemePalette


class AdvancedEditorWindow(tk.Toplevel):
    """Searchable translation editor with live validation, CSV/JSON I/O, and coverage summary."""

    def __init__(
        self,
        parent: tk.Misc,
        db: TranslationDB,
        profile: GameProfile,
        palette: ThemePalette = LIGHT_THEME,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.profile = profile
        self.palette = palette
        self.selected_id: str | None = None
        self.rows_cache: dict[str, dict[str, Any]] = {}

        self.title(f"Advanced Translation Editor — {profile.title}")
        self.geometry("1080x680")
        self.minsize(860, 540)
        self.configure(bg=palette.bg_canvas)

        self._build_ui()
        self.refresh_table()

    def _build_ui(self) -> None:
        p = self.palette

        # Top toolbar
        bar = tk.Frame(self, bg=p.bg_card, padx=14, pady=10, highlightbackground=p.border, highlightthickness=1)
        bar.pack(fill="x")

        tk.Label(bar, text="Search:", bg=p.bg_card, fg=p.fg_primary, font=("Segoe UI", 9, "bold")).pack(side="left")
        self.search_var = tk.StringVar()
        search_entry = tk.Entry(bar, textvariable=self.search_var, width=28, bg=p.bg_input, fg=p.fg_primary, insertbackground=p.fg_primary)
        search_entry.pack(side="left", padx=(6, 12))
        search_entry.bind("<Return>", lambda _e: self.refresh_table())

        tk.Label(bar, text="Status:", bg=p.bg_card, fg=p.fg_primary, font=("Segoe UI", 9, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="all")
        status_cb = ttk.Combobox(
            bar,
            textvariable=self.status_var,
            width=16,
            state="readonly",
            values=["all", "untranslated", "auto_translated", "manually_corrected", "approved", "failed_validation", "skipped"],
        )
        status_cb.pack(side="left", padx=(6, 12))
        status_cb.bind("<<ComboboxSelected>>", lambda _e: self.refresh_table())

        ttk.Button(bar, text="Filter", style="Secondary.TButton", command=self.refresh_table).pack(side="left", padx=(0, 8))
        ttk.Button(bar, text="Export CSV/JSON", style="Secondary.TButton", command=self._export_file).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="Import CSV/JSON", style="Secondary.TButton", command=self._import_file).pack(side="right")

        # Coverage summary strip
        self.summary_lbl = tk.Label(
            self,
            text="",
            bg=p.info_bg,
            fg=p.info_fg,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
            padx=14,
            pady=6,
        )
        self.summary_lbl.pack(fill="x")

        # Main split: table + editor pane
        body = tk.Frame(self, bg=p.bg_canvas, padx=14, pady=10)
        body.pack(fill="both", expand=True)

        cols = ("id", "category", "status", "source", "translation")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", height=14)
        self.tree.heading("id", text="Entry ID")
        self.tree.heading("category", text="Category")
        self.tree.heading("status", text="Status")
        self.tree.heading("source", text="Source (English)")
        self.tree.heading("translation", text="Translation")
        self.tree.column("id", width=180)
        self.tree.column("category", width=110)
        self.tree.column("status", width=120)
        self.tree.column("source", width=310)
        self.tree.column("translation", width=310)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        editor = tk.Frame(body, bg=p.bg_card, padx=14, pady=12, highlightbackground=p.border, highlightthickness=1)
        editor.pack(fill="x", pady=(10, 0))

        tk.Label(editor, text="Source Text:", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).pack(anchor="w")
        self.src_text = tk.Text(editor, height=2, wrap="word", bg=p.bg_canvas, fg=p.fg_primary, relief="flat", state="disabled")
        self.src_text.pack(fill="x", pady=(2, 8))

        tk.Label(editor, text="Translation (preserves tokens automatically checked):", font=("Segoe UI", 9, "bold"), bg=p.bg_card, fg=p.fg_muted).pack(anchor="w")
        self.tgt_text = tk.Text(editor, height=3, wrap="word", bg=p.bg_input, fg=p.fg_primary, insertbackground=p.fg_primary)
        self.tgt_text.pack(fill="x", pady=(2, 6))

        self.val_lbl = tk.Label(editor, text="Select a row above to edit.", font=("Segoe UI", 9), bg=p.bg_card, fg=p.fg_secondary)
        self.val_lbl.pack(anchor="w")

        ebtns = tk.Frame(editor, bg=p.bg_card)
        ebtns.pack(fill="x", pady=(8, 0))
        ttk.Button(ebtns, text="Save Edit", style="Secondary.TButton", command=lambda: self._save_edit(False)).pack(side="right", padx=(8, 0))
        ttk.Button(ebtns, text="Save & Approve", style="Accent.TButton", command=lambda: self._save_edit(True)).pack(side="right")

    def refresh_table(self) -> None:
        stats = self.db.stats()
        total = stats["total"]
        ready = stats["ready"]
        pct = (100.0 * ready / total) if total else 0.0
        self.summary_lbl.config(
            text=f"Coverage Dashboard — Total: {total:,}  |  Ready: {ready:,} ({pct:.1f}%)  |  "
            f"Untranslated: {stats['by_status'].get('untranslated', 0):,}  |  "
            f"Failed Validation: {stats['by_status'].get('failed_validation', 0):,}  |  "
            f"Cache Entries: {stats['cache_entries']:,}"
        )

        self.tree.delete(*self.tree.get_children())
        self.rows_cache.clear()
        rows = self.db.query_entries(
            search=self.search_var.get().strip(),
            status=self.status_var.get(),
            limit=400,
        )
        for r in rows:
            eid = r["id"]
            self.rows_cache[eid] = r
            self.tree.insert(
                "",
                "end",
                iid=eid,
                values=(
                    eid[-40:] if len(eid) > 40 else eid,
                    r["category"],
                    r["status"],
                    r["source"].replace("\n", " ")[:120],
                    r["translation"].replace("\n", " ")[:120],
                ),
            )

    def _on_select(self, _event: Any) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        eid = sel[0]
        row = self.rows_cache.get(eid)
        if not row:
            return
        self.selected_id = eid
        self.src_text.config(state="normal")
        self.src_text.delete("1.0", "end")
        self.src_text.insert("1.0", row["source"])
        self.src_text.config(state="disabled")

        self.tgt_text.delete("1.0", "end")
        self.tgt_text.insert("1.0", row["translation"])
        warnings = check_subtitle_readability(row["translation"]) if row["translation"] else []
        if row["validation_errors"]:
            self.val_lbl.config(text=f"Validation errors: {row['validation_errors']}", fg=self.palette.error_fg)
        elif warnings:
            self.val_lbl.config(text="Readability advisory: " + " | ".join(warnings), fg=self.palette.warn_fg)
        else:
            self.val_lbl.config(text=f"Editing: {eid}", fg=self.palette.fg_secondary)

    def _save_edit(self, approve: bool) -> None:
        if not self.selected_id:
            return
        val = self.tgt_text.get("1.0", "end-1c")
        errs = self.db.set_manual_translation(self.selected_id, val, approve=approve)
        if errs:
            self.val_lbl.config(text="Validation failed: " + "; ".join(errs), fg=self.palette.error_fg)
            messagebox.showerror("Validation Error", "\n".join(errs), parent=self)
            return
        self.val_lbl.config(text="Saved successfully!", fg=self.palette.success_fg)
        self.refresh_table()

    def _export_file(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Translations",
            defaultextension=".csv",
            filetypes=[("CSV file", "*.csv"), ("JSON file", "*.json")],
        )
        if not path:
            return
        count = self.db.export_file(Path(path), only_translated=False)
        messagebox.showinfo("Export Complete", f"Exported {count:,} entries to:\n{path}", parent=self)

    def _import_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Import Translations (CSV or JSON)",
            filetypes=[("Translation files", "*.csv *.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            res = self.db.import_translations_file(Path(path), approve=False)
            self.refresh_table()
            messagebox.showinfo(
                "Import Complete",
                f"Updated: {res['updated']:,}\nFailed validation: {res['failed_validation']:,}\nSkipped: {res['skipped']:,}",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Import Failed", str(exc), parent=self)
