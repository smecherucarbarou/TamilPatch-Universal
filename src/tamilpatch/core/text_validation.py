"""Universal translation validation: token preservation, charset, capacity, and subtitle readability."""
from __future__ import annotations

import re
import string

from tamilpatch.core.adapter_api import ScriptMode, ValidationProfile
from tamilpatch.core.glossary import (
    DEFAULT_TOKEN_RE,
    HAS_ALPHA_RE,
    MARKER_RE,
    TAMIL_CHAR_RE,
    compile_token_regex,
)

ASCII_VISIBLE = set(string.printable[:-5])
LATIN1_EXTENDED = set(
    "¡¢£¤¥¦§¨©ª«¬®¯°²³´µ¶·¸¹º»¼½¾¿"
    "ÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖ×ØÙÚÛÜÝÞß"
    "àáâãäåæçèéêëìíîïðñòóôõö÷øùúûüýþÿ"
    "–—‘’‚“”„…™€"
)
ALLOWED_LATIN1_EXTENDED = ASCII_VISIBLE | LATIN1_EXTENDED


def validate_translation(
    source: str,
    translation: str,
    *,
    script_mode: ScriptMode = "tanglish",
    profile: ValidationProfile | None = None,
    token_re: re.Pattern[str] | None = None,
    max_bytes: int | None = None,
    encoding: str = "utf-8",
) -> list[str]:
    """Validate a single translated string against engine tokens, script charset, and byte limits."""
    rx = token_re or (compile_token_regex(profile.token_regex) if profile else DEFAULT_TOKEN_RE)
    errors: list[str] = []

    if "\0" in translation:
        errors.append("Contains NUL byte")
    if not translation or not translation.strip():
        errors.append("Empty translation")
        return errors

    if rx.findall(source) != rx.findall(translation) or MARKER_RE.search(translation):
        errors.append("Formatting, icon, placeholder, or line break changed")

    if script_mode == "tanglish":
        charset_name = profile.allowed_charset if profile else "latin1_extended"
        if charset_name == "ascii":
            allowed = ASCII_VISIBLE
        elif charset_name == "latin1_extended":
            allowed = ALLOWED_LATIN1_EXTENDED
        else:
            allowed = None

        if allowed is not None:
            stripped = rx.sub("", translation)
            if profile is None or not profile.preserve_newlines:
                stripped = stripped.replace("\n", "").replace("\r", "")
            # Preserve symbols that already exist verbatim in the source string (e.g. game-native α/β/γ, →/←/↑/↓, ・)
            # while still rejecting any hallucinated foreign characters not in source.
            source_native = set(rx.sub("", source))
            unsupported = sorted(set(stripped) - allowed - source_native)
            if unsupported:
                codes = ", ".join(f"U+{ord(c):04X}" for c in unsupported[:12])
                errors.append(f"Unsupported stock-font characters: {codes}")

    elif script_mode == "native_tamil":
        plain_src = rx.sub("", source).strip()
        if len(plain_src) >= 3 and HAS_ALPHA_RE.search(plain_src):
            if not TAMIL_CHAR_RE.search(translation):
                errors.append("No Tamil script characters detected")

    if max_bytes is not None:
        byte_len = len(translation.encode(encoding, errors="strict"))
        if byte_len > max_bytes:
            errors.append(f"Exceeds byte limit ({byte_len} > {max_bytes} bytes)")

    return errors


def check_subtitle_readability(
    text: str,
    *,
    max_lines: int = 2,
    max_chars_per_line: int = 48,
    token_re: re.Pattern[str] | None = None,
) -> list[str]:
    """Advisory readability check for subtitle line count and line length."""
    rx = token_re or DEFAULT_TOKEN_RE
    cleaned = rx.sub(lambda m: "\n" if m.group(0) in ("\n", "\r\n", "\\n") else "", text)
    lines = [ln.strip() for ln in cleaned.split("\n") if ln.strip()]
    warnings: list[str] = []
    if len(lines) > max_lines:
        warnings.append(f"Subtitle has {len(lines)} lines (recommended <= {max_lines})")
    widest = max((len(ln) for ln in lines), default=0)
    if widest > max_chars_per_line:
        warnings.append(f"Subtitle line is {widest} chars (recommended <= {max_chars_per_line})")
    return warnings
