"""GUI regression tests: errors are shown, navigation is safe during jobs, and dialogs keep their buttons."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
import time
import tkinter as tk
from types import SimpleNamespace
from typing import Any, Callable, Iterator

import pytest

import tamilpatch.translation.llm_engine as llm
import tamilpatch.ui.app as app_module
import tamilpatch.ui.model_consent_dialog as consent
from tamilpatch.translation.jobs import TranslationProgress
from tamilpatch.translation.models import HardwareInfo
from tamilpatch.ui.preflight_dialog import PreflightDialog

HW = HardwareInfo(False, "Test GPU with a rather long product name", 0, "cpu")


class Gui:
    def __init__(self, root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.popups: list[tuple[str, str]] = []
        for name in ("showerror", "showinfo"):
            monkeypatch.setattr(app_module.messagebox, name, lambda title, msg="", **_k: self.popups.append((title, msg)))
        monkeypatch.setattr(app_module.messagebox, "askyesno", lambda *_a, **_k: True)
        monkeypatch.setattr(app_module, "detect_hardware", lambda: HW)
        self.root = root
        self.root.withdraw()
        self.app = app_module.TamilPatchUniversalApp(self.root, app_dir=tmp_path / "app", config_dir=tmp_path / "cfg")
        self.app._select_profile(next(p for p in self.app.profiles if p.game_id == "re3_remake"))

    def wait(self, condition: Callable[[], bool], timeout: float = 8.0) -> None:
        def poll() -> None:
            if condition() or time.monotonic() > deadline:
                self.root.quit()
            else:
                self.root.after(10, poll)

        deadline = time.monotonic() + timeout
        self.root.after(0, poll)
        self.root.mainloop()
        assert condition(), "timed out"

    def idle(self) -> None:
        self.wait(lambda: self.app.job is None)

    def text(self, kind: str) -> str:
        return self.app._status_widgets[kind][0].cget("text")


def _open_tk() -> tk.Tk:
    for attempt in range(5):
        try:
            return tk.Tk()
        except tk.TclError as exc:
            # Windows sometimes fails to read Tk's own scripts when many windows open in a row.
            if "usable" not in str(exc) or attempt == 4:
                pytest.skip(f"Tk display unavailable in this environment: {exc}")
            time.sleep(0.2)
    raise AssertionError("unreachable")


@pytest.fixture
def gui(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Gui]:
    root = _open_tk()
    yield Gui(root, tmp_path, monkeypatch)
    try:
        root.destroy()
    except tk.TclError:
        pass  # the test closed it


def _fake_pipeline(monkeypatch: pytest.MonkeyPatch, build: Callable[..., Any]) -> None:
    monkeypatch.setattr(app_module, "UniversalPipeline", lambda *_a: SimpleNamespace(build_patch=build, prepare_catalog=build))


def _result(applied: int = 5) -> SimpleNamespace:
    return SimpleNamespace(
        artifact=SimpleNamespace(output_dir=Path("OUT"), applied_rows=applied, overflow_rows=0, rejected_rows=0, output_files={}),
        verification=SimpleNamespace(ok=True, verified_files=1),
    )


def test_build_error_is_shown_and_button_recovers(gui: Gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(**_k: Any) -> None:
        raise RuntimeError("tool exploded")

    _fake_pipeline(monkeypatch, fail)
    gui.app.resources = object()  # type: ignore[assignment]
    gui.app.output_dir_var.set(str(tmp_path / "new"))
    gui.app.go_to_step(4)
    gui.app._run_build()
    assert gui.app.build_btn.instate(["disabled"])
    gui.idle()
    assert ("Build Failed", "tool exploded") in gui.popups
    assert gui.app.build_btn.instate(["!disabled"])
    assert "tool exploded" in gui.text("build")


def test_existing_output_folder_becomes_a_fresh_subfolder(gui: Gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    picked = tmp_path / "picked"
    picked.mkdir()
    monkeypatch.setattr(app_module.filedialog, "askdirectory", lambda **_k: str(picked))
    gui.app._browse_output()
    first = Path(gui.app.output_dir_var.get())
    assert first == picked / "TamilPatch-re3_remake"
    first.mkdir()
    (first / "coverage.json").write_text("{}")
    assert app_module.fresh_output_dir(first, "re3_remake") == picked / "TamilPatch-re3_remake-2"
    assert app_module.fresh_output_dir(picked, "re3_remake") == picked / "TamilPatch-re3_remake-2"


def test_navigation_and_theme_change_during_build(gui: Gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = threading.Event()
    calls: list[int] = []

    def build(**kwargs: Any) -> SimpleNamespace:
        calls.append(1)
        kwargs["progress_cb"]("x", "Halfway there", 50.0)
        gate.wait(8)
        return _result()

    _fake_pipeline(monkeypatch, build)
    gui.app.resources = object()  # type: ignore[assignment]
    gui.app.output_dir_var.set(str(tmp_path / "new"))
    gui.app.go_to_step(4)
    gui.app._run_build()
    gui.wait(lambda: gui.text("build") == "Halfway there")
    gui.app.go_to_step(0)
    gui.app._select_profile(gui.app.profiles[0])
    assert gui.app.selected_profile.game_id == "re3_remake", "game must not change under a running build"
    gui.app.toggle_theme()
    gui.app.go_to_step(4)
    assert gui.app.build_btn.instate(["disabled"])
    assert gui.text("build") == "Halfway there"
    gui.app._run_build()
    gui.app.go_to_step(2)
    gate.set()
    gui.idle()
    assert calls == [1]
    assert gui.app.step_index == 5


def test_translation_state_survives_navigation_pause_and_error(gui: Gui, monkeypatch: pytest.MonkeyPatch) -> None:
    gate = threading.Event()

    def translate(_db: Any, _engine: Any, **kwargs: Any) -> None:
        kwargs["progress_cb"](TranslationProgress(1, 4, 0, 1, 0, 1.0, 1.0, 3.0))
        gate.wait(8)
        raise RuntimeError("engine startup failed")

    monkeypatch.setattr(app_module, "translate_database", translate)
    monkeypatch.setattr(app_module, "model_status", lambda _r, m: SimpleNamespace(ready_for_cpu=True, model=app_module.MODELS[m]))
    gui.app.go_to_step(3)
    gui.app._start_translation()
    assert gui.popups.pop()[0] == "Prepare Catalog First"
    with gui.app._open_db() as db:
        db.import_catalog_records([{"id": "1", "source": "Hello there", "resource": "r"}])
    gui.app._start_translation()
    gui.wait(lambda: "1/4" in gui.text("translate"))
    gui.app._toggle_pause()
    gui.app.go_to_step(0)
    gui.app.go_to_step(3)
    assert gui.app.start_tr_btn.instate(["disabled"])
    assert gui.app.pause_tr_btn.cget("text") == "Resume"
    assert gui.text("translate").startswith("PAUSED") and "1/4" in gui.text("translate")
    gate.set()
    gui.idle()
    assert ("Translation Error", "engine startup failed") in gui.popups
    assert gui.app.start_tr_btn.instate(["!disabled"])
    assert gui.app.pause_tr_btn.cget("text") == "Pause"


def test_prepare_runs_in_background_and_rejects_empty_folder(gui: Gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[str] = []

    def prepare(*_a: Any, **_k: Any) -> tuple[Any, dict[str, int]]:
        threads.append(threading.current_thread().name)
        return SimpleNamespace(metadata={"ignored_patches": ["p12.pak"]}), {"total": 7, "inserted": 7}

    _fake_pipeline(monkeypatch, prepare)
    gui.app.go_to_step(2)
    gui.app._prepare_catalog()
    assert gui.popups.pop()[0] == "Missing Folder" and gui.app.job is None
    gui.app.resources_dir_var.set(str(tmp_path))
    gui.app._prepare_catalog()
    gui.idle()
    assert threads and threads != [threading.main_thread().name]
    assert "7 entries" in gui.text("prepare") and "p12.pak" in gui.text("prepare")


def test_report_is_honest_and_reset_for_another_game(gui: Gui) -> None:
    def labels() -> str:
        return " ".join(w.cget("text") for card in gui.app.content.winfo_children() for w in card.winfo_children() if isinstance(w, tk.Label))

    gui.app.last_build = _result(applied=0)  # type: ignore[assignment]
    gui.app.go_to_step(5)
    assert "VERIFIED" not in labels()
    gui.app._select_profile(gui.app.profiles[0])
    gui.app.go_to_step(5)
    assert "No build has been run" in labels()


def test_loading_a_database_backs_up_and_rejects_strangers(gui: Gui, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with gui.app._open_db() as db:
        db.import_catalog_records([{"id": "mine", "source": "Hello there", "translation": "Vanakkam"}])
    stranger, other = tmp_path / "stranger.db", tmp_path / "other.sqlite"
    stranger.write_text("nope" * 200)
    with app_module.TranslationDB(other, game_id="re3_remake") as db:
        db.import_catalog_records([{"id": "theirs", "source": "Hello there", "translation": "Vanakkam da"}])
    gui.app.go_to_step(3)
    gui.app.open_advanced_editor()
    editor = gui.app._editor

    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_k: str(stranger))
    gui.app._import_sqlite()
    assert gui.popups.pop()[0] == "Import Failed"
    monkeypatch.setattr(app_module.filedialog, "askopenfilename", lambda **_k: str(other))
    gui.app._import_sqlite()
    assert gui.popups.pop()[0] == "Database Imported"
    assert editor is not None and not editor.winfo_exists()
    with gui.app._open_db() as db:
        assert [r["id"] for r in db.query_entries()] == ["theirs"]
    (backup,) = (gui.app.workspace_db_dir / "backups").glob("*.sqlite")
    with app_module.TranslationDB(backup) as db:
        assert [r["id"] for r in db.query_entries()] == ["mine"]


def test_editor_pages_single_window_and_selection(gui: Gui) -> None:
    with gui.app._open_db() as db:
        db.import_catalog_records([{"id": f"{i:04d}", "source": f"Line number {i}", "resource": "r"} for i in range(450)])
    gui.app.open_advanced_editor()
    editor = gui.app._editor
    assert editor is not None
    gui.app.open_advanced_editor()
    gui.app.toggle_theme()
    assert gui.app._editor is editor and editor.winfo_exists()
    editor._turn_page(1)
    editor._turn_page(1)
    assert "401-450 of 450" in editor.page_lbl.cget("text")
    assert editor.next_page_btn.instate(["disabled"])
    editor.tree.selection_set("0420")
    gui.wait(lambda: editor.selected_id == "0420")
    editor.tgt_text.insert("1.0", "Vari ezhudhu")
    editor._save_edit(True)
    gui.wait(lambda: editor.val_lbl.cget("text") == "Saved successfully!")
    assert editor.tree.selection() == ("0420",)
    editor.close()


def test_callback_errors_are_reported_not_swallowed(gui: Gui) -> None:
    gui.root.after(0, lambda: 1 / 0)
    gui.wait(lambda: any(t == "Unexpected Error" for t, _ in gui.popups))
    assert "division by zero" in gui.app.logger.last_error


@pytest.mark.parametrize("percent", [100, 150, 200])
def test_main_window_opens_fully_on_screen(gui: Gui, percent: int) -> None:
    gui.root.tk.call("tk", "scaling", percent / 100 * 96 / 72)
    app_module.size_window(gui.root, 1180, 820, min_size=(820, 520))
    gui.root.attributes("-alpha", 0.0)
    gui.root.deiconify()  # a hidden window still reports its old size
    gui.root.update()
    x, y = gui.root.winfo_rootx(), gui.root.winfo_rooty()
    assert x >= 0 and x + gui.root.winfo_width() <= gui.root.winfo_screenwidth()
    assert y >= 0 and y + gui.root.winfo_height() <= gui.root.winfo_screenheight()
    btn = gui.app.next_btn
    assert btn.winfo_rooty() + btn.winfo_height() <= y + gui.root.winfo_height()


@pytest.mark.parametrize("percent", [100, 150, 200])
def test_dialog_buttons_stay_visible_at_every_scaling(gui: Gui, percent: int) -> None:
    gui.root.tk.call("tk", "scaling", percent / 100 * 96 / 72)
    rdr = app_module.create_adapter(gui.app.profiles[0], preflight=gui.app.preflight)
    dialogs = [
        consent.ModelConsentDialog(gui.root, gui.app.models_root, "gemma-4-e4b", hardware=HW),
        PreflightDialog(gui.root, gui.app.preflight, rdr.required_dependencies("build_existing")),
    ]
    for dlg in dialogs:
        dlg.attributes("-alpha", 0.0)
        dlg.minsize(1, 1)
        dlg.geometry(f"{dlg.winfo_width()}x260")  # far too small for the content
        dlg.update()
        buttons = [dlg.dl_btn, dlg.cancel_btn] if isinstance(dlg, consent.ModelConsentDialog) else [dlg.continue_btn]
        for btn in buttons:
            assert btn.winfo_height() >= btn.winfo_reqheight()
            assert btn.winfo_rooty() + btn.winfo_height() <= dlg.winfo_rooty() + dlg.winfo_height()
        dlg.destroy()


def test_download_dialog_moves_reports_errors_and_cancels(gui: Gui, monkeypatch: pytest.MonkeyPatch) -> None:
    step, seen = threading.Event(), {}

    def download(*_a: Any, progress_cb: Any, cancel: threading.Event, **_k: Any) -> None:
        progress_cb("Connecting...", 0, 0)
        step.wait(8)
        step.clear()
        progress_cb("Downloading", 1 << 30, 4 << 30)
        step.wait(8)
        step.clear()
        if not seen:
            seen["failed"] = True
            raise OSError("no internet")
        seen["cancelled"] = cancel.wait(8)

    monkeypatch.setattr(consent, "download_model_and_runtime", download)
    dlg = consent.ModelConsentDialog(gui.root, gui.app.models_root, "gemma-4-e4b", hardware=HW)
    dlg._start_download()
    gui.wait(lambda: "Connecting" in dlg.msg_lbl.cget("text"))
    assert str(dlg.progress_bar.cget("mode")) == "indeterminate"
    step.set()
    gui.wait(lambda: "25.0%" in dlg.msg_lbl.cget("text"))
    step.set()
    gui.wait(lambda: not dlg.downloading)
    assert ("Download Failed", "no internet") in gui.popups
    assert dlg.dl_btn.instate(["!disabled"])

    step.set()  # the next stage follows at once and must not be dropped
    dlg._start_download()
    gui.wait(lambda: "25.0%" in dlg.msg_lbl.cget("text"))
    step.set()
    dlg._close()
    gui.wait(lambda: "cancelled" in seen)
    assert seen["cancelled"] and not dlg.completed


def test_cancel_and_close_stop_the_model_server(gui: Gui, monkeypatch: pytest.MonkeyPatch) -> None:
    servers: list[subprocess.Popen[bytes]] = []

    def start(self: llm.LlamaCppEngine, *_a: Any) -> None:
        self.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        servers.append(self.proc)

    def generate(self: llm.LlamaCppEngine, *_a: Any) -> list[str]:
        assert self.proc is not None
        self.proc.wait()
        self._raise_if_cancelled()
        raise OSError("server died")

    monkeypatch.setattr(llm.LlamaCppEngine, "_start", start)
    monkeypatch.setattr(llm.LlamaCppEngine, "generate", generate)
    monkeypatch.setattr(llm, "model_ready", lambda *_a: True)
    monkeypatch.setattr(llm, "digest_file", lambda *_a: app_module.MODELS["gemma-4-e4b"].sha256)
    monkeypatch.setattr(app_module, "model_status", lambda _r, m: SimpleNamespace(ready_for_cpu=True, model=app_module.MODELS[m]))
    gui.app.models_root.mkdir()
    with gui.app._open_db() as db:
        db.import_catalog_records([{"id": "1", "source": "Hello there", "resource": "r"}])
    gui.app.go_to_step(3)
    gui.app._start_translation()
    gui.wait(lambda: len(servers) == 1)
    gui.app._cancel_translation()
    gui.idle()
    assert servers[0].poll() is not None
    assert gui.text("translate").startswith("Stopped") and not gui.popups

    gui.app._start_translation()
    gui.wait(lambda: len(servers) == 2)
    gui.app._on_close()
    assert servers[1].wait(5) is not None
