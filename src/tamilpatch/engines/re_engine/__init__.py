"""RE Engine localization backend package."""
from __future__ import annotations

from tamilpatch.engines.re_engine.adapter import REEngineAdapter
from tamilpatch.engines.re_engine.codec import (
    build_synthetic_msg,
    peek_msg_header,
    read_msg_bytes,
    read_msg_file,
    write_msg_bytes,
)

__all__ = [
    "REEngineAdapter",
    "build_synthetic_msg",
    "peek_msg_header",
    "read_msg_bytes",
    "read_msg_file",
    "write_msg_bytes",
]
