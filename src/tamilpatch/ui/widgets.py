"""Shared Tk helpers: thread-safe callbacks, scrollable pages, wrapping labels, and DPI-aware windows."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

# These scroll (or react to the wheel) on their own.
_OWN_WHEEL_CLASSES = ("Treeview", "Text", "Listbox", "TCombobox")


class UiQueue:
    """Runs callbacks from worker threads on the Tk thread. Posts after the widget is gone are ignored."""

    def __init__(self, widget: tk.Misc, interval_ms: int = 40) -> None:
        self._widget = widget
        self._interval = interval_ms
        self._queue: queue.SimpleQueue[tuple[Callable[..., Any], tuple[Any, ...]]] = queue.SimpleQueue()
        self._after_id: str | None = widget.after(interval_ms, self._drain)
        widget.bind("<Destroy>", self._on_destroy, add="+")

    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        if self._after_id is not None:
            self._queue.put((fn, args))

    def _drain(self) -> None:
        # Reschedule first so a modal message box opened by a callback does not stall later updates.
        self._after_id = self._widget.after(self._interval, self._drain)
        while self._after_id is not None:
            try:
                fn, args = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                fn(*args)
            except Exception:
                self._widget._root().report_callback_exception(*sys.exc_info())

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._widget and self._after_id is not None:
            self._widget.after_cancel(self._after_id)
            self._after_id = None


class ScrollFrame(tk.Frame):
    """Frame whose .body scrolls vertically when it does not fit; the scrollbar hides when it does."""

    def __init__(self, parent: tk.Misc, bg: str, padx: int = 0, pady: int = 0) -> None:
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, borderwidth=0, width=1, height=1)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=bg, padx=padx, pady=pady)
        self._window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.winfo_toplevel().bind("<MouseWheel>", self._on_wheel)

    @property
    def overflowing(self) -> bool:
        return self.body.winfo_reqheight() > self.canvas.winfo_height() > 1

    def scroll_to_top(self) -> None:
        self.canvas.yview_moveto(0)

    def _on_body(self, _event: tk.Event) -> None:
        height = self.body.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, 1, height), height=height)
        self._toggle_bar()

    def _on_canvas(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        self._toggle_bar()

    def _toggle_bar(self) -> None:
        if self.overflowing:
            self.bar.pack(side="right", fill="y", before=self.canvas)
        else:
            self.bar.pack_forget()
            self.canvas.yview_moveto(0)

    def _on_wheel(self, event: tk.Event) -> None:
        if not self.winfo_exists() or not self.overflowing:
            return
        if isinstance(event.widget, tk.Misc) and event.widget.winfo_class() not in _OWN_WHEEL_CLASSES:
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")


def ui_scale(widget: tk.Misc) -> float:
    """1.0 at 100% Windows display scaling, 1.5 at 150%, ..."""
    return max(widget.winfo_fpixels("1i") / 96.0, 1.0)


def wrap_label(label: tk.Label, initial_width: int = 300) -> tk.Label:
    """Re-wrap a label to whatever width it is given. Pack it with fill="x"."""
    label.configure(wraplength=initial_width, justify="left", anchor="w")
    label.bind("<Configure>", lambda e: label.configure(wraplength=max(e.width - 4, 50)))
    return label


def size_window(
    win: tk.Tk | tk.Toplevel,
    width: int,
    height: int,
    *,
    min_size: tuple[int, int],
    parent: tk.Misc | None = None,
) -> None:
    """Size a window for the display scaling, grow it to fit its content, and keep it on the screen."""
    scale = ui_scale(win)
    max_w, max_h = int(win.winfo_screenwidth() * 0.96), int(win.winfo_screenheight() * 0.88)
    win.update_idletasks()
    w = min(int(width * scale), max_w)
    h = min(max(int(height * scale), win.winfo_reqheight()), max_h)
    if parent is not None and parent.winfo_viewable():
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:  # Windows' own cascading position can push a large window off the screen.
        x, y = (win.winfo_screenwidth() - w) // 2, (max_h - h) // 2
    x = max(0, min(x, win.winfo_screenwidth() - w))
    y = max(0, min(y, max_h - h))
    win.geometry(f"{w}x{h}+{x}+{y}")
    win.minsize(min(int(min_size[0] * scale), w), min(int(min_size[1] * scale), h))


def make_modal(win: tk.Toplevel, parent: tk.Misc) -> None:
    if parent.winfo_viewable():  # A dialog of a hidden window would stay hidden itself.
        win.transient(parent.winfo_toplevel())
    try:
        win.grab_set()
    except tk.TclError:
        pass  # Some window managers refuse the grab until the window is mapped.
