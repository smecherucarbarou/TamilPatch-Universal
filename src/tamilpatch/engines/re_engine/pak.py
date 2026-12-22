"""Clean-room pure-Python RE Engine KPKA v4 .pak reader and additive patch .pak writer."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import struct
import zlib

from tamilpatch.core import zstd_compat as zstd
from tamilpatch.core.portability import safe_write_bytes, win_path

KPKA_MAGIC = b"KPKA"
PATCH_RE = re.compile(r"^re_chunk_000\.pak\.patch_(\d+)\.pak$", re.IGNORECASE)


@dataclass(frozen=True)
class PakEntry:
    hash_lower: int
    hash_upper: int
    pak_path: Path
    offset: int
    compressed_size: int
    decompressed_size: int
    flags: int
    checksum: int

    @property
    def hash_key(self) -> str:
        return f"{self.hash_lower:08x}_{self.hash_upper:08x}"


def list_pak_chain(game_dir: Path) -> list[Path]:
    """Return RE Engine re_chunk_000.pak and patch_NNN.pak files in ascending mount order."""
    wdir = win_path(game_dir)
    if not wdir.is_dir():
        return []
    base = game_dir / "re_chunk_000.pak"
    paks: list[tuple[int, Path]] = []
    if win_path(base).is_file():
        paks.append((0, base))
    for item in wdir.iterdir():
        if not item.is_file():
            continue
        m = PATCH_RE.match(item.name)
        if m:
            paks.append((int(m.group(1)), game_dir / item.name))
    paks.sort(key=lambda pair: pair[0])
    return [p for _, p in paks]


def next_patch_pak_name(game_dir: Path) -> str:
    """Return the next additive patch .pak filename (e.g. re_chunk_000.pak.patch_012.pak)."""
    max_num = 0
    for p in list_pak_chain(game_dir):
        m = PATCH_RE.match(p.name)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"re_chunk_000.pak.patch_{max_num + 1:03d}.pak"


def read_pak_toc(pak_path: Path) -> tuple[int, list[PakEntry]]:
    """Read KPKA v4 header fingerprint and entry table."""
    with win_path(pak_path).open("rb") as f:
        hdr = f.read(16)
        if len(hdr) < 16:
            raise ValueError(f"Truncated PAK header: {pak_path.name}")
        magic, major, minor, feature, count, fingerprint = struct.unpack("<4sBBHII", hdr)
        if magic != KPKA_MAGIC or major != 4:
            raise ValueError(f"Unsupported PAK format in {pak_path.name}: {magic!r} v{major}.{minor}")
        if feature != 0:
            raise ValueError(f"Encrypted/extended KPKA feature ({feature:#x}) in {pak_path.name} is not supported.")
        toc = f.read(count * 48)
        if len(toc) != count * 48:
            raise ValueError(f"Truncated PAK TOC in {pak_path.name}")
        entries: list[PakEntry] = []
        for i in range(count):
            hl, hu, off, csz, dsz, flags, csum = struct.unpack_from("<IIQQQQQ", toc, i * 48)
            entries.append(
                PakEntry(
                    hash_lower=hl,
                    hash_upper=hu,
                    pak_path=pak_path,
                    offset=off,
                    compressed_size=csz,
                    decompressed_size=dsz,
                    flags=flags,
                    checksum=csum,
                )
            )
    return fingerprint, entries


def read_pak_entry_bytes(entry: PakEntry) -> bytes:
    """Read and decompress a single KPKA v4 entry."""
    comp = entry.flags & 0xF
    with win_path(entry.pak_path).open("rb") as f:
        f.seek(entry.offset)
        raw = f.read(entry.compressed_size)
    if comp == 0:
        return raw
    if comp == 1:
        return zlib.decompress(raw, -15)
    if comp == 2:
        return zstd.decompress(raw)
    raise ValueError(f"Unsupported PAK compression mode: {comp}")


def is_generated_patch(pak_path: Path, entries: list[PakEntry]) -> bool:
    """True for patches written by write_kpka_v4_patch_pak: packed, uncompressed, no checksums, only GMSG."""
    if not entries or not PATCH_RE.match(pak_path.name):
        return False
    cursor = 16 + len(entries) * 48
    with win_path(pak_path).open("rb") as f:
        for e in entries:
            if e.flags or e.checksum or e.offset != cursor or e.compressed_size != e.decompressed_size:
                return False
            f.seek(e.offset + 4)
            if f.read(4) != b"GMSG":
                return False
            cursor += e.compressed_size
    return True


def scan_pak_msg_entries(
    game_dir: Path,
) -> tuple[int, dict[str, tuple[PakEntry, int]], list[str]]:
    """Scan KPKA v4 .pak chain and return (fingerprint, {hash_key: (PakEntry, msg_version)}, ignored patches).

    Installed TamilPatch patches are ignored so their translations are never read as original text.
    """
    chain = list_pak_chain(game_dir)
    if not chain:
        return 0, {}, []

    latest: dict[tuple[int, int], PakEntry] = {}
    base_fp = 0
    ignored: list[str] = []
    for idx, pak_path in enumerate(chain):
        fp, entries = read_pak_toc(pak_path)
        if idx == 0:
            base_fp = fp
        elif is_generated_patch(pak_path, entries):
            ignored.append(pak_path.name)
            continue
        for e in entries:
            latest[(e.hash_lower, e.hash_upper)] = e

    by_pak: dict[Path, list[PakEntry]] = {}
    for entry in latest.values():
        by_pak.setdefault(entry.pak_path, []).append(entry)

    found: dict[str, tuple[PakEntry, int]] = {}
    for pak_path, items in by_pak.items():
        items.sort(key=lambda e: e.offset)
        with win_path(pak_path).open("rb") as f:
            for e in items:
                if e.decompressed_size < 32 or e.decompressed_size > 8_000_000:
                    continue
                comp = e.flags & 0xF
                if comp not in (0, 1, 2):
                    continue
                f.seek(e.offset)
                if comp == 0:
                    head = f.read(16)
                elif comp == 1:
                    chunk = f.read(min(e.compressed_size, 256))
                    try:
                        head = zlib.decompressobj(-15).decompress(chunk, 16)
                    except Exception:
                        continue
                else:
                    chunk = f.read(min(e.compressed_size, 256))
                    try:
                        head = zstd.ZstdDecompressor().decompress(chunk, 16)
                    except Exception:
                        continue
                if len(head) >= 8 and head[4:8] == b"GMSG":
                    ver = struct.unpack_from("<I", head, 0)[0]
                    found[e.hash_key] = (e, ver)

    return base_fp, found, ignored


def write_kpka_v4_patch_pak(
    output_path: Path,
    payloads: list[tuple[int, int, bytes]],
    *,
    fingerprint: int = 0x4E506FCA,
) -> Path:
    """Write a non-destructive additive KPKA v4.0 .pak archive with TOC sorted by (hash_upper, hash_lower)."""
    # RE Engine binary-searches TOC by 64-bit (hash_upper << 32) | hash_lower
    ordered = sorted(payloads, key=lambda item: (item[1], item[0]))
    count = len(ordered)
    data_start = 16 + count * 48

    buf = bytearray()
    buf.extend(struct.pack("<4sBBHII", KPKA_MAGIC, 4, 0, 0, count, fingerprint))

    cursor = data_start
    for hl, hu, data in ordered:
        size = len(data)
        buf.extend(struct.pack("<IIQQQQQ", hl, hu, cursor, size, size, 0, 0))
        cursor += size

    for _, _, data in ordered:
        buf.extend(data)

    return safe_write_bytes(output_path, bytes(buf), overwrite=True)
