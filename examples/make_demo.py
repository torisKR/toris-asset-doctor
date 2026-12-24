"""Regenerate the synthetic, MIT-licensed demo PNGs (Python 3 standard library)."""
from pathlib import Path
import struct
import zlib


def chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def write_png(path, width, height, pixel):
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter type None
        for x in range(width):
            raw.extend(pixel(x, y))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, level=9))
        + chunk(b"IEND", b"")
    )


NAVY = (20, 43, 55, 255)
TEAL = (131, 229, 213, 255)
GOLD = (251, 209, 140, 255)
TRANSPARENT = (0, 0, 0, 0)


def gem(x, y):
    if abs(x - 7.5) + abs(y - 7.5) > 7:
        return TRANSPARENT
    if x < 6 and y < 8:
        return GOLD
    return TEAL if x + y < 19 else NAVY


def tile(x, y):
    if x in (0, 31) or y in (0, 31):
        return NAVY
    return TEAL if (x // 8 + y // 8) % 2 == 0 else GOLD


def stripe(x, y):
    if y in (0, 7):
        return NAVY
    return TEAL if (x // 16) % 2 == 0 else GOLD


if __name__ == "__main__":
    base = Path(__file__).resolve().parent / "demo"
    write_png(base / "clean" / "gem.png", 16, 16, gem)
    write_png(base / "clean" / "tile.png", 32, 32, tile)
    write_png(base / "oversized" / "banner.png", 4097, 8, stripe)
