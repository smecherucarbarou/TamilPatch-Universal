"""RE Engine .msg.* binary wrapper over MIT-licensed REMSG_Converter."""
from __future__ import annotations

import io
from pathlib import Path
import struct
from typing import Any
import uuid

import mmh3

from tamilpatch.core.portability import safe_read_bytes, win_path
from tamilpatch.engines.re_engine.vendor.REMSG import (
    Entry,
    LANG_LIST,
    MSG,
    VERSION_2_LANG_COUNT,
    isVersionEntryByHash,
)


def peek_msg_header(data: bytes) -> tuple[int, bytes]:
    """Read (version, magic) from the first 8 bytes of an RE Engine .msg file."""
    if len(data) < 16:
        raise ValueError("File too small to be an RE Engine .msg resource.")
    version, magic = struct.unpack_from("<I4s", data, 0)
    if magic != b"GMSG":
        raise ValueError(f"Invalid RE Engine .msg magic: {magic!r} (expected b'GMSG').")
    return version, magic


def read_msg_bytes(data: bytes) -> MSG:
    peek_msg_header(data)
    msg = MSG()
    msg.readMSG(io.BytesIO(data))  # type: ignore[arg-type]
    return msg


def read_msg_file(path: Path) -> MSG:
    return read_msg_bytes(safe_read_bytes(path))


def write_msg_bytes(msg: MSG) -> bytes:
    return msg.writeMSG()


def find_lang_slot(msg: MSG, lang_id: int) -> int:
    """Locate the array index corresponding to via.Language ID (e.g., 1 = English)."""
    for idx, lid in enumerate(msg.languages):
        if lid == lang_id:
            return idx
    raise ValueError(
        f"Language ID {lang_id} ({LANG_LIST.get(lang_id, 'Unknown')}) not present in MSG languages {msg.languages}."
    )


def build_synthetic_msg(
    *,
    version: int = 14,
    entries: list[dict[str, Any]],
    attribute_headers: list[dict[str, Any]] | None = None,
    languages: list[int] | None = None,
) -> bytes:
    """Create a valid synthetic RE Engine .msg binary for testing without commercial game assets."""
    if version not in VERSION_2_LANG_COUNT:
        raise ValueError(f"Unsupported synthetic .msg version: {version}")
    lang_count = VERSION_2_LANG_COUNT[version]
    langs = list(languages) if languages is not None else list(range(lang_count))
    attrs = list(attribute_headers) if attribute_headers is not None else []

    msg = MSG()
    msg.version = version
    msg.languages = langs
    msg.attributeHeaders = attrs
    msg.entrys = []

    for idx, item in enumerate(entries):
        e = Entry(version)
        guid_hex = item.get("guid") or uuid.uuid5(uuid.NAMESPACE_DNS, f"re-synthetic-{idx}-{item['name']}").hex
        name = item["name"]
        sound_id = int(item.get("sound_id", 0))
        lang_texts = [""] * len(langs)
        for lang_id, text in item.get("langs", {}).items():
            if lang_id in langs:
                lang_texts[langs.index(lang_id)] = text
        attr_values = list(item.get("attributes", []))
        if len(attr_values) < len(attrs):
            for ah in attrs[len(attr_values) :]:
                vt = ah["valueType"]
                attr_values.append("" if vt in (-1, 2) else (0 if vt == 0 else 0.0))
        name_hash = (
            mmh3.hash(key=name.encode("utf-16-le"), seed=0xFFFFFFFF, signed=False)
            if isVersionEntryByHash(version)
            else 0
        )
        e.buildEntry(
            guid=guid_hex,
            soundId=sound_id,
            name=name,
            attributeValues=attr_values,
            langs=lang_texts,
            hash=name_hash,
            index=idx,
        )
        msg.entrys.append(e)

    return msg.writeMSG()


def is_valid_msg_file(path: Path) -> bool:
    try:
        with win_path(path).open("rb") as f:
            head = f.read(16)
        peek_msg_header(head)
        return True
    except (OSError, ValueError):
        return False
