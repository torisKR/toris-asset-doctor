#!/usr/bin/env python3
"""Verify named assets in a complete, trusted Asset Doctor JSON inventory."""
import argparse
import json
from pathlib import Path
import sys

# This standalone example shares the adjacent comparator's reviewed report
# validator. Do not create a __pycache__ when running the read-only check.
sys.dont_write_bytecode = True
from compare_inventory import BOUNDS, integer, inventory_path, read_report, reject_constant, unique_object


SCOPES = (["png"], ["png", "jpeg"], ["png", "webp"], ["png", "jpeg", "webp"])
FIELDS = {"schema_version", "selected_formats", "required_assets"}
ASSET_FIELDS = {"path", "format", "width", "height"}


def validate_manifest(data):
    if (not isinstance(data, dict) or set(data) != FIELDS
            or type(data["schema_version"]) is not int or data["schema_version"] != 1):
        raise ValueError("expected a requirement manifest with schema_version 1")
    formats = data["selected_formats"]
    if formats not in SCOPES:
        raise ValueError("invalid selected_formats")
    assets = data["required_assets"]
    if not isinstance(assets, list) or not 1 <= len(assets) <= 20000:
        raise ValueError("required_assets must contain 1 to 20000 requirements")
    requirements = {}
    for number, asset in enumerate(assets, 1):
        if (not isinstance(asset, dict) or "path" not in asset
                or not set(asset) <= ASSET_FIELDS or ("width" in asset) != ("height" in asset)):
            raise ValueError(f"invalid requirement {number} fields (dimensions require width and height)")
        path = asset["path"]
        if not inventory_path(path) or path in requirements:
            raise ValueError(f"invalid or repeated path in requirement {number}")
        expectation = {}
        if "format" in asset:
            fmt = asset["format"]
            if fmt not in formats:
                raise ValueError(f"requirement {number} format is outside selected scope")
            expectation["format"] = fmt
            max_edge = BOUNDS[fmt][0]
        else:
            max_edge = max(BOUNDS[fmt][0] for fmt in formats)
        if "width" in asset:
            if not (integer(asset["width"], 1, max_edge) and integer(asset["height"], 1, max_edge)):
                raise ValueError(f"invalid dimensions in requirement {number}")
            expectation.update(width=asset["width"], height=asset["height"])
        requirements[path] = expectation
    return formats, requirements


def read_manifest(path):
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except OSError as error:
        raise ValueError("could not read requirement manifest") from error
    except (ValueError, RecursionError) as error:
        raise ValueError("requirement manifest is not valid UTF-8 JSON") from error
    try:
        return validate_manifest(data)
    except ValueError as error:
        raise ValueError(f"requirement manifest: {error}") from error


def verify(report, manifest):
    schema, formats, inventory = report
    expected_formats, requirements = manifest
    if formats != expected_formats:
        raise ValueError("report and requirement manifest must have the same selected formats")
    matched = 0
    missing, mismatches = [], []
    for path, expectation in sorted(requirements.items()):
        asset = inventory.get(path)
        if asset is None:
            missing.append({"path": path, **expectation})
        elif any(asset[key] != value for key, value in expectation.items()):
            mismatches.append({"path": path, "expected": expectation,
                               "observed": {key: asset[key] for key in ("format", "width", "height")}})
        else:
            matched += 1
    return {
        "verification_schema_version": 1,
        "source_schema_version": schema,
        "selected_formats": formats,
        "required_asset_count": len(requirements),
        "matched_count": matched,
        "missing": missing,
        "metadata_mismatches": mismatches,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="complete --json inventory report")
    parser.add_argument("manifest", type=Path, help="versioned requirement manifest for the same selected formats")
    args = parser.parse_args()
    try:
        result = verify(read_report(args.report, "selected"), read_manifest(args.manifest))
    except ValueError as error:
        print(f"Cannot verify inventory: {error}", file=sys.stderr)
        return 2
    # Only valid input produces stdout, including a complete policy failure.
    # Escape Unicode labels without changing their values; write binary LF.
    payload = (json.dumps(result, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    try:
        stream = getattr(sys.stdout.buffer, "raw", sys.stdout.buffer)
        pending = memoryview(payload)
        while pending:
            written = stream.write(pending)
            if not written:
                raise OSError("short output write")
            pending = pending[written:]
    except OSError:
        print("Could not write inventory verification", file=sys.stderr)
        return 2
    return 1 if result["missing"] or result["metadata_mismatches"] else 0


if __name__ == "__main__":
    sys.exit(main())
