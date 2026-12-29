#!/usr/bin/env python3
"""Summarize observed metadata and finding codes from a trusted JSON preflight."""
import sys

# Suppress bytecode writes before loading adjacent trusted report readers.
sys.dont_write_bytecode = True

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import stat

try:
    from compare_inventory import validate
    from compare_preflight import decode, load_index, read_regular, reparse
    from freeze_requirements import (MAX_INDEX_BYTES, MAX_REPORT_BYTES,
                                     MAX_TOTAL_REPORT_BYTES, regular_size)
    from verify_preflight import MAX_ROOTS
except ImportError:
    print("Cannot summarize preflight: keep the existing comparison and requirement helpers beside this script",
          file=sys.stderr)
    sys.exit(2)

FORMATS = ("png", "jpeg", "webp")
METRICS = ("asset_count", "file_bytes", "encoded_pixels")
MAX_CODE_GROUPS = 4096
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
# Current Rust Scanner::incomplete() emits one of these error markers.
# CLI failed_report() uses SCAN_FAILED for an unscannable requested root.
INCOMPLETE_CODES = {
    "IO_ERROR", "JPEG_HEADER_LIMIT", "WEBP_HEADER_LIMIT", "SCAN_ENTRY_LIMIT",
    "PATH_UNSUPPORTED", "SCAN_DEPTH_LIMIT",
}


def zero():
    return dict.fromkeys(METRICS, 0)


def add(total, other):
    for key in METRICS:
        total[key] += other[key]


def format_rows(by_format):
    return [{"format": fmt, **by_format[fmt]} for fmt in FORMATS if fmt in by_format]


def findings(counts):
    return {"error_count": sum(n for (severity, _), n in counts.items() if severity == "error"),
            "warning_count": sum(n for (severity, _), n in counts.items() if severity == "warning"),
            "by_code": [{"severity": severity, "code": code, "count": count}
                        for (severity, code), count in sorted(counts.items())]}


def summarize(directory):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or reparse(info):
        raise ValueError("expected an existing real preflight output directory")
    regular_size(directory / "results.json", MAX_INDEX_BYTES)
    index = load_index(directory, "source", allow_incomplete=True)
    if len(index) > MAX_ROOTS:
        raise ValueError("at most 64 indexed roots can be summarized")
    sizes = [row["report_bytes"] for row in index.values()]
    if max(sizes) > MAX_REPORT_BYTES or sum(sizes) > MAX_TOTAL_REPORT_BYTES:
        raise ValueError("indexed source reports exceed the fixed size limits")

    rows = []
    total = zero()
    formats_total = {}
    counts_total = Counter()
    for name, index_row in sorted(index.items()):
        # The opt-in reader preserves the original completeness marker.
        # Only canonical report leaves are read, never any root/asset label.
        data = decode(read_regular(directory / f"root-{name}.json", index_row["report_bytes"]))
        schema, formats, assets = validate(data, allow_incomplete=True)
        status = int(bool(data["issues"])) if data["complete"] else 2
        if status != index_row["exit_code"]:
            raise ValueError(f"root {name}: indexed exit code contradicts report completeness or findings")

        by_format = {fmt: zero() for fmt in formats}
        observed = zero()
        for asset in assets.values():
            bucket = by_format[asset["format"]]
            bucket["asset_count"] += 1
            bucket["file_bytes"] += asset["bytes"]
            bucket["encoded_pixels"] += asset["width"] * asset["height"]
        for fmt, bucket in by_format.items():
            add(observed, bucket)
            add(formats_total.setdefault(fmt, zero()), bucket)
        add(total, observed)

        counts = Counter()
        incomplete_marker = False
        for issue in data["issues"]:
            # A bounded scanner-code label only, not arbitrary diagnostic
            # text. Never export original issue paths/messages.
            code = issue["code"]
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code):
                raise ValueError(f"root {name}: invalid finding code label")
            if code == "SCAN_FAILED":
                raise ValueError(f"root {name}: fatal scanner report has no valid observed summary")
            if code in INCOMPLETE_CODES:
                if data["complete"] or issue["severity"] != "error":
                    raise ValueError(f"root {name}: incomplete marker contradicts report status")
                incomplete_marker = True
            key = (issue["severity"], code)
            counts[key] += 1
            counts_total[key] += 1
            if len(counts_total) > MAX_CODE_GROUPS:
                raise ValueError("at most 4096 distinct severity/code groups can be summarized")
        if not data["complete"] and not incomplete_marker:
            raise ValueError(f"root {name}: incomplete report lacks a scanner incomplete error marker")
        rows.append({"id": name, "scanner_exit_code": status, "complete": data["complete"],
                     "source_schema_version": schema, "selected_formats": formats,
                     "entries_seen": data["entries_seen"], "observed": observed,
                     "observed_formats": format_rows(by_format), "finding_counts": findings(counts)})

    incomplete = [row["id"] for row in rows if not row["complete"]]
    return {"preflight_summary_schema_version": 1,
            "preflight_exit_code": max(row["scanner_exit_code"] for row in rows),
            "complete": not incomplete, "root_count": len(rows),
            "complete_root_count": len(rows) - len(incomplete),
            "incomplete_root_ids": incomplete,
            "observed": total, "observed_formats": format_rows(formats_total),
            "finding_counts": findings(counts_total), "roots": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="existing checked canonical JSON preflight reports")
    args = parser.parse_args()
    try:
        summary = summarize(args.reports)
        payload = bytearray()
        for chunk in json.JSONEncoder(indent=2, ensure_ascii=True).iterencode(summary):
            if len(payload) + len(chunk) >= MAX_OUTPUT_BYTES:
                raise ValueError("preflight summary exceeds 8 MiB")
            payload.extend(chunk.encode("ascii"))
        payload.extend(b"\n")
    except OSError:
        print("Cannot summarize preflight: could not read source data", file=sys.stderr)
        return 2
    except (ValueError, RecursionError) as error:
        print(f"Cannot summarize preflight: {error}", file=sys.stderr)
        return 2

    # Output only after all indexed reports and result-size checks pass.
    pending = memoryview(payload)
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        while pending:
            written = stream.write(pending)
            if written is None or written <= 0:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write preflight summary", file=sys.stderr)
        return 2
    # An incomplete-but-valid observed summary deliberately remains exit 2.
    return summary["preflight_exit_code"]


if __name__ == "__main__":
    sys.exit(main())
