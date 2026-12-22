"""Pinned offline LLM model catalog, hardware detection, and consent-gated downloads."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from tamilpatch.core.portability import available_disk_bytes, safe_mkdir, win_path


@dataclass(frozen=True)
class LLMModelSpec:
    id: str
    display_name: str
    repo: str
    revision: str
    filename: str
    size_bytes: int
    sha256: str
    license_name: str
    recommended: bool = False
    notes: str = ""

    @property
    def download_url(self) -> str:
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{self.filename}?download=true"

    @property
    def size_gb(self) -> float:
        return self.size_bytes / (1024**3)


@dataclass(frozen=True)
class HardwareInfo:
    cuda_available: bool
    gpu_name: str
    vram_mb: int
    recommended_device: str  # "cuda" | "cpu"


@dataclass(frozen=True)
class ModelStatus:
    model: LLMModelSpec
    weights_present: bool
    weights_size_ok: bool
    cpu_runtime_ready: bool
    cuda_runtime_ready: bool
    available_disk_bytes: int

    @property
    def ready_for_cpu(self) -> bool:
        return self.weights_present and self.weights_size_ok and self.cpu_runtime_ready

    @property
    def ready_for_cuda(self) -> bool:
        return self.weights_present and self.weights_size_ok and self.cuda_runtime_ready


DEFAULT_MODEL = "gemma-4-e4b"
GUI_MODELS = ("gemma-4-e4b", "qwen3.5-9b", "qwen3.5-4b", "qwen3-4b", "agaram-2.5b")

MODELS: dict[str, LLMModelSpec] = {
    "gemma-4-e4b": LLMModelSpec(
        id="gemma-4-e4b",
        display_name="Gemma 4 E4B (Recommended)",
        repo="unsloth/gemma-4-E4B-it-GGUF",
        revision="bfc15c382204943c3a8fff0c750b94ae2364d7a3",
        filename="gemma-4-E4B-it-Q4_K_M.gguf",
        size_bytes=4977171584,
        sha256="85a896a047553e842f25297ee5b031d64ff30147d9c4af17b1e4b394cd1fab87",
        license_name="Apache-2.0",
        recommended=True,
        notes="Best balance of natural Tanglish quality and speed on 8 GB+ GPUs or modern CPUs.",
    ),
    "qwen3.5-9b": LLMModelSpec(
        id="qwen3.5-9b",
        display_name="Qwen 3.5 9B",
        repo="unsloth/Qwen3.5-9B-GGUF",
        revision="3885219b6810b007914f3a7950a8d1b469d598a5",
        filename="Qwen3.5-9B-Q4_K_M.gguf",
        size_bytes=5680522464,
        sha256="03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8",
        license_name="Apache-2.0",
        notes="Larger model for high-VRAM NVIDIA GPUs.",
    ),
    "qwen3.5-4b": LLMModelSpec(
        id="qwen3.5-4b",
        display_name="Qwen 3.5 4B",
        repo="Timegravity/tamil-lm-2b-gguf",
        revision="020c329e7f30d84519018172e9613b3b6af8611f",
        filename="qwen3.5/Qwen3.5-4B-Q4_K_M.gguf",
        size_bytes=2783446368,
        sha256="8bbdd097564b2ee9fed1d6a03dfca371dfddda108f00780bc7ae4477f29cab48",
        license_name="Apache-2.0",
        notes="Lighter 4B option for 4-6 GB GPUs or faster CPU runs.",
    ),
    "qwen3-4b": LLMModelSpec(
        id="qwen3-4b",
        display_name="Qwen 3 4B Instruct",
        repo="unsloth/Qwen3-4B-Instruct-2507-GGUF",
        revision="a06e946bb6b655725eafa393f4a9745d460374c9",
        filename="Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        size_bytes=2497281120,
        sha256="3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597",
        license_name="Apache-2.0",
    ),
    "agaram-2.5b": LLMModelSpec(
        id="agaram-2.5b",
        display_name="Agaram 2.5B (Tamil-focused, Lightweight)",
        repo="murai-labs/agaram-2.5b-gguf",
        revision="d8df447b1c6aa958a320761325a04bf14b42a921",
        filename="agaram-2.5b-instruct-Q4_K_M.gguf",
        size_bytes=1559725888,
        sha256="7219b4abcee82e1e9cc30b2c5c1ce91c326c353c0905a3b0ce0d9053793caef2",
        license_name="Apache-2.0",
    ),
    "tamil-lm-2b": LLMModelSpec(
        id="tamil-lm-2b",
        display_name="Tamil-LM 2B",
        repo="Timegravity/tamil-lm-2b-gguf",
        revision="020c329e7f30d84519018172e9613b3b6af8611f",
        filename="tamil-lm-2b-instruct-Q4_K_M.gguf",
        size_bytes=1349849824,
        sha256="a1da77f7a43f0a58ce5ed6733ab1f8b47152b03d4e7f93951a2cc591a283d89d",
        license_name="Apache-2.0",
    ),
    "qwen3-1.7b": LLMModelSpec(
        id="qwen3-1.7b",
        display_name="Qwen 3 1.7B",
        repo="Qwen/Qwen3-1.7B-GGUF",
        revision="90862c4b9d2787eaed51d12237eafdfe7c5f6077",
        filename="Qwen3-1.7B-Q8_0.gguf",
        size_bytes=1834426016,
        sha256="061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a",
        license_name="Apache-2.0",
    ),
}

LLAMA_CPP_RELEASE = "b13304"
LLAMA_CPP_ARCHIVES: dict[str, dict[str, str]] = {
    "cpu": {
        "llama-b13304-bin-win-cpu-x64.zip": "8faafd3b3c02daf102bfcfba21714a6299b1d71511fea34f28cf6c262e90dead",
    },
    "cuda": {
        "llama-b13304-bin-win-cuda-13.5-x64.zip": "c72eb7c5382333c29e8f8be118d7ccc849f989f53ef85a3ec32a0a2633a4f1dc",
        "cudart-llama-bin-win-cuda-13.5-x64.zip": "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
    },
}


def detect_hardware() -> HardwareInfo:
    """Detect NVIDIA CUDA GPU via nvidia-smi without failing on CPU-only machines."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first_line = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            gpu_name = parts[0] if parts else "NVIDIA GPU"
            vram = int(float(parts[1])) if len(parts) > 1 and parts[1].replace(".", "", 1).isdigit() else 0
            return HardwareInfo(
                cuda_available=True,
                gpu_name=gpu_name,
                vram_mb=vram,
                recommended_device="cuda" if vram >= 4000 or vram == 0 else "cpu",
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return HardwareInfo(
        cuda_available=False,
        gpu_name="CPU only (no NVIDIA CUDA GPU detected)",
        vram_mb=0,
        recommended_device="cpu",
    )


class DownloadCancelled(Exception):
    """Raised when the user cancels a model download."""


def digest_file(path: Path, cancel: threading.Event | None = None) -> str:
    digest = hashlib.sha256()
    with win_path(path).open("rb") as stream:
        while chunk := stream.read(1 << 22):
            if cancel and cancel.is_set():
                raise DownloadCancelled()
            digest.update(chunk)
    return digest.hexdigest()


def model_weights_path(root: Path, model_id: str) -> Path:
    spec = MODELS[model_id]
    return Path(root) / "models" / spec.filename


def model_ready(root: Path, model_id: str) -> bool:
    spec = MODELS[model_id]
    weights = model_weights_path(root, model_id)
    w = win_path(weights)
    return w.is_file() and w.stat().st_size == spec.size_bytes


def model_status(root: Path, model_id: str) -> ModelStatus:
    spec = MODELS[model_id]
    weights = model_weights_path(root, model_id)
    w = win_path(weights)
    present = w.is_file()
    size_ok = present and w.stat().st_size == spec.size_bytes
    cpu_ok = win_path(Path(root) / LLAMA_CPP_RELEASE / "cpu" / "llama-server.exe").is_file()
    cuda_ok = win_path(Path(root) / LLAMA_CPP_RELEASE / "cuda" / "llama-server.exe").is_file()
    return ModelStatus(
        model=spec,
        weights_present=present,
        weights_size_ok=size_ok,
        cpu_runtime_ready=cpu_ok,
        cuda_runtime_ready=cuda_ok,
        available_disk_bytes=available_disk_bytes(root),
    )


def _download_verified(
    url: str,
    dest: Path,
    required_sha256: str,
    progress_cb: Callable[[str, int, int], None] | None = None,
    label: str = "",
    cancel: threading.Event | None = None,
) -> None:
    """Download into dest.part (resumed when possible), verify it, then move it into place."""
    label = label or dest.name

    def notify(msg: str, done: int = 0, total: int = 0) -> None:
        if progress_cb:
            progress_cb(msg, done, total)

    safe_mkdir(dest.parent)
    wdest = win_path(dest)
    if wdest.is_file():
        notify(f"Checking {label}...")
        if digest_file(dest, cancel) == required_sha256:
            size = wdest.stat().st_size
            notify(f"{label} already verified.", size, size)
            return

    part = win_path(dest.with_name(dest.name + ".part"))
    notify(f"Connecting to download {label}...")
    done = part.stat().st_size if part.is_file() else 0
    headers = {"User-Agent": "TamilPatchUniversal/1.0"}
    try:
        src = urlopen(Request(url, headers={**headers, **({"Range": f"bytes={done}-"} if done else {})}), timeout=60)
    except HTTPError as exc:
        if exc.code != 416:
            raise
        part.unlink()  # The leftover is not a prefix of this file.
        src = urlopen(Request(url, headers=headers), timeout=60)
    with src:
        if src.status != 206:
            done = 0
        total = done + int(src.headers.get("Content-Length") or 0)
        with part.open("ab" if done else "wb") as out:
            while chunk := src.read(1 << 20):
                if cancel and cancel.is_set():
                    raise DownloadCancelled()
                out.write(chunk)
                done += len(chunk)
                notify(f"Downloading {label}", done, total)
    if done < total:
        raise OSError(f"The connection closed before {label} finished. Try again to continue where it stopped.")

    notify(f"Verifying {label}...")
    if digest_file(part, cancel) != required_sha256:
        part.unlink()
        raise ValueError(f"Download checksum mismatch for {dest.name}. Please retry.")
    shutil.move(str(part), str(wdest))


def download_model_and_runtime(
    root: Path,
    model_id: str,
    *,
    consent_granted: bool,
    cuda: bool = True,
    progress_cb: Callable[[str, int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> ModelStatus:
    """Download a pinned GGUF model and llama.cpp runtime ONLY after explicit user consent."""
    if not consent_granted:
        raise PermissionError(
            "Explicit user consent is required before downloading AI models or inference runtimes."
        )
    spec = MODELS[model_id]
    root = Path(root)
    safe_mkdir(root)

    # Check available disk space before starting a multi-GB download
    free_bytes = available_disk_bytes(root)
    needed_bytes = spec.size_bytes + (2 * 1024**3)  # weights + runtime archives and their contents
    if not model_ready(root, model_id) and free_bytes < needed_bytes:
        raise OSError(
            f"Not enough free disk space for {spec.display_name}. "
            f"Need ~{needed_bytes / (1024**3):.2f} GB, only {free_bytes / (1024**3):.2f} GB available."
        )

    weights = model_weights_path(root, model_id)
    _download_verified(
        spec.download_url,
        weights,
        spec.sha256,
        progress_cb=progress_cb,
        label=spec.filename,
        cancel=cancel,
    )

    devices = ("cpu", "cuda") if cuda else ("cpu",)
    for device in devices:
        target = root / LLAMA_CPP_RELEASE / device
        if win_path(target / "llama-server.exe").is_file():
            continue
        safe_mkdir(target.parent)
        with tempfile.TemporaryDirectory(dir=win_path(target.parent)) as temp:
            stage = Path(temp) / "runtime"
            stage.mkdir()
            for archive_name, sha in LLAMA_CPP_ARCHIVES[device].items():
                archive = root / "downloads" / archive_name
                url = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_CPP_RELEASE}/{archive_name}"
                _download_verified(url, archive, sha, progress_cb=progress_cb, label=archive_name, cancel=cancel)
                with zipfile.ZipFile(win_path(archive)) as zf:
                    for entry in zf.infolist():
                        fname = Path(entry.filename).name
                        if not entry.is_dir() and (
                            fname == "llama-server.exe" or fname.lower().endswith(".dll")
                        ):
                            with zf.open(entry) as src, win_path(stage / fname).open("wb") as out:
                                shutil.copyfileobj(src, out)
            if not win_path(stage / "llama-server.exe").is_file():
                raise ValueError(f"llama.cpp {device} archive did not contain llama-server.exe")
            shutil.move(str(win_path(stage)), str(win_path(target)))

    return model_status(root, model_id)
