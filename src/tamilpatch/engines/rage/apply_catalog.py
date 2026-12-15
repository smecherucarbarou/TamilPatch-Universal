"""Priority-aware string arena compaction and RSC05 virtual-page expansion for RDR1 PS5."""
from __future__ import annotations

import struct
from typing import Any

from tamilpatch.engines.rage import localize
from tamilpatch.engines.rage.ps5_strings import check

CATEGORY_PRIORITY = {
    "subtitle": 0,
    "mission-dialogue": 1,
    "horseback-dialogue": 2,
    "ambient-dialogue": 3,
    "dialogue-candidate": 4,
    "tutorial": 5,
    "objective": 6,
    "main-menu": 7,
    "pause-menu": 8,
    "hud": 9,
    "ui-label": 10,
    "ui-candidate": 11,
    "inventory": 12,
    "map": 13,
    "review": 14,
}


def extract_arenas(
    raw: bytes, spans: list[tuple[int, int, str]] | None = None
) -> tuple[list[tuple[int, int]], int, int]:
    """Return disjoint writable byte intervals covering string spans and trailing 0xCD."""
    if spans is None:
        spans = localize.spans(raw, "st-le")
    root = struct.unpack_from("<I", raw, 8)[0] & 0xFFFFFFF
    end = max(root + 16, len(raw.rstrip(b"\xcd")), max((b + 1 for _, b, _ in spans), default=0))
    tail_pos = (end + 15) & ~15
    tail_free = max(0, len(raw) - tail_pos)

    sorted_spans = sorted((a, b + 1) for a, b, _ in spans)
    arenas: list[tuple[int, int]] = []
    for a, b1 in sorted_spans:
        if arenas and a == arenas[-1][1]:
            arenas[-1] = (arenas[-1][0], b1)
        else:
            arenas.append((a, b1))
    if tail_free > 0 and raw[tail_pos:] == b"\xcd" * tail_free:
        if arenas and tail_pos == arenas[-1][1]:
            arenas[-1] = (arenas[-1][0], len(raw))
        else:
            arenas.append((tail_pos, len(raw)))
    return arenas, tail_pos, tail_free


def _pack_into_arenas(
    arenas: list[tuple[int, int]], items: list[tuple[int, bytes]]
) -> dict[int, int] | None:
    """Best-fit decreasing bin packing of (index, encoded_bytes) into arenas."""
    slots = [[a, b - a] for a, b in arenas]
    placements: dict[int, int] = {}
    for idx, encoded in sorted(items, key=lambda x: (-(len(x[1]) + 1), x[0])):
        need = len(encoded) + 1
        best_i = -1
        best_rem = 1 << 60
        for i, (_, rem) in enumerate(slots):
            if rem >= need and rem < best_rem:
                best_rem = rem
                best_i = i
        if best_i == -1:
            return None
        placements[idx] = slots[best_i][0]
        slots[best_i][0] += need
        slots[best_i][1] -= need
    return placements


def plan_resource_fit(
    raw: bytes, candidates: dict[str, dict[str, Any]]
) -> tuple[set[str], list[dict[str, Any]], int]:
    """Select the maximal priority-aware subset of edits that fits in raw via arena compaction."""
    spans = localize.spans(raw, "st-le")
    arenas, _, _ = extract_arenas(raw, spans)
    total_arena_bytes = sum(b - a for a, b in arenas)

    unchanged_bytes = 0
    shrinking_or_same = []
    growing = []

    for idx, (a, b, ident) in enumerate(spans):
        k = ident.split(":")[-1]
        if k not in candidates:
            unchanged_bytes += b - a + 1
            continue
        cand = candidates[k]
        enc = cand["text"].encode("utf-8")
        old_sz = b - a + 1
        new_sz = len(enc) + 1
        delta = new_sz - old_sz
        if delta <= 0:
            shrinking_or_same.append((k, idx, enc, old_sz, new_sz, delta))
        else:
            growing.append((cand["priority"], delta, k, idx, enc, old_sz, new_sz))

    all_items = []
    for idx, (a, b, ident) in enumerate(spans):
        k = ident.split(":")[-1]
        if k in candidates:
            all_items.append((idx, candidates[k]["text"].encode("utf-8")))
        else:
            all_items.append((idx, raw[a:b]))

    if _pack_into_arenas(arenas, all_items) is not None:
        used = sum(len(b) + 1 for _, b in all_items)
        return set(candidates), [], max(0, total_arena_bytes - used)

    selected = {k for k, *_ in shrinking_or_same}
    base_bytes = unchanged_bytes + sum(new_sz for _, _, _, _, new_sz, _ in shrinking_or_same)
    base_bytes += sum(old_sz for _, _, _, _, _, old_sz, _ in growing)
    slack = total_arena_bytes - base_bytes

    growing.sort(key=lambda x: (x[0], x[1], x[2]))

    current_map: dict[int, bytes] = {}
    for idx, (a, b, ident) in enumerate(spans):
        k = ident.split(":")[-1]
        current_map[idx] = candidates[k]["text"].encode("utf-8") if k in selected else raw[a:b]

    overflow = []
    tentative = []
    for prio, delta, k, idx, enc, old_sz, new_sz in growing:
        if delta <= slack:
            slack -= delta
            tentative.append((prio, delta, k, idx, enc, old_sz, new_sz))
        else:
            overflow.append({"key": k, "needed": new_sz, "slot": old_sz - 1, "delta": delta})

    for _, _, k, idx, enc, _, _ in tentative:
        current_map[idx] = enc
    if _pack_into_arenas(arenas, list(current_map.items())) is not None:
        selected.update(k for _, _, k, *_ in tentative)
        used = sum(len(b) + 1 for b in current_map.values())
        return selected, overflow, max(0, total_arena_bytes - used)

    for prio, delta, k, idx, enc, old_sz, new_sz in reversed(tentative):
        a, b, _ = spans[idx]
        current_map[idx] = raw[a:b]
        overflow.append({"key": k, "needed": new_sz, "slot": old_sz - 1, "delta": delta})
        if _pack_into_arenas(arenas, list(current_map.items())) is not None:
            break
    kept_tentative = {k for _, _, k, idx, enc, _, _ in tentative if current_map[idx] == enc}
    selected.update(kept_tentative)
    used = sum(len(b) + 1 for b in current_map.values())
    return selected, overflow, max(0, total_arena_bytes - used)


def _fit_simple(
    raw: bytes,
    doc: dict[str, Any],
    spans: list[tuple[int, int, str]],
    places: list[int],
) -> tuple[bytes, list[dict[str, Any]]] | None:
    root = struct.unpack_from("<I", raw, 8)[0] & 0xFFFFFFF
    end = max(root + 16, len(raw.rstrip(b"\xcd")), max((b + 1 for _, b, _ in spans), default=0))
    pos = (end + 15) & ~15
    output = bytearray(raw)
    moved: list[dict[str, Any]] = []
    for (a, b, ident), ptr, row in zip(spans, places, doc["rows"], strict=True):
        check(row["id"] == ident, "record drift")
        encoded = row["text"].encode()
        if raw[a:b] == encoded:
            continue
        check(b"\0" not in encoded, "NUL edit")
        if len(encoded) <= b - a:
            output[a:b] = encoded.ljust(b - a, b"\0")
        else:
            stop = pos + len(encoded) + 1
            if stop > len(raw) or raw[pos:stop] != b"\xcd" * (stop - pos):
                return None
            old = struct.unpack_from("<I", raw, ptr)[0]
            check(old == 0x50000000 + a, "pointer class")
            struct.pack_into("<I", output, ptr, 0x50000000 + pos)
            output[pos:stop] = encoded + b"\0"
            moved.append({"id": ident, "pointer": ptr, "original": a, "offset": pos, "end": stop})
            pos = stop
    return bytes(output), moved


def fit(raw: bytes, doc: dict[str, Any]) -> tuple[bytes, list[dict[str, Any]]]:
    places: list[int] = []
    spans = localize.spans(raw, "st-le", pointer_slots=places)
    simple = _fit_simple(raw, doc, spans, places)
    if simple is not None:
        result, moved = simple
        check(localize.export(result, "st-le")["rows"] == doc["rows"], "resource readback")
        return result, moved

    arenas, _, _ = extract_arenas(raw, spans)
    items: list[tuple[int, bytes]] = []
    for idx, ((a, b, ident), row) in enumerate(zip(spans, doc["rows"], strict=True)):
        check(row["id"] == ident, "record drift")
        encoded = row["text"].encode()
        check(b"\0" not in encoded, "NUL edit")
        items.append((idx, encoded))

    placements = _pack_into_arenas(arenas, items)
    check(placements is not None, "insufficient string arena capacity")

    output = bytearray(raw)
    for start, end in arenas:
        output[start:end] = b"\xcd" * (end - start)

    moved: list[dict[str, Any]] = []
    for idx, ((a, b, ident), ptr, (_, encoded)) in enumerate(zip(spans, places, items, strict=True)):
        old = struct.unpack_from("<I", raw, ptr)[0]
        check(old == 0x50000000 + a, "pointer class")
        new_pos = placements[idx]
        stop = new_pos + len(encoded) + 1
        output[new_pos:stop] = encoded + b"\0"
        if new_pos != a:
            struct.pack_into("<I", output, ptr, 0x50000000 + new_pos)
            moved.append({"id": ident, "pointer": ptr, "original": a, "offset": new_pos, "end": stop})

    result = bytes(output)
    check(len(result) == len(raw), "resource size drift")
    check(localize.export(result, "st-le")["rows"] == doc["rows"], "resource readback")
    return result, moved


def expand_rsc05_header(header: bytes, extra_bytes: int) -> tuple[bytes, int]:
    check(len(header) == 12 and header[:4] == b"RSC\x05", "expected RSC05 header")
    kind, flags = struct.unpack_from("<II", header, 4)
    check(kind == 1 and (flags >> 30) == 3 and not (flags & 0x3FFF8000), "expected virtual-only RSC05 type 1")
    shift = (flags >> 11) & 15
    count = flags & 2047
    unit = 1 << (shift + 8)
    pages_needed = (extra_bytes + unit - 1) // unit
    new_count = count + pages_needed
    check(new_count <= 2047 and (new_count << (shift + 8)) <= (32 << 20), "RSC05 virtual page limit exceeded")
    new_flags = (flags & ~2047) | new_count
    new_header = struct.pack("<4sII", b"RSC\x05", kind, new_flags)
    return new_header, pages_needed * unit


def fit_or_expand(
    raw: bytes, header: bytes, doc: dict[str, Any]
) -> tuple[bytes, bytes, list[dict[str, Any]], int]:
    try:
        new_raw, moved = fit(raw, doc)
        return new_raw, header, moved, 0
    except ValueError as exc:
        if "insufficient string arena capacity" not in str(exc):
            raise

    spans = localize.spans(raw, "st-le")
    arenas, _, _ = extract_arenas(raw, spans)
    total_arena = sum(b - a for a, b in arenas)
    total_need = sum(len(row["text"].encode("utf-8")) + 1 for row in doc["rows"])
    deficit = max(1, total_need - total_arena)

    for extra_pad in (0, 4096, 16384):
        new_header, added = expand_rsc05_header(header, deficit + extra_pad)
        expanded_raw = raw + (b"\xcd" * added)
        try:
            new_raw, moved = fit(expanded_raw, doc)
            return new_raw, new_header, moved, added
        except ValueError as exc2:
            if "insufficient string arena capacity" not in str(exc2):
                raise
    raise ValueError("insufficient string arena capacity even after virtual page expansion")
