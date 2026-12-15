"""Lossless native segmented UTF-16LE parser/serializer for RDR1 PS5 (PPSA30528)."""
from __future__ import annotations

from struct import pack, pack_into, unpack_from


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def segmented(data: bytes, rows: list[dict[str, str]] | None = None) -> tuple[list[dict[str, str]], bytes]:
    def u32(pos: int) -> int:
        check(pos + 4 <= len(data), "short field")
        return unpack_from("<I", data, pos)[0]

    count = u32(0)
    check(count == 14, "segment count")
    offsets = [u32(4 + 4 * i) for i in range(count)] + [len(data)]
    check(60 <= offsets[0] <= len(data), "id block")
    output = bytearray(data[: offsets[0]])
    records: list[dict[str, str]] = []
    for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
        check(start <= end <= len(data), "segment bounds")
        pack_into("<I", output, 4 + 4 * i, len(output))
        if start == end:
            continue
        n = u32(start)
        pos = start + 4
        output.extend(data[start:pos])
        for j in range(n):
            key = u32(pos)
            units = u32(pos + 10)
            a = pos + 14
            b = a + units * 2
            check(units and b + 10 <= end and data[b - 2 : b] == bytes(2), "UTF16 bounds")
            raw = data[a : b - 2]
            text = raw.decode("utf-16le")
            ident = f"{i}:{j}:{key:08X}"
            if rows is not None:
                check(len(records) < len(rows) and rows[len(records)]["id"] == ident, "row drift")
                edited = rows[len(records)]["text"]
                if edited != text:
                    check("\0" not in edited, "NUL edit")
                    raw = edited.encode("utf-16le")
                    text = edited
            output.extend(data[pos : pos + 10])
            output.extend(pack("<I", len(raw) // 2 + 1))
            output.extend(raw)
            output.extend(data[b - 2 : b + 10])
            pos = b + 10
            records.append({"id": ident, "text": text})
        check(pos == end, "segment trailer")
    check(rows is None or len(records) == len(rows), "extra rows")
    return records, bytes(output)
