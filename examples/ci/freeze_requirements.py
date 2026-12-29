#!/usr/bin/env python3
"""Draft named requirements from a trusted clean, complete inventory or preflight."""
import sys

# The handoff reads reports, not assets, and leaves no Python bytecode.
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import stat

try:
    from compare_inventory import validate
    from compare_preflight import decode, load_index, load_inventory, read_regular, reparse
    from verify_inventory import validate_manifest
    from verify_preflight import MAX_MANIFEST_BYTES, MAX_REQUIREMENTS, MAX_ROOTS
except ImportError:
    print("Cannot draft requirements: keep the comparison and verification helpers beside this script",
          file=sys.stderr)
    sys.exit(2)

MAX_INDEX_BYTES = 1024 * 1024
MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_TOTAL_REPORT_BYTES = 64 * 1024 * 1024


def regular_size(path, maximum):
    """Check the exact leaf before using the shared trusted-report reader."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or reparse(info):
        raise ValueError("expected a regular input file, not a link or reparse point")
    if info.st_size > maximum:
        raise ValueError("input exceeds the fixed report size limit")
    return info.st_size


def draft(inventory):
    # Reuse the existing verifier's exact schema, never infer missing data.
    _, formats, assets = inventory
    if not 1 <= len(assets) <= MAX_REQUIREMENTS:
        raise ValueError("each source inventory must contain 1 to 20000 observed assets")
    manifest = {
        "schema_version": 1,
        "selected_formats": formats,
        "required_assets": [
            {"path": path, "format": asset["format"],
             "width": asset["width"], "height": asset["height"]}
            for path, asset in sorted(assets.items())
        ],
    }
    # Do not emit a draft that the existing named verifier would refuse.
    validate_manifest(manifest)
    return manifest


def from_inventory(path):
    data = decode(read_regular(path, regular_size(path, MAX_REPORT_BYTES)))
    inventory = validate(data)
    if data["issues"]:
        raise ValueError("a source inventory with findings cannot seed a clean baseline")
    return draft(inventory)


def from_preflight(directory):
    # Keep the runner's existing directory, root-ID, canonical leaf, byte
    # count, completeness and scanner status validation. The explicit size
    # checks assume trusted, quiescent local files, not a race-proof sandbox.
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or reparse(info):
        raise ValueError("expected an existing real preflight output directory")
    regular_size(directory / "results.json", MAX_INDEX_BYTES)
    index = load_index(directory, "source")
    if len(index) > MAX_ROOTS:
        raise ValueError("at most 64 indexed roots can seed a baseline")
    if any(row["exit_code"] != 0 for row in index.values()):
        raise ValueError("every source root must be clean (scanner exit 0)")
    sizes = [row["report_bytes"] for row in index.values()]
    if max(sizes) > MAX_REPORT_BYTES or sum(sizes) > MAX_TOTAL_REPORT_BYTES:
        raise ValueError("indexed source reports exceed the fixed size limits")
    rows = []
    count = 0
    for name, row in sorted(index.items()):
        manifest = draft(load_inventory(directory, name, row, "source"))
        count += len(manifest["required_assets"])
        if count > MAX_REQUIREMENTS:
            raise ValueError("at most 20000 named requirements are allowed across all roots")
        rows.append({"id": name, "selected_formats": manifest["selected_formats"],
                     "required_assets": manifest["required_assets"]})
    return {"schema_version": 1, "roots": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("inventory", "preflight"))
    parser.add_argument("source", type=Path, help="existing clean complete JSON report or preflight directory")
    args = parser.parse_args()
    try:
        manifest = from_inventory(args.source) if args.kind == "inventory" else from_preflight(args.source)
        # Same canonical field order and scalar text as the verifier accepts.
        # Share the multi-root verifier's 8 MiB ceiling for both draft modes.
        payload = bytearray()
        for chunk in json.JSONEncoder(indent=2, ensure_ascii=True).iterencode(manifest):
            # Count ASCII-escaped wire bytes, reserving the final LF. Keep
            # the complete result private until the size check succeeds.
            if len(payload) + len(chunk) >= MAX_MANIFEST_BYTES:
                raise ValueError("draft requirement manifest exceeds 8 MiB")
            payload.extend(chunk.encode("ascii"))
        payload.extend(b"\n")
    except OSError:
        print("Cannot draft requirements: could not read source data", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as error:
        print(f"Cannot draft requirements: {error}", file=sys.stderr)
        return 2

    # No output is emitted until every root passed all input and output-size
    # checks. As with the other helpers, an OS output failure can interrupt a
    # write; this does not make caller-managed shell redirection atomic.
    pending = memoryview(payload)
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if written is None or written <= 0:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write draft requirements", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
