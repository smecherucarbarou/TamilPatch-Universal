"""Configurable target language and translation style presets."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TranslationStyle:
    id: str
    display_name: str
    target_language: str
    script_mode: str  # "tanglish" | "native_tamil" | "custom"
    system_prompt: str
    style_instruction: str


DEFAULT_STYLE_ID = "tanglish_casual"

STYLE_PRESETS: dict[str, TranslationStyle] = {
    "tanglish_casual": TranslationStyle(
        id="tanglish_casual",
        display_name="Tanglish — Casual Spoken Tamil (Recommended)",
        target_language="Tanglish (Tamil in Latin script)",
        script_mode="tanglish",
        system_prompt=(
            "You translate video game text from English to spoken Tamil written in English letters.\n"
            "Use casual Tamil Nadu speech (e.g. sollunga, porom, varala, venum). Keep the meaning and tone.\n"
            "Keep negatives, amounts, insults and who did what. Keep menu and HUD labels short.\n"
            "Copy each [TP0], [TP1], etc. exactly in order. They stand for names, icons and formatting.\n"
            "Read the line field. Other fields are context. Return one translated string per numeric key.\n"
            'Example input: {"0":{"line":"Open the door, [TP0]."},"1":{"line":"We can\'t stay here."}}\n'
            'Example output: {"0":"Kadhava thora, [TP0].","1":"Namma inga irukka mudiyadhu."}'
        ),
        style_instruction=(
            "Casual Tamil as spoken in Tamil Nadu. Use familiar English words where people naturally mix them in."
        ),
    ),
    "tanglish_formal": TranslationStyle(
        id="tanglish_formal",
        display_name="Tanglish — Clean / Polite Tamil",
        target_language="Tanglish (Tamil in Latin script)",
        script_mode="tanglish",
        system_prompt=(
            "You translate video game text from English to clear, polite Tamil written in English letters.\n"
            "Keep meaning, tone, and brevity for menus/HUD.\n"
            "Copy each [TP0], [TP1], etc. exactly in order. Return one translated string per numeric key."
        ),
        style_instruction="Clear, polite Tamil written in Latin letters with minimal slang.",
    ),
    "native_tamil": TranslationStyle(
        id="native_tamil",
        display_name="Native Tamil (தமிழ் Script)",
        target_language="Tamil (தமிழ்)",
        script_mode="native_tamil",
        system_prompt=(
            "You translate video game text from English to natural, readable Tamil script (தமிழ்).\n"
            "Keep meaning, tone, and brevity for menus/HUD.\n"
            "Copy each [TP0], [TP1], etc. exactly in order. Return one translated string per numeric key."
        ),
        style_instruction="Natural spoken-friendly Tamil written in Unicode Tamil script.",
    ),
}
