#!/usr/bin/env python3
"""Verify explicit named asset requirements across one complete preflight run."""
import sys

# This read-only example shares the reviewed report and requirement validators
# and does not leave Python bytecode in the caller's project.
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import re
import stat

try:
    from compare_preflight import decode, load_index, load_inventory, read_regular, reparse
    from verify_inventory import validate_manifest, verify
except ImportError:
    print("Cannot verify preflight: keep compare_inventory.py, compare_preflight.py and verify_inventory.py beside this script",
          file=sys.stderr)
    sys.exit(2)


MAX_ROOTS = 64
MAX_REQUIREMENTS = 20000
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
FIELDS = {"schema_version", "roots"}
ROOT_FIELDS = {"id", "selected_formats", "required_assets"}


def read_requirements(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or reparse(info):
            raise ValueError("expected a regular requirement manifest, not a link or reparse point")
        if info.st_size > MAX_MANIFEST_BYTES:
            raise ValueError("requirement manifest exceeds 8 MiB")
        data = decode(read_regular(path, info.st_size))
    except OSError as error:
        raise ValueError("could not read requirement manifest") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"requirement manifest: {error}") from error

    if (not isinstance(data, dict) or set(data) != FIELDS
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["roots"], list) or not 1 <= len(data["roots"]) <= MAX_ROOTS):
        raise ValueError("expected a schema 1 requirement manifest with 1 to 64 roots")
    requirements = {}
    folded = set()
    total = 0
    for number, row in enumerate(data["roots"], 1):
        if not isinstance(row, dict) or set(row) != ROOT_FIELDS:
            raise ValueError(f"invalid requirement root entry {number} fields")
        name = row["id"]
        if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name)
                or name.lower() in folded):
            raise ValueError(f"invalid or repeated root ID in requirement entry {number}")
        folded.add(name.lower())
        try:
            manifest = validate_manifest({"schema_version": 1, "selected_formats": row["selected_formats"],
                                          "required_assets": row["required_assets"]})
        except ValueError as error:
            raise ValueError(f"root {name} requirement manifest: {error}") from error
        total += len(manifest[1])
        if total > MAX_REQUIREMENTS:
            raise ValueError("at most 20000 named requirements are allowed across all roots")
        requirements[name] = manifest
    return requirements


def verify_directory(directory, manifest_path):
    requirements = read_requirements(manifest_path)
    index = load_index(directory, "selected")
    if len(index) > MAX_ROOTS:
        raise ValueError("at most 64 indexed roots can be verified by this example")
    if not requirements.keys() <= index.keys():
        raise ValueError("requirement root IDs must exactly match IDs in the preflight index")

    rows = []
    required = matched = missing = mismatches = 0
    for name in sorted(index):
        # Even roots without named requirements must be valid and complete.
        # Read only the fixed canonical reports; root path labels are never
        # followed, and asset path labels are never opened as files.
        inventory = load_inventory(directory, name, index[name], "selected")
        result = None
        if name in requirements:
            try:
                result = verify(inventory, requirements[name])
            except ValueError as error:
                raise ValueError(f"root {name}: {error}") from error
            required += result["required_asset_count"]
            matched += result["matched_count"]
            missing += len(result["missing"])
            mismatches += len(result["metadata_mismatches"])
        rows.append({"id": name, "scanner_exit_code": index[name]["exit_code"], "verification": result})

    return {"preflight_verification_schema_version": 1,
            "preflight_exit_code": max(row["exit_code"] for row in index.values()),
            "root_count": len(index), "checked_root_count": len(requirements),
            "unchecked_root_ids": sorted(index.keys() - requirements.keys()),
            "required_asset_count": required, "matched_count": matched,
            "missing_count": missing, "metadata_mismatch_count": mismatches, "roots": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="existing complete JSON preflight output directory")
    parser.add_argument("manifest", type=Path, help="versioned named requirements by logical root ID")
    args = parser.parse_args()
    try:
        result = verify_directory(args.reports, args.manifest)
    except ValueError as error:
        print(f"Cannot verify preflight: {error}", file=sys.stderr)
        return 2

    # All input validation finishes before stdout; keep valid findings
    # deterministic and avoid a buffered shutdown retry on output failure.
    pending = memoryview((json.dumps(result, indent=2, ensure_ascii=True) + "\n").encode("ascii"))
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if written is None or written <= 0:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write preflight verification", file=sys.stderr)
        return 2
    return int(bool(result["missing_count"] or result["metadata_mismatch_count"]))


if __name__ == "__main__":
    sys.exit(main())
