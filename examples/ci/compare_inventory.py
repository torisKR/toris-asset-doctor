#!/usr/bin/env python3
"""Compare two complete, trusted Asset Doctor JSON inventories without opening assets."""
import argparse
import json
from pathlib import Path
import sys
import unicodedata


FIELDS = {"schema_version", "complete", "entries_seen", "assets", "issues"}
ASSET_FIELDS = {"path", "width", "height", "bytes"}
ISSUE_FIELDS = {"severity", "code", "path", "message"}
U64_MAX = (1 << 64) - 1
# Native metadata bounds, not texture budgets or full decoder guarantees.
BOUNDS = {
    "png": ((1 << 31) - 1, 33, U64_MAX),
    "jpeg": (65535, 15, U64_MAX),
    "webp": (16384, 26, (1 << 32) - 2),
}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def reject_constant(_):
    raise ValueError("non-finite JSON constant")


def integer(value, minimum, maximum):
    return type(value) is int and minimum <= value <= maximum


def string(value, nonempty=False):
    if not isinstance(value, str) or (nonempty and not value):
        return False
    try:
        value.encode("utf-8")  # The native report contains Unicode scalar text.
    except UnicodeError:
        return False
    return True


def inventory_path(value):
    # Treat the report path as a relative slash-separated label, never an OS
    # path. Keep distinct case and Unicode spellings exactly as supplied.
    if not string(value, nonempty=True) or "\\" in value:
        return False
    if any(part in ("", ".", "..") for part in value.split("/")):
        return False
    return not any(unicodedata.category(c) == "Cc" or c in "\u061c\u200e\u200f"
                   or "\u2028" <= c <= "\u202e" or "\u2066" <= c <= "\u206f" for c in value)


def validate(report):
    if not isinstance(report, dict) or type(report.get("schema_version")) is not int:
        raise ValueError("expected a versioned JSON report object")
    schema = report["schema_version"]
    if schema not in (1, 3, 4):
        raise ValueError("supported inventory schemas are 1, 3 and 4")
    if set(report) != (FIELDS | ({"selected_formats"} if schema == 4 else set())):
        raise ValueError("report fields do not match the selected schema")
    if report["complete"] is not True:
        raise ValueError("only complete reports can be compared")
    if schema == 1:
        formats = ["png"]
    elif schema == 3:
        formats = ["png", "jpeg"]
    else:
        formats = report["selected_formats"]
        if formats not in (["png", "webp"], ["png", "jpeg", "webp"]):
            raise ValueError("invalid schema 4 selected_formats")
    if (not integer(report["entries_seen"], 0, 20000)
            or not isinstance(report["assets"], list)
            or len(report["assets"]) > report["entries_seen"]
            or not isinstance(report["issues"], list)):
        raise ValueError("invalid entry count, assets or issues list")
    for number, issue in enumerate(report["issues"], 1):
        if (not isinstance(issue, dict) or set(issue) != ISSUE_FIELDS
                or issue["severity"] not in ("error", "warning")
                or not string(issue["code"], nonempty=True)
                or not string(issue["path"]) or not string(issue["message"])):
            raise ValueError(f"invalid issue record {number}")
    inventory = {}
    expected_fields = ASSET_FIELDS | ({"format"} if schema != 1 else set())
    for number, asset in enumerate(report["assets"], 1):
        if not isinstance(asset, dict) or set(asset) != expected_fields:
            raise ValueError(f"invalid asset record {number} fields")
        path = asset["path"]
        fmt = asset.get("format", "png")
        if not inventory_path(path) or path in inventory:
            raise ValueError(f"invalid or repeated asset path in record {number}")
        if fmt not in formats:
            raise ValueError(f"asset record {number} format is outside selected scope")
        edge_max, byte_min, byte_max = BOUNDS[fmt]
        if (not integer(asset["width"], 1, edge_max)
                or not integer(asset["height"], 1, edge_max)
                or not integer(asset["bytes"], byte_min, byte_max)):
            raise ValueError(f"invalid asset record {number} dimensions or file bytes")
        inventory[path] = {"format": fmt, "width": asset["width"], "height": asset["height"], "bytes": asset["bytes"]}
    return schema, formats, inventory


def read_report(path, name):
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except OSError as error:
        raise ValueError(f"could not read {name} report") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"{name} report is not valid UTF-8 JSON") from error
    try:
        return validate(data)
    except ValueError as error:
        raise ValueError(f"{name} report: {error}") from error


def totals(inventory):
    return {"asset_count": len(inventory),
            "file_bytes": sum(asset["bytes"] for asset in inventory.values()),
            "encoded_pixels": sum(asset["width"] * asset["height"] for asset in inventory.values())}


def compare(before, after):
    schema, formats, old = before
    if (schema, formats) != after[:2]:
        raise ValueError("reports must have the same schema and selected formats")
    new = after[2]
    old_totals, new_totals = totals(old), totals(new)
    shared = old.keys() & new.keys()
    changed = [{"path": path, "before": old[path], "after": new[path]}
               for path in sorted(shared) if old[path] != new[path]]
    return {
        "comparison_schema_version": 1,
        "source_schema_version": schema,
        "selected_formats": formats,
        "before": old_totals,
        "after": new_totals,
        "delta": {key: new_totals[key] - old_totals[key] for key in old_totals},
        "added": [{"path": path, **new[path]} for path in sorted(new.keys() - old.keys())],
        "removed": [{"path": path, **old[path]} for path in sorted(old.keys() - new.keys())],
        "metadata_changed": changed,
        "unchanged_count": len(shared) - len(changed),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="complete --json report for the earlier inventory")
    parser.add_argument("after", type=Path, help="complete --json report for the later inventory")
    args = parser.parse_args()
    try:
        result = compare(read_report(args.before, "before"), read_report(args.after, "after"))
    except ValueError as error:
        print(f"Cannot compare inventories: {error}", file=sys.stderr)
        return 2
    # Validate and compare everything before emitting any stdout. JSON escapes
    # non-ASCII text; binary stdout keeps the wire format deterministic.
    payload = (json.dumps(result, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    try:
        # Write directly to the raw binary stream; if a pipe fails there are
        # no buffered bytes left for Python's shutdown flush to retry.
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        pending = memoryview(payload)
        while pending:
            written = stream.write(pending)
            if not written:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write inventory comparison", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
