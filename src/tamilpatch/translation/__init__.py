"""Offline AI translation subsystem (Gemma 4 E4B, llama.cpp CUDA/CPU, resumable jobs)."""
from __future__ import annotations

from tamilpatch.translation.jobs import TranslationProgress, translate_database
from tamilpatch.translation.models import (
    DEFAULT_MODEL,
    HardwareInfo,
    LLMModelSpec,
    LLAMA_CPP_RELEASE,
    MODELS,
    detect_hardware,
    download_model_and_runtime,
    model_status,
)
from tamilpatch.translation.styles import DEFAULT_STYLE_ID, STYLE_PRESETS, TranslationStyle

__all__ = [
    "DEFAULT_MODEL",
    "DEFAULT_STYLE_ID",
    "HardwareInfo",
    "LLAMA_CPP_RELEASE",
    "LLMModelSpec",
    "MODELS",
    "STYLE_PRESETS",
    "TranslationProgress",
    "TranslationStyle",
    "detect_hardware",
    "download_model_and_runtime",
    "model_status",
    "translate_database",
]
