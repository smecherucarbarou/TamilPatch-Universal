"""Zstandard compatibility shim: uses Python 3.14 compression.zstd or pip zstandard."""
from __future__ import annotations

try:
    from compression.zstd import (  # type: ignore[import-not-found]
        DecompressionParameter,
        ZstdDecompressor,
        compress,
        decompress,
    )
except ImportError:
    import zstandard as _zstd

    class DecompressionParameter:  # type: ignore[no-redef]
        window_log_max = "window_log_max"

    class ZstdDecompressor:  # type: ignore[no-redef]
        """Minimal compatibility wrapper matching Python 3.14 compression.zstd.ZstdDecompressor."""

        def __init__(self, options: dict | None = None):
            max_win = 0
            if options and DecompressionParameter.window_log_max in options:
                max_win = 1 << int(options[DecompressionParameter.window_log_max])
            self._dctx = (
                _zstd.ZstdDecompressor(max_window_size=max_win)
                if max_win
                else _zstd.ZstdDecompressor()
            )
            self.eof = False
            self.unused_data = b""

        def decompress(self, data: bytes, max_length: int = -1) -> bytes:
            obj = self._dctx.decompressobj()
            out = obj.decompress(data)
            self.eof = bool(obj.eof)
            self.unused_data = bytes(obj.unused_data)
            if max_length >= 0 and len(out) > max_length:
                return out[:max_length]
            return out

    def compress(data: bytes) -> bytes:  # type: ignore[no-redef]
        return _zstd.ZstdCompressor().compress(data)

    def decompress(data: bytes) -> bytes:  # type: ignore[no-redef]
        dctx = _zstd.ZstdDecompressor()
        try:
            return dctx.decompress(data)
        except _zstd.ZstdError:
            with dctx.stream_reader(data) as reader:
                return reader.read()
