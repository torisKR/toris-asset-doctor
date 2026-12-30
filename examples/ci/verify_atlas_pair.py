#!/usr/bin/env python3
"""Check one explicit PNG + single-page TexturePacker JSON Hash pair offline."""

import argparse
import json
import os
from pathlib import Path
import stat
import sys
import unicodedata


PNG_HEADER_BYTES = 33
MAX_EDGE = 2147483647
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_FRAMES = 10000
MAX_FRAME_NAME_BYTES = 256
MAX_META_TEXT_BYTES = 1024
MAX_LEAF_BYTES = 255
SCOPE = "single_png_unrotated_unit_scale_json_hash_rectangle_metadata"
META_REQUIRED = {"image", "size", "scale"}
META_OPTIONAL = {"app", "version", "format", "smartupdate"}
FRAME_KEYS = {"frame", "rotated", "trimmed", "spriteSourceSize", "sourceSize"}
RECT_KEYS = {"x", "y", "w", "h"}
SIZE_KEYS = {"w", "h"}
DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


class PairError(ValueError):
    """Fixed diagnostics only: never include caller paths or descriptor text."""


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise PairError("Invalid arguments. See --help.")


def scalar_text(value, maximum):
    if type(value) is not str or not value:
        return False
    try:
        if len(value.encode("utf-8")) > maximum:
            return False
    except UnicodeError:
        return False
    return not any(unicodedata.category(c) == "Cc" or c in "\u061c\u200e\u200f"
                   or "\u2028" <= c <= "\u202e" or "\u2066" <= c <= "\u206f"
                   for c in value)


def portable_leaf(value, suffix):
    # A declared image name is a literal label, not an OS path or URL.
    if not scalar_text(value, MAX_LEAF_BYTES):
        return False
    if (any(c in '<>:"/\\|?*#' for c in value)
            or value.startswith(" ") or value.endswith((" ", "."))
            or not value.lower().endswith(suffix)
            or len(value) <= len(suffix)):
        return False
    return value.split(".", 1)[0].rstrip(" ").upper() not in DEVICES


def reparse(info):
    flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(info, "st_file_attributes", 0) & flag)


def ordinary(info):
    return stat.S_ISREG(info.st_mode) and not reparse(info)


def same_snapshot(a, b):
    return ((a.st_dev, a.st_ino, a.st_size, a.st_mtime_ns)
            == (b.st_dev, b.st_ino, b.st_size, b.st_mtime_ns))


def read_explicit(path, *, prefix_only):
    # The caller selects two ordinary local input leaves. Trust their parents
    # to be stationary and local. Do not discover files or follow meta.image;
    # leaf checks and descriptor verification are not a concurrent-path sandbox.
    fd = None
    try:
        before = path.lstat()
        if not ordinary(before):
            raise PairError("Expected ordinary input files, not links, special files or reparse points.")
        if prefix_only and before.st_size < PNG_HEADER_BYTES:
            raise PairError("PNG header is incomplete.")
        if not prefix_only and before.st_size > MAX_JSON_BYTES:
            raise PairError("Atlas JSON exceeds the fixed byte limit.")
        flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0)
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            fd = None
            opened = os.fstat(stream.fileno())
            if not ordinary(opened) or not same_snapshot(before, opened):
                raise PairError("Input changed while opening.")
            if prefix_only:
                raw = stream.read(PNG_HEADER_BYTES)
                if len(raw) != PNG_HEADER_BYTES:
                    raise PairError("PNG header is incomplete.")
            else:
                raw = stream.read(MAX_JSON_BYTES + 1)
                if len(raw) > MAX_JSON_BYTES:
                    raise PairError("Atlas JSON exceeds the fixed byte limit.")
                if len(raw) != opened.st_size:
                    raise PairError("Input changed while reading.")
            if not same_snapshot(opened, os.fstat(stream.fileno())):
                raise PairError("Input changed while reading.")
        return raw
    except PairError:
        raise
    except (OSError, ValueError):
        raise PairError("Could not read the two explicit ordinary input files.") from None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def integer(value, minimum, maximum=MAX_EDGE):
    return type(value) is int and minimum <= value <= maximum


def png_dimensions(raw):
    # Mirror the scanner's syntactic first-33-byte IHDR contract. The CRC,
    # pixel data and all other chunks are deliberately not examined.
    if (len(raw) != PNG_HEADER_BYTES or raw[:8] != b"\x89PNG\r\n\x1a\n"
            or raw[8:16] != b"\x00\x00\x00\x0dIHDR"):
        raise PairError("Invalid PNG signature or IHDR header.")
    width, height = int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
    if not integer(width, 1) or not integer(height, 1):
        raise PairError("Invalid PNG header dimensions.")
    depth, color, compression, filtering, interlace = raw[24:29]
    allowed = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
               4: (8, 16), 6: (8, 16)}
    if (depth not in allowed.get(color, ()) or compression != 0
            or filtering != 0 or interlace not in (0, 1)):
        raise PairError("Invalid PNG IHDR encoding fields.")
    return width, height


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PairError("Atlas JSON contains a duplicate object member.")
        result[key] = value
    return result


def parse_integer(token):
    # All numeric fields in this subset are nonnegative bounded integers.
    if token.startswith("-") or len(token) > 10:
        raise PairError("Atlas JSON integer exceeds the supported bounds.")
    value = int(token)
    if value > MAX_EDGE:
        raise PairError("Atlas JSON integer exceeds the supported bounds.")
    return value


def reject_number(_token):
    raise PairError("Atlas JSON requires integer coordinates and the supported unit scale.")


def decode_json(raw):
    try:
        return json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=unique_object,
                          parse_int=parse_integer, parse_float=reject_number,
                          parse_constant=reject_number)
    except PairError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise PairError("Atlas JSON is not valid bounded UTF-8 JSON.") from None


def size(value):
    if (type(value) is not dict or set(value) != SIZE_KEYS
            or not integer(value["w"], 1) or not integer(value["h"], 1)):
        raise PairError("Atlas JSON has an invalid size object.")
    return value["w"], value["h"]


def rectangle(value):
    if (type(value) is not dict or set(value) != RECT_KEYS
            or not integer(value["x"], 0) or not integer(value["y"], 0)
            or not integer(value["w"], 1) or not integer(value["h"], 1)):
        raise PairError("Atlas JSON has an invalid rectangle object.")
    return value["x"], value["y"], value["w"], value["h"]


def validate(data):
    # Validate the entire supported shape before constructing a report.
    if (type(data) is not dict or set(data) != {"frames", "meta"}
            or type(data["frames"]) is not dict or type(data["meta"]) is not dict):
        raise PairError("Unsupported atlas shape; expected single-page TexturePacker JSON Hash.")
    frames, meta = data["frames"], data["meta"]
    if not 1 <= len(frames) <= MAX_FRAMES:
        raise PairError("Atlas frame count is outside the supported bounds.")
    if not META_REQUIRED <= set(meta) <= META_REQUIRED | META_OPTIONAL:
        raise PairError("Unsupported or missing atlas metadata fields.")
    for key in META_OPTIONAL & set(meta):
        if not scalar_text(meta[key], MAX_META_TEXT_BYTES):
            raise PairError("Atlas metadata text is invalid or too long.")
    if not portable_leaf(meta["image"], ".png"):
        raise PairError("Atlas image label must be a portable literal PNG basename.")
    scale = meta["scale"]
    if not (type(scale) is int and scale == 1 or type(scale) is str and scale == "1"):
        raise PairError("Unsupported atlas scale; expected unit scale.")
    declared_size = size(meta["size"])
    rectangles = []
    for name, frame in frames.items():
        if not scalar_text(name, MAX_FRAME_NAME_BYTES):
            raise PairError("Atlas frame name is invalid or too long.")
        if type(frame) is not dict or set(frame) != FRAME_KEYS:
            raise PairError("Unsupported or missing frame metadata fields.")
        if frame["rotated"] is not False:
            raise PairError("Unsupported rotated frame or rotation marker.")
        if type(frame["trimmed"]) is not bool:
            raise PairError("Invalid frame trim marker.")
        # Structural checks only. These fields do not prove trimmed-source
        # placement, image content or compatibility with an engine.
        size(frame["sourceSize"])
        rectangle(frame["spriteSourceSize"])
        rectangles.append(rectangle(frame["frame"]))
    return meta["image"], declared_size, rectangles


def report_for(png_path, atlas_path):
    if not portable_leaf(png_path.name, ".png") or not portable_leaf(atlas_path.name, ".json"):
        raise PairError("Select explicit PNG and JSON files with portable literal basenames.")
    width, height = png_dimensions(read_explicit(png_path, prefix_only=True))
    image, (declared_width, declared_height), rectangles = validate(
        decode_json(read_explicit(atlas_path, prefix_only=False)))
    findings = []
    if image != png_path.name:
        findings.append({"code": "ATLAS_IMAGE_NAME_MISMATCH"})
    if (declared_width, declared_height) != (width, height):
        findings.append({"code": "ATLAS_SIZE_MISMATCH"})
    # TexturePacker can alias identical sprites to the same rectangle. Do not
    # infer overlap, trim semantics, clipping, content identity or packing.
    for ordinal, (x, y, w, h) in enumerate(rectangles, 1):
        right, bottom = x + w, y + h
        if right > width or bottom > height:
            findings.append({"code": "ATLAS_FRAME_OUT_OF_BOUNDS", "frame_ordinal": ordinal,
                             "right": right, "bottom": bottom})
    report = {
        "schema_version": 1,
        "scope": SCOPE,
        "status": "findings" if findings else "clean",
        "png": {"width": width, "height": height},
        "declared_size": {"width": declared_width, "height": declared_height},
        "frame_count": len(rectangles),
        "finding_count": len(findings),
        "findings": findings,
    }
    return report


def write_bytes(stream, data):
    # Handle broken stdout/stderr without echoing a path or retrying a
    # buffered write at interpreter shutdown.
    target = getattr(stream.buffer, "raw", stream.buffer)
    remaining = memoryview(data)
    while remaining:
        written = target.write(remaining)
        if not written:
            raise OSError("incomplete output")
        remaining = remaining[written:]
    target.flush()


def diagnostic(message):
    try:
        write_bytes(sys.stderr, (message + "\n").encode("ascii"))
    except (OSError, ValueError):
        pass


def main(argv=None):
    parser = Parser(prog="verify_atlas_pair.py",
                    description="Check one explicit PNG and unrotated unit-scale TexturePacker JSON Hash pair.",
                    allow_abbrev=False)
    parser.add_argument("png", type=Path, help="Existing explicit PNG image")
    parser.add_argument("atlas", type=Path, help="Existing explicit JSON Hash descriptor")
    try:
        args = parser.parse_args(argv)
        report = report_for(args.png, args.atlas)
        payload = (json.dumps(report, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
        if len(payload) > MAX_OUTPUT_BYTES:
            raise PairError("Atlas report exceeds the fixed output limit.")
    except PairError as error:
        diagnostic(str(error))
        return 2
    except (OSError, ValueError, RecursionError, UnicodeError):
        diagnostic("Could not read or validate the explicit atlas pair.")
        return 2
    try:
        write_bytes(sys.stdout, payload)
    except (OSError, ValueError):
        diagnostic("Could not write the atlas report.")
        return 2
    return int(bool(report["findings"]))


if __name__ == "__main__":
    sys.exit(main())
