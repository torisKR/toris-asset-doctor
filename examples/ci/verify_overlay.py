#!/usr/bin/env python3
"""Review exact relative asset-key collisions between explicitly selected roots."""
import sys

# Read trusted existing reports and suppress bytecode writes before imports.
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import stat

try:
    from compare_preflight import load_index, load_inventory, reparse
    from freeze_requirements import (MAX_INDEX_BYTES, MAX_REPORT_BYTES,
                                     MAX_TOTAL_REPORT_BYTES, regular_size)
    from verify_preflight import MAX_ROOTS
except ImportError:
    print("Cannot verify overlay: keep the existing preflight and requirement helpers beside this script",
          file=sys.stderr)
    sys.exit(2)

MAX_SELECTED_RECORDS = 20000
MAX_OUTPUT_BYTES = 8 * 1024 * 1024


def verify_overlay(directory, root_ids):
    # Root IDs express a project-specific same-namespace decision; no root
    # is inferred to overlap merely because its assets have the same names.
    if not 2 <= len(root_ids) <= MAX_ROOTS or len(set(root_ids)) != len(root_ids):
        raise ValueError("select 2 to 64 distinct exact root IDs")
    selected = set(root_ids)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or reparse(info):
        raise ValueError("expected an existing real preflight output directory")
    regular_size(directory / "results.json", MAX_INDEX_BYTES)
    index = load_index(directory, "source")
    if len(index) > MAX_ROOTS:
        raise ValueError("at most 64 indexed roots can be checked")
    if not selected <= index.keys():
        raise ValueError("selected root IDs must exactly match IDs in the preflight index")
    sizes = [row["report_bytes"] for row in index.values()]
    if max(sizes) > MAX_REPORT_BYTES or sum(sizes) > MAX_TOTAL_REPORT_BYTES:
        raise ValueError("indexed source reports exceed the fixed size limits")

    rows = []
    keys = {}
    count = 0
    for name, row in sorted(index.items()):
        # Even unselected roots must be valid complete JSON reports. The
        # reviewed validator never opens original root labels or assets.
        _, formats, assets = load_inventory(directory, name, row, "source")
        if name not in selected:
            continue
        count += len(assets)
        if count > MAX_SELECTED_RECORDS:
            raise ValueError("at most 20000 observed selected records can be checked")
        rows.append({"id": name, "scanner_exit_code": row["exit_code"],
                     "selected_formats": formats, "observed_asset_count": len(assets)})
        for path in assets:
            # Validated per-root inventory keys are unique. Preserve the
            # exact Unicode spelling, full slash-separated path and case.
            keys.setdefault(path, []).append(name)

    collisions = [{"path": path, "roots": ids}
                  for path, ids in sorted(keys.items()) if len(ids) > 1]
    return {
        "overlay_verification_schema_version": 1,
        "preflight_exit_code": max(row["exit_code"] for row in index.values()),
        "indexed_root_count": len(index),
        "selected_root_count": len(selected),
        "selected_asset_count": count,
        "distinct_relative_key_count": len(keys),
        "collision_count": len(collisions),
        "conflicting_record_count": sum(len(row["roots"]) for row in collisions),
        "selected_roots": rows,
        "unselected_root_ids": sorted(index.keys() - selected),
        "collisions": collisions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="existing complete all-JSON preflight output directory")
    parser.add_argument("--root", action="append", required=True, metavar="ID",
                        help="exact root ID in the explicitly shared namespace (repeat at least twice)")
    args = parser.parse_args()
    try:
        result = verify_overlay(args.reports, args.root)
        payload = bytearray()
        for chunk in json.JSONEncoder(indent=2, ensure_ascii=True).iterencode(result):
            # All characters are ASCII on the wire; reserve the final LF.
            # Never publish a valid-looking prefix of a rejected report.
            if len(payload) + len(chunk) >= MAX_OUTPUT_BYTES:
                raise ValueError("overlay result exceeds 8 MiB")
            payload.extend(chunk.encode("ascii"))
        payload.extend(b"\n")
    except OSError:
        print("Cannot verify overlay: could not read source data", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as error:
        print(f"Cannot verify overlay: {error}", file=sys.stderr)
        return 2

    pending = memoryview(payload)
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if written is None or written <= 0:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write overlay verification", file=sys.stderr)
        return 2
    return int(bool(result["collision_count"]))


if __name__ == "__main__":
    sys.exit(main())
