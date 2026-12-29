#!/usr/bin/env python3
"""Compare two trusted complete multi-root preflight output directories."""
import sys

# This read-only example must not create __pycache__ in the caller's checkout.
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path
import re
import stat

try:
    from compare_inventory import compare, reject_constant, string, unique_object, validate
except ImportError:
    print("Cannot compare preflight outputs: keep compare_inventory.py beside this script", file=sys.stderr)
    sys.exit(2)


INDEX_FIELDS = {"schema_version", "exit_code", "roots"}
ROOT_FIELDS = {"id", "root", "report_format", "exit_code", "scanner_exit_code",
               "report", "report_bytes", "json_matches_status"}
TOTAL_FIELDS = ("asset_count", "file_bytes", "encoded_pixels")


def reparse(info):
    return bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def read_regular(path, expected_bytes=None):
    # Only the exact index and canonical per-ID report leaves are opened.
    # Trust the supplied directory to be local and quiescent; this is not
    # a sandbox against concurrent replacement of directory entries.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or reparse(info):
        raise ValueError("expected a regular report file, not a link or reparse point")
    if expected_bytes is not None and info.st_size != expected_bytes:
        raise ValueError("indexed report byte count does not match the file")
    raw = path.read_bytes()
    if expected_bytes is not None and len(raw) != expected_bytes:
        raise ValueError("indexed report byte count does not match the file")
    return raw


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)


def complete_code(value):
    return type(value) is int and value in (0, 1)


def load_index(directory, label, *, allow_incomplete=False):
    # Only the observed-subset summary opts into status 2 with canonical,
    # successfully checked JSON. Existing consumers stay complete-only.
    def accepted_code(value):
        return complete_code(value) or (allow_incomplete and type(value) is int and value == 2)

    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or reparse(info):
            raise ValueError("expected an existing real preflight output directory")
        index = decode(read_regular(directory / "results.json"))
        if (not isinstance(index, dict) or set(index) != INDEX_FIELDS
                or type(index["schema_version"]) is not int or index["schema_version"] != 1
                or not accepted_code(index["exit_code"])
                or not isinstance(index["roots"], list) or not index["roots"]):
            raise ValueError("expected a schema 1 results.json index with canonical JSON reports"
                             if allow_incomplete else "expected a complete schema 1 results.json index")
        roots = {}
        folded = set()
        for number, row in enumerate(index["roots"], 1):
            if not isinstance(row, dict) or set(row) != ROOT_FIELDS:
                raise ValueError(f"invalid root entry {number} fields")
            name = row["id"]
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name)
                    or name.lower() in folded):
                raise ValueError(f"invalid or repeated root ID in entry {number}")
            folded.add(name.lower())
            if (not string(row["root"], nonempty=True)
                    or any(ord(c) < 32 for c in row["root"]) or row["report_format"] != "json"
                    or not accepted_code(row["exit_code"]) or not accepted_code(row["scanner_exit_code"])
                    or row["exit_code"] != row["scanner_exit_code"]
                    or row["report"] != f"root-{name}.json"
                    or type(row["report_bytes"]) is not int or row["report_bytes"] <= 0
                    or row["json_matches_status"] is not True):
                raise ValueError(f"root {name} must index a checked canonical JSON report"
                                 if allow_incomplete else f"root {name} must index a complete canonical JSON report")
            roots[name] = row
        if max(row["exit_code"] for row in roots.values()) != index["exit_code"]:
            raise ValueError("overall exit code does not match indexed root results")
        return roots
    except OSError as error:
        raise ValueError(f"could not read {label} results.json") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{label} index: {error}") from error


def load_inventory(directory, name, index_row, label):
    try:
        # Do not use root path labels or arbitrary paths from the index.
        report = decode(read_regular(directory / f"root-{name}.json", index_row["report_bytes"]))
        inventory = validate(report)
        # The single-report validator already requires complete reports and
        # valid issue structure; status 1 means at least one observed finding.
        if index_row["exit_code"] != int(bool(report["issues"])):
            raise ValueError("indexed exit code contradicts report findings")
        return inventory
    except OSError as error:
        raise ValueError(f"could not read {label} root {name} report") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{label} root {name}: {error}") from error


def compare_directories(before, after):
    old, new = load_index(before, "before"), load_index(after, "after")
    if old.keys() != new.keys():
        raise ValueError("preflight indexes must have identical root IDs")
    rows = []
    for name in sorted(old):
        first = load_inventory(before, name, old[name], "before")
        second = load_inventory(after, name, new[name], "after")
        try:
            result = compare(first, second)
        except ValueError as error:
            raise ValueError(f"root {name}: {error}") from error
        rows.append({"id": name, "comparison": result})
    before_totals = {key: sum(row["comparison"]["before"][key] for row in rows) for key in TOTAL_FIELDS}
    after_totals = {key: sum(row["comparison"]["after"][key] for row in rows) for key in TOTAL_FIELDS}
    return {"preflight_comparison_schema_version": 1, "root_count": len(rows), "before": before_totals,
            "after": after_totals, "delta": {key: after_totals[key] - before_totals[key] for key in TOTAL_FIELDS},
            "roots": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="existing earlier preflight output directory")
    parser.add_argument("after", type=Path, help="existing later preflight output directory")
    args = parser.parse_args()
    try:
        result = compare_directories(args.before, args.after)
    except ValueError as error:
        print(f"Cannot compare preflight outputs: {error}", file=sys.stderr)
        return 2
    # The full comparison is validated before stdout; direct binary writes
    # avoid any buffered shutdown retry if the output pipe fails.
    pending = memoryview((json.dumps(result, indent=2, ensure_ascii=True) + "\n").encode("ascii"))
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if not written:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write preflight comparison", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
