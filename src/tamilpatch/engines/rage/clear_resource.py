"""Clear RSC05 type-1 little-endian Zstd resource codec for RDR1 PS5."""
from __future__ import annotations

from struct import unpack_from

from tamilpatch.core import zstd_compat as zstd
from tamilpatch.engines.rage import localize
from tamilpatch.engines.rage.ps5_strings import check

MAX_RESOURCE_BYTES = 32 << 20


def decode(blob: bytes) -> bytes:
    check(12 < len(blob) <= MAX_RESOURCE_BYTES and blob[:4] == b"RSC\x05", "expected clear RSC05")
    kind, flags = unpack_from("<II", blob, 4)
    check(kind == 1 and flags >> 30 == 3 and not flags & 0x3FFF8000, "expected compressed type 1, virtual only")
    size = (flags & 2047) << (((flags >> 11) & 15) + 8)
    check(0 < size <= MAX_RESOURCE_BYTES and blob[12:16] == b"\x28\xb5\x2f\xfd", "size or codec")
    decoder = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: 25})
    raw = decoder.decompress(blob[12:], size + 1)
    check(decoder.eof and not decoder.unused_data and len(raw) == size, "frame length")
    rows = localize.spans(raw, "st-le")
    root = unpack_from("<I", raw, 8)[0] & 0xFFFFFFF
    check(unpack_from("<I", raw, root + 12)[0] == len(rows), "declared string count")
    if not rows:
        count, buckets = unpack_from("<II", raw, root)
        buckets &= 0xFFFFFFF
        check(not any(raw[buckets : buckets + 4 * count]), "nonempty buckets")
    return raw


def encode(raw: bytes, header: bytes) -> bytes:
    result = header + zstd.compress(raw)
    check(decode(result) == raw, "compression roundtrip")
    return result
