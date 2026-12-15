"""RDR1 StringTable (st-le / st-be) and segmented UTF-16LE localization codec."""
from __future__ import annotations

import re
from struct import pack, pack_into, unpack_from
from typing import Any

from tamilpatch.core.portability import sha256_bytes
from tamilpatch.engines.rage import ps5_strings
from tamilpatch.engines.rage.ps5_strings import check


def spans(data: bytes, fmt: str, *, pointer_slots: list[int] | None = None) -> list[tuple[int, int, str]]:
    if fmt in ("st-be", "st-le"):
        def word(pos: int) -> int:
            check(0 <= pos <= len(data) - 4, "ST pointer")
            return unpack_from(">I" if fmt == "st-be" else "<I", data, pos)[0]

        def ptr(pos: int) -> int:
            return word(pos) & 0xFFFFFFF

        root = ptr(8)
        count, base = word(root), ptr(root + 4)
        check(root >= 12 and base and 0 < count <= 1_000_000 and base + 4 * count <= len(data), "ST buckets")
        used: set[int] = set()
        records: list[tuple[int, int, str]] = []
        structures = [(0, 12), (root, root + 16), (base, base + 4 * count)]
        for i in range(count):
            node = ptr(base + 4 * i)
            while node:
                check(node not in used, "ST cycle")
                used.add(node)
                entry = ptr(node + 4)
                start = ptr(entry + 4)
                check(entry and 0 < start < len(data), "ST entry")
                end = data.index(0, start)
                structures.extend([(node, node + 12), (entry, entry + 8)])
                if pointer_slots is not None:
                    pointer_slots.append(entry + 4)
                records.append((start, end, f"{i}:{word(entry):08X}"))
                node = ptr(node + 8) if word(entry) else 0
        last = 0
        for a, b in sorted(structures + [(a, b + 1) for a, b, _ in records]):
            check(last <= a <= b <= len(data), "overlapping ST layout")
            last = b
        return records

    check(fmt == "utf8", "Unsupported format")
    start = 3 if data.startswith(b"\xef\xbb\xbf") else 0
    rows: list[tuple[int, int, str]] = []
    for line in re.split(rb"\r\n|\r|\n", data[start:]):
        rows.append((start, start + len(line), str(len(rows))))
        start += len(line) + (2 if data.startswith(b"\r\n", start + len(line)) else 1)
    return rows


def export(data: bytes, fmt: str) -> dict[str, Any]:
    if fmt == "ps5-segments":
        return {"source": sha256_bytes(data), "format": fmt, "rows": ps5_strings.segmented(data)[0]}
    if fmt == "strtbl":
        return {"source": sha256_bytes(data), "format": fmt, "rows": segmented_strtbl(data)[0]}
    return {
        "source": sha256_bytes(data),
        "format": fmt,
        "rows": [{"id": k, "text": data[a:b].decode()} for a, b, k in spans(data, fmt)],
    }


def restore(data: bytes, doc: dict[str, Any]) -> bytes:
    check(doc["source"] == sha256_bytes(data), "source mismatch")
    fmt = doc["format"]
    if fmt == "ps5-segments":
        return ps5_strings.segmented(data, doc["rows"])[1]
    if fmt == "strtbl":
        return segmented_strtbl(data, doc["rows"])[1]
    edits = []
    for (a, b, k), row in zip(spans(data, fmt), doc["rows"], strict=True):
        raw = row["text"].encode()
        check(k == row["id"] and b"\0" not in raw, "id or embedded NUL")
        if fmt.startswith("st-"):
            check(len(raw) <= b - a, "ST slot too small")
            raw = raw.ljust(b - a, b"\0")
        else:
            check(not re.search(rb"[\r\n]", raw), "preserve line boundaries")
        edits.append((a, b, raw))
    result = bytearray(data)
    for a, b, raw in sorted(edits, reverse=True):
        result[a:b] = raw
    return bytes(result)


def segmented_strtbl(data: bytes, rows: list[dict[str, str]] | None = None) -> tuple[list[dict[str, str]], bytes]:
    def u32(pos: int) -> int:
        check(pos + 4 <= len(data), "truncated strtbl")
        return unpack_from("<I", data, pos)[0]

    count = u32(0)
    check(1 <= count <= 14, "segment count")
    offsets = [u32(4 + 4 * i) for i in range(count)] + [len(data)]
    check(offsets[0] >= 4 + 4 * count, "segment header")
    out = bytearray(data[: offsets[0]])
    result: list[dict[str, str]] = []
    for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
        check(start + 14 <= end <= len(data), "segment extent")
        pack_into("<I", out, 4 + 4 * i, len(out))
        n = u32(start)
        pos = start + 14
        out.extend(data[start:pos])
        padded = i + 1 in (1, 2, 3, 10, 11)
        encoding = "ascii" if i == 0 else "latin1"
        for j in range(n):
            units = u32(pos)
            pos += 4
            stop = pos + 2 * (units - 1 + int(padded))
            tail = 20 if j + 1 < n else 10
            check(units and stop + tail <= end and data[stop : stop + 4] == pack("<f", 1.0), "unsupported strtbl layout")
            raw = data[pos:stop]
            if padded:
                check(raw.endswith(b"\0\0") and not any(raw[1::2]), "invalid padded slot")
                text = raw[:-2:2].decode(encoding)
            else:
                text = raw.decode("utf-16le")
            key = f"{i}:{j}"
            if rows is not None:
                check(len(result) < len(rows) and rows[len(result)]["id"] == key, "strtbl row mismatch")
                text = rows[len(result)]["text"]
            check("\0" not in text, "NUL in strtbl")
            if padded:
                text.encode(encoding)
            value = text.encode("utf-16le")
            out.extend(pack("<I", 1 + len(value) // 2) + value + (bytes(2) if padded else b""))
            out.extend(data[stop : stop + tail])
            pos = stop + tail
            result.append({"id": key, "text": text})
        check(pos == end, "unrecognized segment trailer")
    check(rows is None or len(rows) == len(result), "extra strtbl rows")
    return result, bytes(out)
