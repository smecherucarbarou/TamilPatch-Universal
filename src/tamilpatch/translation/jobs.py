"""Resumable, context-aware, deduplicated SQLite translation job runner."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError

from tamilpatch.core.adapter_api import ScriptMode, ValidationProfile
from tamilpatch.core.db import TranslationDB
from tamilpatch.core.glossary import (
    compile_token_regex,
    mask_tokens_and_terms,
    restore_tokens_and_terms,
)
from tamilpatch.core.text_validation import validate_translation
from tamilpatch.translation.llm_engine import TranslationCancelled
from tamilpatch.translation.models import LLAMA_CPP_RELEASE, MODELS
from tamilpatch.translation.styles import DEFAULT_STYLE_ID, STYLE_PRESETS, TranslationStyle

DIALOGUE_CATEGORIES = (
    "subtitle",
    "dialogue",
    "horseback-dialogue",
    "mission-dialogue",
    "ambient-dialogue",
)


@dataclass
class TranslationProgress:
    done: int
    total: int
    cache_hits: int
    new_translations: int
    failures: int
    elapsed_seconds: float
    rows_per_second: float
    eta_seconds: float
    device: str = "CPU"


def prepare_item(
    row: dict[str, Any],
    terms: dict[str, str],
    context: list[str] | tuple[str, ...] = (),
    token_re: re.Pattern[str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    line, protected = mask_tokens_and_terms(row["source"], terms, token_re=token_re)
    item: dict[str, Any] = {
        "line": line,
        "kind": row["category"],
        "max_ascii_bytes_if_possible": len(row["source"].encode("utf-8")),
    }
    if row.get("label"):
        item["label"] = row["label"]
    if row.get("speaker"):
        item["speaker"] = row["speaker"]
    if context:
        item["related_dialogue"] = list(context)
    return item, protected


def collect_related_dialogue(db: TranslationDB) -> dict[str, list[str]]:
    """Collect neighboring dialogue lines so the LLM preserves conversational context."""
    groups: dict[tuple[str, str], list[tuple[int, str, str]]] = defaultdict(list)
    placeholders = ",".join("?" for _ in DIALOGUE_CATEGORIES)
    rows = db.conn.execute(
        f"SELECT id, table_name, label, source FROM entries WHERE active=1 AND category IN ({placeholders})",
        DIALOGUE_CATEGORIES,
    )
    for row in rows:
        match = re.fullmatch(r"(.*?)(\d+)", row["label"] or "")
        if match:
            groups[(row["table_name"], match.group(1).casefold())].append(
                (int(match.group(2)), row["id"], row["source"][:200])
            )
    contexts: dict[str, list[str]] = {}
    for group in groups.values():
        group.sort()
        for i, (number, eid, _) in enumerate(group):
            ctx = [
                src
                for n, other, src in group[max(i - 1, 0) : i + 2]
                if other != eid and abs(n - number) == 1
            ]
            if ctx:
                contexts[eid] = ctx
    return contexts


def run_batch(
    engine: Any,
    rows: list[dict[str, Any]],
    terms: dict[str, str],
    style: TranslationStyle,
    *,
    contexts: dict[str, list[str]] | None = None,
    validation_profile: ValidationProfile | None = None,
    script_mode: ScriptMode = "tanglish",
) -> list[tuple[str, list[str]]]:
    token_re = compile_token_regex(validation_profile.token_regex if validation_profile else None)
    prepared = [
        prepare_item(row, terms, (contexts or {}).get(row["id"], ()), token_re=token_re)
        for row in rows
    ]
    items = [item for item, _ in prepared]
    prompt = f"{style.system_prompt}\nStyle: {style.style_instruction}"

    try:
        estimates = sum(max(64, int(len(r["source"]) * 0.75) + 48) for r in rows)
        values = engine.generate(prompt, items, min(2048, estimates))
    except (ValueError, KeyError) as exc:
        if len(rows) == 1:
            return [("", [f"Invalid model response: {exc}"])]
        pivot = len(rows) // 2
        return run_batch(
            engine,
            rows[:pivot],
            terms,
            style,
            contexts=contexts,
            validation_profile=validation_profile,
            script_mode=script_mode,
        ) + run_batch(
            engine,
            rows[pivot:],
            terms,
            style,
            contexts=contexts,
            validation_profile=validation_profile,
            script_mode=script_mode,
        )
    except HTTPError as exc:
        if exc.code != 400:
            raise
        if len(rows) == 1:
            return [("", ["Model rejected row (possibly exceeds context window)"])]
        pivot = len(rows) // 2
        return run_batch(
            engine,
            rows[:pivot],
            terms,
            style,
            contexts=contexts,
            validation_profile=validation_profile,
            script_mode=script_mode,
        ) + run_batch(
            engine,
            rows[pivot:],
            terms,
            style,
            contexts=contexts,
            validation_profile=validation_profile,
            script_mode=script_mode,
        )

    outputs: list[tuple[str, list[str]]] = []
    for row, value, (_, protected) in zip(rows, values, prepared, strict=True):
        try:
            result = restore_tokens_and_terms(
                value,
                protected,
                normalize_punctuation=(script_mode == "tanglish"),
            )
            errors = validate_translation(
                row["source"],
                result,
                script_mode=script_mode,
                profile=validation_profile,
                token_re=token_re,
                max_bytes=row.get("max_bytes"),
            )
            if script_mode == "tanglish":
                plain_src = re.sub(r"[^a-z]+", " ", token_re.sub("", row["source"]).lower()).strip()
                plain_res = re.sub(r"[^a-z]+", " ", token_re.sub("", result).lower()).strip()
                if not plain_res:
                    errors.append("Model produced no Latin words")
                elif plain_res == plain_src and len(plain_src) >= 4:
                    errors.append("Same as English; review untranslated text")
            outputs.append((result, errors))
        except ValueError as exc:
            if protected and len(rows) > 1:
                outputs.extend(
                    run_batch(
                        engine,
                        [row],
                        terms,
                        style,
                        contexts=contexts,
                        validation_profile=validation_profile,
                        script_mode=script_mode,
                    )
                )
            else:
                outputs.append(("", [str(exc)]))
    return outputs


def translate_database(
    db: TranslationDB,
    engine: Any,
    *,
    terms: dict[str, str] | None = None,
    style: TranslationStyle | None = None,
    categories: list[str] | None = None,
    batch_size: int = 8,
    pause: threading.Event | None = None,
    cancel: threading.Event | None = None,
    progress_cb: Callable[[TranslationProgress], None] | None = None,
    validation_profile: ValidationProfile | None = None,
    script_mode: ScriptMode = "tanglish",
    limit: int | None = None,
) -> TranslationProgress:
    """Resumable batch translation job with pause/resume, cancel, and deduplication cache."""
    pause = pause or threading.Event()
    cancel = cancel or threading.Event()
    terms = terms or {}
    style = style or STYLE_PRESETS[DEFAULT_STYLE_ID]
    token_re = compile_token_regex(validation_profile.token_regex if validation_profile else None)

    rows = db.pending_entries(categories=categories, limit=limit)
    if not rows:
        return TranslationProgress(0, 0, 0, 0, 0, 0.0, 0.0, 0.0, getattr(engine, "device", "CPU").upper())

    contexts = collect_related_dialogue(db)
    model_sha = MODELS[engine.model].sha256 if engine.model in MODELS else engine.model
    signature = json.dumps(
        [style.system_prompt, style.style_instruction, terms, model_sha, LLAMA_CPP_RELEASE],
        sort_keys=True,
    )
    model_id = f"{engine.model}:{hashlib.sha256(signature.encode()).hexdigest()[:20]}"

    done = hits = new = failures = 0
    started = time.perf_counter()
    max_batch_chars = 1200
    try:
        with engine.open():
            pos = 0
            while pos < len(rows):
                while pause.is_set() and not cancel.wait(0.15):
                    pass
                if cancel.is_set():
                    break
                # Dynamic char-budget batching so short UI/subtitles batch fast while long files never overflow
                group: list[dict[str, Any]] = []
                chars = 0
                while pos < len(rows) and len(group) < batch_size:
                    row_len = len(rows[pos]["source"])
                    if group and chars + row_len > max_batch_chars:
                        break
                    group.append(rows[pos])
                    chars += row_len
                    pos += 1
                missing: dict[str, list[dict[str, Any]]] = defaultdict(list)
                updates: list[tuple[str, str, str, str, str]] = []
                cached: list[tuple[str, str, str, str]] = []

                for row in group:
                    item, _ = prepare_item(row, terms, contexts.get(row["id"], ()), token_re=token_re)
                    if row["category"] not in DIALOGUE_CATEGORIES:
                        item.pop("label", None)
                    bucket = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
                    hit = db.cache_get(model_id, bucket, row["source"])
                    if hit is None:
                        missing[bucket].append(row)
                    else:
                        hits += 1
                        updates.append((hit, "auto_translated", "", model_id, row["id"]))

                if missing:
                    targets = [v[0] for v in missing.values()]
                    outputs = run_batch(
                        engine,
                        targets,
                        terms,
                        style,
                        contexts=contexts,
                        validation_profile=validation_profile,
                        script_mode=script_mode,
                    )
                    for (bucket, same), (result, errors) in zip(missing.items(), outputs, strict=True):
                        if errors:
                            failures += len(same)
                        else:
                            new += 1
                            hits += len(same) - 1
                            cached.append((model_id, bucket, same[0]["source"], result))
                        state = "failed_validation" if errors else "auto_translated"
                        updates.extend(
                            (result, state, " | ".join(errors), model_id, r["id"]) for r in same
                        )

                db.cache_put_many(cached)
                db.update_auto_translations(updates)
                done += len(group)
                elapsed = max(time.perf_counter() - started, 1e-6)
                rate = done / elapsed
                eta = (len(rows) - done) / max(rate, 1e-6)
                snap = TranslationProgress(
                    done=done,
                    total=len(rows),
                    cache_hits=hits,
                    new_translations=new,
                    failures=failures,
                    elapsed_seconds=elapsed,
                    rows_per_second=rate,
                    eta_seconds=eta,
                    device=getattr(engine, "device", "CPU").upper(),
                )
                if progress_cb:
                    progress_cb(snap)
    except TranslationCancelled:
        pass

    elapsed = max(time.perf_counter() - started, 1e-6)
    rate = done / elapsed if done else 0.0
    eta = (len(rows) - done) / rate if rate > 0 else 0.0
    return TranslationProgress(
        done=done,
        total=len(rows),
        cache_hits=hits,
        new_translations=new,
        failures=failures,
        elapsed_seconds=elapsed,
        rows_per_second=rate,
        eta_seconds=eta,
        device=getattr(engine, "device", "CPU").upper(),
    )
