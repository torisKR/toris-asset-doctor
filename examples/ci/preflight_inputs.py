#!/usr/bin/env python3
"""Optional standard-library multi-root CI gate for a trusted local project."""
import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
import unicodedata


SUFFIX = {"json": "json", "html": "html", "summary": "txt"}
# This example accepts only scan options documented at this source revision.
# The scanner remains authoritative for numeric ranges and policy interactions.
FLAG_OPTIONS = {"--jpeg", "--webp", "--power-of-two", "--lowercase-paths", "--require-unique-filenames"}
FORMAT_OPTION = "--require-format"
FORMAT_BUDGET_OPTION = "--max-format-total-file-bytes"
FORMAT_VALUES = {"png", "jpeg", "webp"}
VALUE_OPTIONS = {
    "--max-entries": None,
    "--min-assets": None,
    "--max-assets": None,
    "--max-depth": None,
    "--max-edge-pixels": None,
    "--min-edge-pixels": None,
    "--max-file-bytes": None,
    "--max-relative-path-bytes": None,
    "--max-image-pixels": None,
    "--max-total-file-bytes": None,
    "--max-total-image-pixels": None,
    "--dimension-multiple": "x",
    "--max-grid-cells": None,
    "--aspect-ratio": ":",
    "--exact-dimensions": "x",
}


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


def reject_constant(_):
    raise ValueError("non-finite JSON constant")


def read_json(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream, object_pairs_hook=unique_object, parse_constant=reject_constant)


def ordinary_path(value):
    if not isinstance(value, str) or not value or any(ord(c) < 32 for c in value):
        raise ValueError("expected an ordinary nonempty local path")
    value.encode("utf-8")  # Reject unpaired surrogates before OS calls.
    path = Path(value)
    if os.name == "nt":
        if path.drive and (not re.fullmatch(r"[A-Za-z]:", path.drive) or not path.root):
            raise ValueError("use a local absolute or relative Windows directory")
        if path.root and not path.drive:
            raise ValueError("use a local absolute or relative Windows directory")
        for part in path.parts[1 if path.anchor else 0:]:
            if part in (".", ".."):
                continue
            reserved = getattr(os.path, "isreserved", None)
            if (part.startswith(" ") or part.endswith((" ", "."))
                    or any(c in '<>:"/\\|?*' for c in part)
                    or (reserved(part) if reserved else PureWindowsPath(part).is_reserved())):
                raise ValueError("use ordinary Windows path components")
    return path


def positive_decimal(value):
    return re.fullmatch(r"[0-9]+", value) is not None and any(c != "0" for c in value)


def validate_options(options):
    if not isinstance(options, list) or any(not isinstance(arg, str) for arg in options):
        raise ValueError("options must be a JSON array of literal strings")
    seen = set()
    tokens = iter(options)
    for flag in tokens:
        if flag in seen or (flag not in FLAG_OPTIONS and flag not in VALUE_OPTIONS
                            and flag not in (FORMAT_OPTION, FORMAT_BUDGET_OPTION)):
            raise ValueError("options contain an unknown or repeated scan flag")
        seen.add(flag)
        if flag == FORMAT_OPTION:
            if next(tokens, "") not in FORMAT_VALUES:
                raise ValueError("--require-format needs exactly one of png, jpeg or webp")
        elif flag == FORMAT_BUDGET_OPTION:
            name, separator, maximum = next(tokens, "").partition(":")
            if name not in FORMAT_VALUES or not separator or not positive_decimal(maximum):
                raise ValueError("--max-format-total-file-bytes needs png:N, jpeg:N or webp:N with a positive decimal byte value")
        elif flag in VALUE_OPTIONS:
            value = next(tokens, "")
            separator = VALUE_OPTIONS[flag]
            sides = value.split(separator) if separator else [value]
            if len(sides) != (2 if separator else 1) or not all(map(positive_decimal, sides)):
                raise ValueError("scan flag needs its documented positive decimal value(s)")


def load_manifest(path):
    manifest = read_json(path)
    if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "roots"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or not isinstance(manifest["roots"], list) or not manifest["roots"]):
        raise ValueError("manifest must use schema_version 1 and a nonempty roots array")
    ids = set()
    jobs = []
    for number, job in enumerate(manifest["roots"], 1):
        try:
            if (not isinstance(job, dict) or not {"id", "root"} <= job.keys()
                    or not job.keys() <= {"id", "root", "report_format", "require_assets", "options"}):
                raise ValueError("expected id, root and only the documented optional fields")
            name = job["id"]
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name)
                    or name.lower() in ids):
                raise ValueError("id must be a unique ASCII label (1-64 characters)")
            ids.add(name.lower())
            ordinary_path(job["root"])
            fmt = job.get("report_format", "json")
            if not isinstance(fmt, str) or fmt not in SUFFIX:
                raise ValueError("report_format must be json, html or summary")
            required = job.get("require_assets", True)
            if type(required) is not bool:
                raise ValueError("require_assets must be a JSON boolean")
            options = job.get("options", [])
            validate_options(options)
            jobs.append({"id": name, "root": job["root"], "report_format": fmt,
                         "require_assets": required, "options": options})
        except ValueError as error:
            raise ValueError(f"root entry {number}: {error}") from error
    return jobs


def comparison_parts(path):
    return tuple(unicodedata.normalize("NFC", p).casefold() for p in path.parts)


def contains(parent, child):
    # Conservative case/normalization comparison also covers missing roots.
    # Existing directory identities are checked below for filesystem aliases.
    a, b = comparison_parts(parent), comparison_parts(child)
    return b[:len(a)] == a


def fresh_report_dir(requested, jobs):
    path = ordinary_path(requested)
    # Require an existing parent; never create intermediate directories.
    parent = ordinary_path(str(path.parent.resolve(strict=True)))
    if not parent.is_dir() or not path.name:
        raise ValueError("reports directory must have an existing directory parent")
    reports = parent / path.name
    if os.path.lexists(reports):
        raise ValueError("reports directory must not already exist")
    for job in jobs:
        root = ordinary_path(str(Path(job["root"]).resolve(strict=False)))
        overlap = contains(root, reports) or contains(reports, root)
        if not overlap and root.exists():
            overlap = any(root.samefile(ancestor) for ancestor in (parent, *parent.parents))
        if overlap:
            raise ValueError(f"reports directory overlaps root {job['id']}")
    return reports


def has_required_metadata(report, schema, required):
    # Schema 1 implicitly inventories PNG; schemas 3 and 4 carry explicit
    # format names. Only a reported metadata record of the required format
    # counts, not a filename suffix or an incomplete placeholder record.
    for record in report["assets"]:
        if not isinstance(record, dict):
            continue
        if schema == 1:
            if required != "png" or "format" in record:
                continue
        elif record.get("format") != required:
            continue
        path = record.get("path")
        if (isinstance(path, str) and path
                and all(type(record.get(key)) is int and record[key] > 0
                        for key in ("width", "height", "bytes"))):
            return True
    return False


def format_budget_matches(report, schema, options):
    name, maximum = options[options.index(FORMAT_BUDGET_OPTION) + 1].split(":")
    maximum = int(maximum.lstrip("0"))
    formats = ["png"] + [fmt for fmt in ("jpeg", "webp") if f"--{fmt}" in options]
    if (name not in formats or not 1 <= maximum <= (1 << 64) - 1
            or (schema == 4 and report.get("selected_formats") != formats)):
        return False
    total = 0
    paths = set()
    for record in report["assets"]:
        if not isinstance(record, dict):
            return False
        fmt = record.get("format") if schema != 1 else "png"
        size = record.get("bytes")
        if (fmt not in formats or (schema == 1 and "format" in record)
                or type(size) is not int or not 1 <= size <= (1 << 64) - 1
                or not isinstance(record.get("path"), str) or not record["path"]
                or record["path"] in paths
                or any(type(record.get(key)) is not int or record[key] <= 0
                       for key in ("width", "height"))):
            return False
        paths.add(record["path"])
        if fmt == name:
            total += size
    findings = [issue for issue in report["issues"] if isinstance(issue, dict)
                and issue.get("code") == "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE"]
    return (len(findings) == int(report["complete"] and total > maximum)
            and all(issue.get("severity") == "warning" and issue.get("path") == ""
                    for issue in findings))


def unique_filename_matches(report, schema, options):
    # Reconcile exact literal filename findings using reported metadata only.
    formats = ["png"] + [fmt for fmt in ("jpeg", "webp") if f"--{fmt}" in options]
    if schema == 4 and report.get("selected_formats") != formats:
        return False
    groups = {}
    paths = set()
    for record in report["assets"]:
        if not isinstance(record, dict):
            return False
        fmt = record.get("format") if schema != 1 else "png"
        path = record.get("path")
        if (fmt not in formats or (schema == 1 and "format" in record)
                or not isinstance(path, str) or not path
                or any(part in ("", ".", "..") for part in path.split("/"))
                or path in paths
                or any(type(record.get(key)) is not int or record[key] <= 0
                       for key in ("width", "height", "bytes"))):
            return False
        paths.add(path)
        groups.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    expected = {path for group in groups.values() if len(group) > 1 for path in group}
    if not report["complete"]:
        expected.clear()
    observed = set()
    for issue in report["issues"]:
        if isinstance(issue, dict) and issue.get("code") == "ASSET_FILENAME_COLLISION":
            path = issue.get("path")
            if (issue.get("severity") != "warning" or not isinstance(path, str)
                    or path in observed):
                return False
            observed.add(path)
    return observed == expected


def grid_budget_matches(report, schema, options):
    if "--dimension-multiple" not in options:
        return False
    width, height = (int(x.lstrip("0")) for x in
                     options[options.index("--dimension-multiple") + 1].split("x"))
    maximum = int(options[options.index("--max-grid-cells") + 1].lstrip("0"))
    formats = ["png"] + [fmt for fmt in ("jpeg", "webp") if f"--{fmt}" in options]
    if (not 1 <= width <= (1 << 32) - 1 or not 1 <= height <= (1 << 32) - 1
            or not 1 <= maximum <= (1 << 64) - 1
            or (schema == 4 and report.get("selected_formats") != formats)):
        return False
    expected = set()
    paths = set()
    for asset in report["assets"]:
        if not isinstance(asset, dict):
            return False
        fmt = asset.get("format") if schema != 1 else "png"
        path = asset.get("path")
        w, h = asset.get("width"), asset.get("height")
        if (fmt not in formats or (schema == 1 and "format" in asset)
                or not isinstance(path, str) or not path or path in paths
                or type(w) is not int or type(h) is not int
                or not 1 <= w <= (1 << 32) - 1 or not 1 <= h <= (1 << 32) - 1
                or type(asset.get("bytes")) is not int or not 1 <= asset["bytes"] <= (1 << 64) - 1):
            return False
        paths.add(path)
        if w % width == 0 and h % height == 0 and (w // width) * (h // height) > maximum:
            expected.add(path)
    observed = set()
    for issue in report["issues"]:
        if isinstance(issue, dict) and issue.get("code") == "ASSET_GRID_CELL_COUNT_LARGE":
            path = issue.get("path")
            if (issue.get("severity") != "warning" or not isinstance(path, str) or path in observed):
                return False
            observed.add(path)
    return observed == expected


def relative_key_budget_matches(report, schema, options):
    maximum = int(options[options.index("--max-relative-path-bytes") + 1].lstrip("0"))
    formats = ["png"] + [fmt for fmt in ("jpeg", "webp") if f"--{fmt}" in options]
    if (not 1 <= maximum <= (1 << 64) - 1
            or (schema == 4 and report.get("selected_formats") != formats)):
        return False
    paths = set()
    expected = set()
    for asset in report["assets"]:
        if not isinstance(asset, dict):
            return False
        fmt = asset.get("format") if schema != 1 else "png"
        path = asset.get("path")
        if (fmt not in formats or (schema == 1 and "format" in asset)
                or not isinstance(path, str) or not path or path in paths
                or any(part in ("", ".", "..") for part in path.split("/"))
                or any(type(asset.get(key)) is not int or asset[key] <= 0
                       for key in ("width", "height", "bytes"))):
            return False
        paths.add(path)
        if len(path.encode("utf-8")) > maximum:
            expected.add(path)
    observed = set()
    for issue in report["issues"]:
        if isinstance(issue, dict) and issue.get("code") == "ASSET_RELATIVE_PATH_BYTES_LARGE":
            path = issue.get("path")
            if (issue.get("severity") != "warning" or not isinstance(path, str) or path in observed):
                return False
            observed.add(path)
    return observed == expected


def json_matches_status(path, code, job):
    report = read_json(path)
    schema = 4 if "--webp" in job["options"] else 3 if "--jpeg" in job["options"] else 1
    if (not isinstance(report, dict) or type(report.get("schema_version")) is not int
            or report["schema_version"] != schema or type(report.get("complete")) is not bool
            or not isinstance(report.get("assets"), list) or not isinstance(report.get("issues"), list)):
        return False
    if FORMAT_BUDGET_OPTION in job["options"] and not format_budget_matches(report, schema, job["options"]):
        return False
    if "--require-unique-filenames" in job["options"] and not unique_filename_matches(report, schema, job["options"]):
        return False
    if "--max-grid-cells" in job["options"] and not grid_budget_matches(report, schema, job["options"]):
        return False
    if "--max-relative-path-bytes" in job["options"] and not relative_key_budget_matches(report, schema, job["options"]):
        return False
    if code == 0:
        minimum = int(job["require_assets"])
        if "--min-assets" in job["options"]:
            if job["require_assets"]:
                return False
            # Values were validated as positive decimal tokens. Strip leading
            # zeroes before converting, to preserve the scanner's syntax.
            value = job["options"][job["options"].index("--min-assets") + 1]
            minimum = int(value.lstrip("0"))
        count = len(report["assets"])
        if "--max-assets" in job["options"]:
            value = job["options"][job["options"].index("--max-assets") + 1]
            if count > int(value.lstrip("0")):
                return False
        if FORMAT_OPTION in job["options"]:
            required = job["options"][job["options"].index(FORMAT_OPTION) + 1]
            if required != "png" and f"--{required}" not in job["options"]:
                return False
            if not has_required_metadata(report, schema, required):
                return False
        return report["complete"] and not report["issues"] and count >= minimum
    if code == 1:
        return report["complete"] and bool(report["issues"])
    return code == 2 and not report["complete"]


def scan_one(doctor, reports, job):
    fmt = job["report_format"]
    filename = f"root-{job['id']}.{SUFFIX[fmt]}"
    destination = reports / filename
    args = [doctor, "scan", f"--{fmt}"]
    if job["require_assets"]:
        args.append("--require-assets")
    args.extend(job["options"])
    args.extend(["--", job["root"]])
    result = {"id": job["id"], "root": job["root"], "report_format": fmt,
              "exit_code": 2, "scanner_exit_code": None, "report": None,
              "report_bytes": None, "json_matches_status": None}
    try:
        with destination.open("xb") as output:
            result["report"] = filename
            result["scanner_exit_code"] = subprocess.run(args, stdout=output, check=False).returncode
        code = result["scanner_exit_code"]
        size = destination.stat().st_size
        result["report_bytes"] = size
        if code not in (0, 1, 2) or size == 0:
            return result
        if fmt == "json":
            result["json_matches_status"] = False
            result["json_matches_status"] = json_matches_status(destination, code, job)
            if not result["json_matches_status"]:
                return result
        result["exit_code"] = code
    except (OSError, ValueError, RecursionError):
        print(f"{job['id']}: could not run scanner or check report", file=sys.stderr)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, help="trusted local JSON input manifest")
    parser.add_argument("--reports-dir", required=True, help="fresh directory outside every scanned root")
    parser.add_argument("--doctor", default="toris-asset-doctor", help="trusted installed or built scanner binary")
    args = parser.parse_args()
    try:
        jobs = load_manifest(args.manifest)
        doctor = shutil.which(args.doctor)
        if doctor is None or (os.name == "nt" and Path(doctor).suffix.lower() != ".exe"):
            raise ValueError("choose an available native scanner executable (not a shell command)")
        doctor = str(Path(doctor).resolve(strict=True))
        reports = fresh_report_dir(args.reports_dir, jobs)
        reports.mkdir()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Cannot start preflight: {error}", file=sys.stderr)
        return 2
    results = []
    for job in jobs:
        result = scan_one(doctor, reports, job)
        results.append(result)
        print(f"{job['id']}: exit {result['exit_code']}")
    code = max(item["exit_code"] for item in results)
    # The final index is present only after all roots have been attempted and
    # its JSON was completely written. Earlier report files may be partial.
    try:
        pending = reports / "results.json.tmp"
        with pending.open("x", encoding="utf-8") as stream:
            json.dump({"schema_version": 1, "exit_code": code, "roots": results}, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        pending.rename(reports / "results.json")
    except (OSError, ValueError):
        print("Could not finish results.json; individual reports may be partial", file=sys.stderr)
        return 2
    print(f"Overall exit {code}; see results.json")
    return code


if __name__ == "__main__":
    sys.exit(main())
