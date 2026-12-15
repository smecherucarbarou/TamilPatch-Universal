"""Private loopback llama.cpp server engine with automatic CUDA -> CPU fallback."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Iterator
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from tamilpatch.core.portability import win_path
from tamilpatch.translation.models import (
    LLAMA_CPP_RELEASE,
    MODELS,
    digest_file,
    model_ready,
    model_weights_path,
)


class TranslationCancelled(Exception):
    """Raised when the user cancels an active translation job."""


class LlamaCppEngine:
    """Manages an authenticated local-only llama-server.exe process."""

    def __init__(
        self,
        root: Path | str,
        model_id: str,
        *,
        device: str = "auto",
        note: Callable[[str], None] = print,
        cancel: threading.Event | None = None,
    ) -> None:
        self.root = Path(root)
        self.model = model_id
        self.requested = device
        self.device = device
        self.note = note
        self.cancel = cancel
        self.opener = build_opener(ProxyHandler({}))
        self.key = secrets.token_hex(24)
        self.proc: subprocess.Popen[bytes] | None = None
        self.url = ""

    def call(self, endpoint: str, data: dict[str, Any] | None = None, timeout: float = 2.0) -> Any:
        req = Request(
            self.url + endpoint,
            None if data is None else json.dumps(data).encode("utf-8"),
            {"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        with self.opener.open(req, timeout=timeout) as response:
            return json.load(response)

    def _start(self, device: str, model_path: Path, log_stream: Any) -> None:
        exe = (self.root / LLAMA_CPP_RELEASE / device / "llama-server.exe").resolve()
        if not win_path(exe).is_file():
            raise RuntimeError(
                f"{device.upper()} llama.cpp runtime is missing. Download the model and runtime first."
            )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = dict(os.environ, LLAMA_API_KEY=self.key)
        command = [
            str(exe),
            "-m",
            str(model_path.resolve()),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "-c",
            "4096",
            "-np",
            "1",
            "-ngl",
            "99" if device == "cuda" else "0",
            "--jinja",
            "--reasoning",
            "off",
            "--no-webui",
            "--offline",
        ]
        self.proc = subprocess.Popen(
            command,
            cwd=str(exe.parent),
            stdout=log_stream,
            stderr=log_stream,
            env=env,
            creationflags=flags,
        )
        deadline = time.monotonic() + 120.0
        while self.proc.poll() is None and time.monotonic() < deadline:
            if self.cancel and self.cancel.is_set():
                raise TranslationCancelled()
            try:
                self.call("/v1/models", timeout=1.5)
                self.call("/health", timeout=1.5)
                return
            except (URLError, TimeoutError, OSError):
                time.sleep(0.25)
        raise RuntimeError(f"{device.upper()} engine startup failed. See {log_stream.name}.")

    @contextmanager
    def open(self) -> Iterator["LlamaCppEngine"]:
        spec = MODELS[self.model]
        weights = model_weights_path(self.root, self.model)
        if not model_ready(self.root, self.model) or digest_file(weights) != spec.sha256:
            raise ValueError(
                f"Model '{spec.display_name}' is missing or incomplete. Download it with consent first."
            )
        devices = ("cuda", "cpu") if self.requested == "auto" else (self.requested,)
        with tempfile.TemporaryDirectory(dir=win_path(self.root), prefix="session-") as session:
            try:
                for dev in devices:
                    try:
                        with (Path(session) / f"{dev}.log").open("wb") as log:
                            self._start(dev, weights, log)
                    except (OSError, RuntimeError) as exc:
                        self.close()
                        saved_log = self.root / f"last-{dev}-startup.log"
                        logfile = Path(session) / f"{dev}.log"
                        if logfile.exists():
                            shutil.copyfile(logfile, win_path(saved_log))
                        if dev == devices[-1]:
                            raise RuntimeError(f"{exc} Startup log: {saved_log}") from exc
                        self.note(f"CUDA unavailable; falling back to CPU. Log: {saved_log}")
                    else:
                        self.device = dev
                        self.note(f"{self.model} ready on {dev.upper()}")
                        break
                yield self
            finally:
                self.close()

    def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def generate(self, system: str, items: list[dict[str, Any]], max_tokens: int) -> list[str]:
        keys = [str(i) for i in range(len(items))]
        schema = {
            "type": "object",
            "properties": {k: {"type": "string"} for k in keys},
            "required": keys,
            "additionalProperties": False,
        }
        payload = json.dumps(dict(zip(keys, items)), ensure_ascii=False)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": payload},
        ]
        if self.model in ("agaram-2.5b", "tamil-lm-2b"):
            messages = [{"role": "user", "content": f"{system}\n\nTranslate this batch:\n{payload}"}]
        data = {
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "translations", "strict": True, "schema": schema},
            },
            "chat_template_kwargs": {"enable_thinking": False},
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        result = self.call("/v1/chat/completions", data, timeout=180.0)
        rows = json.loads(result["choices"][0]["message"]["content"])
        if set(rows) != set(keys) or any(not isinstance(v, str) for v in rows.values()):
            raise ValueError("Unexpected translation batch shape from model.")
        return [rows[k] for k in keys]
