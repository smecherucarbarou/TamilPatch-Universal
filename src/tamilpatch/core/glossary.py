"""Game-agnostic glossary management, token protection, and non-translatable heuristics."""
from __future__ import annotations

import json
from pathlib import Path
import re

from tamilpatch.core.portability import safe_write_json, win_path

DEFAULT_TOKEN_PATTERN = (
    r"<[^<>\r\n]+>|~[A-Za-z0-9_]+~|\{[^{}\r\n]+\}|"
    r"[$€£]?%(?:\d+\$)?[-+#0 ]*\d*(?:\.\d+)?[diuoxXfFeEgGcs%]|"
    r"\\(?:[nrt\\]|x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4})|\r\n|[\x01-\x1f]"
)
DEFAULT_TOKEN_RE = re.compile(DEFAULT_TOKEN_PATTERN)
MARKER_RE = re.compile(r"\[TP(\d+)\]")
INTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9_./:-]+$")
HAS_ALPHA_RE = re.compile(r"[A-Za-z]")

PUNCTUATION_MAP = str.maketrans(
    {
        "\u2019": "'",
        "\u2018": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2026": "...",
        "\u2013": "-",
        "\u2014": "-",
        "\xa0": " ",
    }
)


def compile_token_regex(pattern: str | re.Pattern[str] | None = None) -> re.Pattern[str]:
    if pattern is None:
        return DEFAULT_TOKEN_RE
    if isinstance(pattern, re.Pattern):
        return pattern
    return re.compile(pattern)


def load_glossary(path: Path | None = None, default: dict[str, dict[str, str]] | None = None) -> dict[str, dict[str, str]]:
    if path and win_path(path).is_file():
        return json.loads(win_path(path).read_text(encoding="utf-8"))
    if default is not None:
        return json.loads(json.dumps(default))
    return {"names": {}, "places": {}, "terms": {}}


def save_glossary(glossary: dict[str, dict[str, str]], path: Path) -> None:
    safe_write_json(path, glossary, overwrite=True)


def flatten_glossary_terms(groups: dict[str, dict[str, str]]) -> dict[str, str]:
    """Validate and flatten grouped glossary dictionaries into {source_term: target_term}."""
    if not isinstance(groups, dict) or any(not isinstance(g, dict) for g in groups.values()):
        raise ValueError("Glossary must be a JSON object mapping group names to term dictionaries.")
    terms: dict[str, str] = {}
    for group in groups.values():
        for key, value in group.items():
            if not isinstance(key, str) or not key.strip() or not isinstance(value, str):
                raise ValueError(f"Invalid glossary entry: {key!r}")
            terms[key] = value
    return terms


def is_translatable(
    text: str,
    category: str = "",
    token_re: re.Pattern[str] | None = None,
) -> tuple[bool, str]:
    """Determine whether a catalog entry should be translated or skipped."""
    if category in ("internal", "credits"):
        return False, f"{category}_category"
    if not text or not text.strip():
        return False, "empty"
    if "#Rejected#" in text:
        return False, "rejected_placeholder"
    rx = token_re or DEFAULT_TOKEN_RE
    stripped = rx.sub("", text).strip()
    if not stripped:
        return False, "tokens_only"
    if not HAS_ALPHA_RE.search(stripped):
        return False, "no_letters"
    if " " not in stripped and ("_" in stripped or "/" in stripped or "\\" in stripped):
        if INTERNAL_ID_RE.match(stripped):
            return False, "internal_identifier"
    if len(stripped) == 1 and stripped.isalpha():
        return False, "single_char"
    return True, "ok"


def mask_tokens_and_terms(
    source: str,
    terms: dict[str, str] | None = None,
    token_re: re.Pattern[str] | None = None,
) -> tuple[str, list[str]]:
    """Replace engine tokens and protected glossary terms with ordered [TP0], [TP1], ... markers."""
    rx = token_re or DEFAULT_TOKEN_RE
    protected: list[str] = []
    terms = terms or {}
    if terms:
        names = "|".join(re.escape(s) for s in sorted(terms, key=len, reverse=True))
        pattern = re.compile(rf"{rx.pattern}|(?<!\w)(?:{names})(?!\w)", re.IGNORECASE)
    else:
        pattern = rx
    by_case = {k.casefold(): v for k, v in terms.items()}

    def _replace(match: re.Match[str]) -> str:
        value = match.group(0)
        protected.append(by_case.get(value.casefold(), value))
        return f"[TP{len(protected) - 1}]"

    return pattern.sub(_replace, source), protected


def restore_tokens_and_terms(
    translated: str,
    protected: list[str],
    normalize_punctuation: bool = True,
) -> str:
    """Restore [TP0], [TP1], ... markers; each must appear exactly once.

    Names may move because Tamil word order differs from English. The order of engine tokens is
    still enforced afterwards by validate_translation().
    """
    found = sorted(int(m.group(1)) for m in MARKER_RE.finditer(translated))
    if found != list(range(len(protected))):
        raise ValueError("Missing or duplicated formatting/name marker")
    text = translated.translate(PUNCTUATION_MAP) if normalize_punctuation else translated
    return MARKER_RE.sub(lambda m: protected[int(m.group(1))], text)


def apply_glossary_post(
    source: str,
    translation: str,
    glossary: dict[str, dict[str, str]],
) -> str:
    """Replace any English glossary proper nouns that survived untranslated."""
    out = translation
    pairs = sorted(flatten_glossary_terms(glossary).items(), key=lambda kv: -len(kv[0]))
    for eng, target in pairs:
        if eng in source and eng in out and eng != target:
            out = re.sub(rf"\b{re.escape(eng)}\b", target, out)
    return out
