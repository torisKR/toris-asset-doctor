"""Regenerate the optional byte-duplicate demo from the project's original gem PNG."""
from pathlib import Path
import struct
import zlib


def tagged_png(original, note):
    data = b"Comment\0" + note
    kind = b"tEXt"
    chunk = (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )
    # The original synthetic PNG has an 8-byte signature followed by a
    # 25-byte IHDR chunk. Insert ancillary text immediately after IHDR.
    assert original[:8] == b"\x89PNG\r\n\x1a\n"
    assert original[8:16] == b"\x00\x00\x00\x0dIHDR"
    return original[:33] + chunk + original[33:]


if __name__ == "__main__":
    examples = Path(__file__).resolve().parent
    original = (examples / "demo" / "clean" / "gem.png").read_bytes()
    shared = tagged_png(original, b"export A")
    other = tagged_png(original, b"export B")
    assert len(shared) == len(other) and shared != other
    files = {
        "inventory/gem.png": shared,
        "shop/gem.png": shared,
        "shop/gem_with_note.png": other,
    }
    for name, contents in files.items():
        path = examples / "duplicates" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
