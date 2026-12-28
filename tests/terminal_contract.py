"""Cross-output contract for the actual release asset inventory command.

Run after cargo build --release: python tests/terminal_contract.py [CLI].
Standard library, original synthetic artwork, temporary folders only. Exercise
ordinary app/game catalogs across all four format selections and real process
exit codes, not mocks or report functions called directly.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from json_contract import png
from webp_contract import decode

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures"
# Known encoded dimensions from the synthetic fixture READMEs (not scanner
# output); PNG dimensions are inputs to the independent fixture generator.
CATALOG = (
    ("a-tile.PNG", "png", 32, 16, png(32, 16)),
    ("b-icon.png", "png", 8, 8, png(8, 8)),
    ("c-공유 스프라이트.png", "png", 5, 11, png(5, 11)),
    ("d-photo.JPEG", "jpeg", 8, 19, (FIXTURES / "jpeg/gray.jpg").read_bytes()),
    ("e-poster.webp", "webp", 32, 16, (FIXTURES / "webp/aligned.webp").read_bytes()),
    ("z-later/banner.png", "png", 24, 8, png(24, 8)),
    ("z-later/cover.JPG", "jpeg", 41, 13, (FIXTURES / "jpeg/progressive.jpg").read_bytes()),
    ("z-later/image.WEBP", "webp", 17, 11,
     (FIXTURES / "webp/simple-lossless.webp").read_bytes()),
)
SCOPES = (
    ([], ("png",), 1, "PNG"),
    (["--jpeg"], ("png", "jpeg"), 3, "PNG/JPEG"),
    (["--webp"], ("png", "webp"), 4, "PNG/WebP"),
    (["--jpeg", "--webp"], ("png", "jpeg", "webp"), 4, "PNG/JPEG/WebP"),
)
BUDGETS = [
    "--min-edge-pixels", "8", "--max-edge-pixels", "32",
    "--max-file-bytes", "100", "--max-image-pixels", "256",
    "--dimension-multiple", "8x8", "--aspect-ratio", "2:1",
    "--exact-dimensions", "32x16",
]


def put(base, name, payload):
    path = base / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def make_project(base, reverse):
    (base / "empty").mkdir(parents=True)
    extra = [("notes.txt", b"not an asset"), ("build/generated.png", png(128, 128))]
    files = [(f"catalog/{path}", payload) for path, _, _, _, payload in CATALOG]
    files += [(f"catalog/{path}", payload) for path, payload in extra]
    if reverse:
        files.reverse()
    for path, payload in files:
        put(base, path, payload)
    for path, fmt, _, _, payload in CATALOG:
        if fmt in ("jpeg", "webp") and "/" not in path:
            put(base, f"optional/{path}", payload)


def snapshot(base):
    # Compare content, file mtimes, sizes and exact tree membership. Directory
    # stat clock granularity is not part of the scanner's contract.
    return {
        path.relative_to(base).as_posix():
            (path.stat().st_size, path.stat().st_mtime_ns,
             hashlib.sha256(path.read_bytes()).hexdigest()) if path.is_file() else None
        for path in base.rglob("*")
    }


def assets_for(selected, observed, version):
    wanted = [
        {"path": path, "width": w, "height": h, "bytes": len(payload),
         **({"format": fmt} if version != 1 else {})}
        for path, fmt, w, h, payload in CATALOG
        if fmt in selected and path in observed
    ]
    return sorted(wanted, key=lambda record: record["path"])


def per_image_findings(assets):
    """Arithmetic oracle independent of implementation-supplied findings."""
    findings = []
    for asset in assets:
        w, h, size = asset["width"], asset["height"], asset["bytes"]
        prefix = asset.get("format", "png").upper()
        checks = (
            (min(w, h) < 8, "DIMENSION_SMALL"),
            (max(w, h) > 32, "DIMENSION_LARGE"),
            (size > 100, "FILE_LARGE"),
            (w * h > 256, "PIXEL_COUNT_LARGE"),
            (w % 8 != 0 or h % 8 != 0, "DIMENSION_MISALIGNED"),
            (w != 2 * h, "ASPECT_RATIO_MISMATCH"),
            ((w, h) != (32, 16), "DIMENSION_MISMATCH"),
        )
        findings.extend(
            (asset["path"], f"{prefix}_{code}", "warning")
            for applies, code in checks if applies
        )
    return findings


def power_of_two_findings(assets):
    # Independent division oracle, not the Rust bitwise implementation.
    def power_of_two(side):
        while side > 1 and side % 2 == 0:
            side //= 2
        return side == 1

    return [
        (asset["path"], f"{asset.get('format', 'png').upper()}_DIMENSION_NOT_POWER_OF_TWO",
         "warning")
        for asset in assets
        if not power_of_two(asset["width"]) or not power_of_two(asset["height"])
    ]


def totals(assets, adjustment):
    return [
        "--max-total-file-bytes", str(sum(a["bytes"] for a in assets) + adjustment),
        "--max-total-image-pixels",
        str(sum(a["width"] * a["height"] for a in assets) + adjustment),
    ]


def invoke(binary, base, args, expected_exit, mode):
    command = [str(binary), *args, *([mode] if mode else [])]
    result = subprocess.run(command, cwd=base, capture_output=True, timeout=30)
    assert result.returncode == expected_exit, (command, result)
    return result


def check_report(report, schema, selected, wanted_assets, entries, complete, findings):
    fields = {"schema_version", "complete", "entries_seen", "assets", "issues"}
    if schema == 4:
        fields.add("selected_formats")
        assert report["selected_formats"] == list(selected), report
    assert set(report) == fields, report
    assert type(report["schema_version"]) is int and report["schema_version"] == schema
    assert report["complete"] is complete
    assert type(report["entries_seen"]) is int and report["entries_seen"] == entries
    assert report["assets"] == wanted_assets, report
    for asset in report["assets"]:
        assert all(type(asset[k]) is int and asset[k] > 0 for k in ("width", "height", "bytes"))
    for issue in report["issues"]:
        assert set(issue) == {"severity", "code", "path", "message"}, issue
        assert all(type(v) is str for v in issue.values()), issue
        assert issue["message"], issue
    got = [(i["path"], i["code"], i["severity"]) for i in report["issues"]]
    assert got == sorted(findings), (got, findings)


def check_terminal(detailed, summary, report, scope):
    detail = detailed.decode("utf-8", "strict").splitlines()
    compact = summary.decode("utf-8", "strict").splitlines()
    checked = f"Checked {report['entries_seen']} directory entries; {len(report['assets'])} {scope} metadata record(s)."
    assert detail[:2] == [f"Toris Asset Doctor | local {scope} preflight", checked]
    assert compact[:2] == [f"Toris Asset Doctor | local {scope} preflight summary", checked]
    expected = [
        f"{i['severity']} [{i['code']}] {i['path'] or '(scan root)'}: {i['message']}"
        for i in report["issues"]
    ]
    assert [line for line in detail if line.startswith(("warning [", "error ["))] == expected
    assert compact[2] == ("Status: complete." if report["complete"] else
                          "Status: incomplete (observed subset only; not exhaustive).")
    counts = {
        severity: Counter(i["code"] for i in report["issues"] if i["severity"] == severity)
        for severity in ("error", "warning")
    }
    errors, warnings = (sum(counts[s].values()) for s in ("error", "warning"))
    rows = [f"{errors} error(s), {warnings} warning(s) (finding records, not unique files)."]
    for severity, label in (("error", "Errors"), ("warning", "Warnings")):
        if counts[severity]:
            rows.append(f"{label} by code:")
            rows.extend(f"  {code}: {count}" for code, count in sorted(
                counts[severity].items(), key=lambda item: (-item[1], item[0])))
    no_findings = "No findings in the metadata and policy checks."
    no_assets = f"No {scope} metadata records found."
    if report["complete"] and not report["assets"]:
        rows.append(no_assets)
    elif report["complete"] and not report["issues"]:
        rows.append(no_findings)
    rows.extend([
        "Details omitted; rerun without --summary for paths and messages.",
        "Read-only check; no files changed. This is not a full image decoder.",
    ])
    assert compact[3:] == rows, compact
    assert any(line.startswith("Incomplete scan.") for line in detail) == (not report["complete"])
    if report["complete"] and not expected:
        assert (no_findings in detail) == bool(report["assets"])
        assert any(line.startswith(no_assets) for line in detail) == (not report["assets"])
    if report["complete"] and expected:
        assert f"{errors} error(s), {warnings} warning(s). Review the files and run the check again." in detail
    for record in report["assets"]:
        assert record["path"] not in summary.decode("utf-8")
    for issue in report["issues"]:
        assert issue["message"] not in summary.decode("utf-8")


def check_dimensions(dimensions, report, selected, scope):
    # Each JSON asset was already independently checked against the catalog
    # oracle; derive exact grouped rows without relying on scanner order.
    assets = report["assets"]
    labels = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
    groups = Counter((a.get("format", "png"), a["width"], a["height"]) for a in assets)
    format_counts = Counter(a.get("format", "png") for a in assets)
    rows = [
        f"Toris Asset Doctor | local {scope} dimensions inventory",
        f"Checked {report['entries_seen']} directory entries; {len(assets)} {scope} metadata record(s).",
        ("Status: complete." if report["complete"] else
         "Status: incomplete (observed subset only; not exhaustive)."),
        "Metadata records by selected format:",
    ]
    rows.extend(f"  {labels[fmt]}: {format_counts[fmt]}" for fmt in selected)
    rows.append(f"Encoded dimensions by format ({len(groups)} group(s); counts):")
    for (fmt, width, height), count in sorted(
        groups.items(), key=lambda item: (-item[1], selected.index(item[0][0]),
                                         item[0][1], item[0][2])
    ):
        rows.append(f"  {labels[fmt]} {width}x{height}: {count}")
    errors = sum(i["severity"] == "error" for i in report["issues"])
    warnings = sum(i["severity"] == "warning" for i in report["issues"])
    rows.append(f"{errors} error(s), {warnings} warning(s) (finding records, not unique files).")
    if "jpeg" in selected:
        rows.append("JPEG dimensions are encoded frame dimensions; EXIF orientation is not applied.")
    if "webp" in selected:
        rows.append("WebP dimensions are encoded static dimensions; animation is not inventoried and EXIF orientation is not applied.")
    rows.extend([
        "Paths omitted; rerun without --dimensions for detailed findings, or with --json instead for per-file dimensions.",
        "Read-only check; no files changed. This is not a full image decoder.",
    ])
    text = dimensions.decode("utf-8", "strict")
    assert text.splitlines() == rows, (text, rows)
    for record in assets:
        assert record["path"] not in text
    for issue in report["issues"]:
        assert issue["message"] not in text


def check_totals(raw, report, selected, scope):
    # The JSON records and findings have already been checked against
    # independent fixture metadata, lengths and the policy oracle.
    assets = report["assets"]
    labels = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
    rows = [
        f"Toris Asset Doctor | local {scope} inventory totals",
        f"Checked {report['entries_seen']} directory entries; {len(assets)} {scope} metadata record(s).",
        ("Status: complete." if report["complete"] else
         "Status: incomplete (observed subset only; not exhaustive)."),
        "Observed metadata totals by selected format:",
    ]

    def row(label, records):
        size = sum(record["bytes"] for record in records)
        area = sum(record["width"] * record["height"] for record in records)
        return f"{label}: {len(records)} record(s); {size} file bytes; {area} encoded pixels."

    rows.extend(row(f"  {labels[fmt]}", [a for a in assets if a.get("format", "png") == fmt])
                for fmt in selected)
    rows.append(row("Total observed", assets))
    errors = sum(i["severity"] == "error" for i in report["issues"])
    warnings = sum(i["severity"] == "warning" for i in report["issues"])
    rows.extend([
        f"{errors} error(s), {warnings} warning(s) (finding records, not unique files).",
        "Each successfully inventoried path counts separately. File bytes are file lengths, not unique content or packaged size.",
        "Encoded pixels sum width x height, not decoded pixels or GPU memory.",
    ])
    if "jpeg" in selected:
        rows.append("JPEG dimensions are encoded frame dimensions; EXIF orientation is not applied.")
    if "webp" in selected:
        rows.append("WebP dimensions are encoded static dimensions; animation is not inventoried and EXIF orientation is not applied.")
    rows.extend([
        "Paths omitted; rerun without --totals for detailed findings, with --summary for counts by code, or with --json for per-file metadata.",
        "Read-only check; no files changed. This is not a full image decoder.",
    ])
    text = raw.decode("utf-8", "strict")
    assert text.splitlines() == rows, (text, rows)
    for record in assets:
        assert record["path"] not in text
    for issue in report["issues"]:
        assert issue["message"] not in text


def main():
    target = Path(os.environ.get("CARGO_TARGET_DIR", REPO / "target"))
    default = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    binary = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else default.resolve()
    groups = calls = 0
    all_paths = {record[0] for record in CATALOG}
    direct_paths = {path for path in all_paths if "/" not in path}
    optional_paths = {p for p, fmt, *_ in CATALOG if p in direct_paths and fmt != "png"}
    root_findings = [
        ("", "ASSET_TOTAL_FILE_BYTES_LARGE", "warning"),
        ("", "ASSET_TOTAL_IMAGE_PIXELS_LARGE", "warning"),
    ]
    with tempfile.TemporaryDirectory(prefix="asset-terminal-contract-") as tmp:
        base = Path(tmp).resolve()
        forward, reverse = base / "forward", base / "reverse"
        make_project(forward, False)
        make_project(reverse, True)
        before = snapshot(base)
        for selection, selected, schema, scope in SCOPES:
            full = assets_for(selected, all_paths, schema)
            direct = assets_for(selected, direct_paths, schema)
            optional = assets_for(selected, optional_paths, schema)
            require = ["--require-assets"]
            cases = [
                ("catalog", [], full, 11, True, []),
                ("catalog", require + totals(full, 0), full, 11, True, []),
                ("catalog", require + totals(full, -1), full, 11, True, root_findings),
                ("catalog", BUDGETS + totals(full, -1), full, 11, True,
                 per_image_findings(full) + root_findings),
                ("catalog", BUDGETS + require + totals(direct, -1) + ["--max-entries", "8"],
                 direct, 8, False, per_image_findings(direct) + [
                     ("z-later", "SCAN_ENTRY_LIMIT", "error")]),
                ("catalog", require + totals(full, -1) + ["--max-entries", "1"],
                 [], 1, False, [(".", "SCAN_ENTRY_LIMIT", "error")]),
                ("empty", [], [], 0, True, []),
                ("empty", require, [], 0, True, [("", "ASSET_INVENTORY_EMPTY", "warning")]),
                ("optional", require, optional, 2, True,
                 [] if optional else [("", "ASSET_INVENTORY_EMPTY", "warning")]),
                ("catalog", ["--power-of-two"], full, 11, True,
                 power_of_two_findings(full)),
                ("catalog", ["--min-assets", str(len(full))], full, 11, True, []),
                ("catalog", ["--min-assets", str(len(full)+1)], full, 11, True,
                 [("", "ASSET_INVENTORY_SMALL", "warning")]),
                ("catalog", BUDGETS + ["--power-of-two", "--min-assets", str(len(full)+1)]
                 + totals(full, -1), full, 11, True,
                 per_image_findings(full) + power_of_two_findings(full) + root_findings
                 + [("", "ASSET_INVENTORY_SMALL", "warning")]),
                ("catalog", BUDGETS + ["--power-of-two", "--min-assets", "8", "--max-entries", "8"]
                 + totals(direct, -1), direct, 8, False,
                 per_image_findings(direct) + power_of_two_findings(direct)
                 + [("z-later", "SCAN_ENTRY_LIMIT", "error")]),
                ("empty", ["--power-of-two", "--min-assets", "1"], [], 0, True,
                 [("", "ASSET_INVENTORY_SMALL", "warning")]),
                ("catalog", require + ["--max-assets", str(len(full))], full, 11, True, []),
                ("catalog", require + ["--max-assets", str(len(full)-1)], full, 11, True,
                 [("", "ASSET_INVENTORY_LARGE", "warning")]),
                ("catalog", ["--min-assets", str(len(full)), "--max-assets", str(len(full))],
                 full, 11, True, []),
                ("catalog", BUDGETS + ["--power-of-two", "--min-assets", "1",
                                       "--max-assets", str(len(full)-1)] + totals(full, -1),
                 full, 11, True, per_image_findings(full) + power_of_two_findings(full)
                 + root_findings + [("", "ASSET_INVENTORY_LARGE", "warning")]),
                ("catalog", BUDGETS + ["--power-of-two", "--min-assets", "1",
                                       "--max-assets", "1", "--max-entries", "8"] + totals(direct, -1),
                 direct, 8, False, per_image_findings(direct) + power_of_two_findings(direct)
                 + [("z-later", "SCAN_ENTRY_LIMIT", "error")]),
                ("empty", ["--max-assets", "1"], [], 0, True, []),
                ("empty", require + ["--max-assets", "1"], [], 0, True,
                 [("", "ASSET_INVENTORY_EMPTY", "warning")]),
            ]
            # Each selected format must be represented by metadata independently
            # of the total count, even in a mixed inventory. Incomplete scans
            # cannot establish absence of any required format.
            for required in selected:
                requirement = ["--require-format", required]
                missing_format = [("", "ASSET_REQUIRED_FORMAT_MISSING", "warning")]
                cases.extend([
                    ("catalog", requirement, full, 11, True, []),
                    ("empty", requirement, [], 0, True, missing_format),
                    ("catalog", requirement + ["--max-entries", "1"], [], 1,
                     False, [(".", "SCAN_ENTRY_LIMIT", "error")]),
                ])
            cases.append(("optional", ["--require-format", "png"], optional, 2,
                          True, [("", "ASSET_REQUIRED_FORMAT_MISSING", "warning")]))
            # Every case's independent inventory/finding oracle determines exit,
            # then all five terminal/JSON output modes must agree with those facts.
            for root, options, wanted, entries, complete, findings in cases:
                exit_code = 2 if not complete else int(bool(findings))
                args = ["scan", root, *selection, *options]
                modes = ("--json", "", "--summary", "--dimensions", "--totals")
                results = [invoke(binary, forward, args, exit_code, mode)
                           for mode in modes]
                assert all(not result.stderr for result in results), (args, results)
                report = decode(results[0].stdout)
                check_report(report, schema, selected, wanted, entries, complete, findings)
                check_terminal(results[1].stdout, results[2].stdout, report, scope)
                check_dimensions(results[3].stdout, report, selected, scope)
                check_totals(results[4].stdout, report, selected, scope)
                # The other creation order, bare-root syntax and reordered format
                # flags must not change any of the five byte-level reports.
                for mode, result in zip(modes, results):
                    second = invoke(binary, reverse,
                                    [root, *options, *reversed(selection)], exit_code, mode)
                    assert (second.stdout, second.stderr) == (result.stdout, result.stderr), args
                groups += 1
                calls += len(modes) * 2

            # Invalid roots are intentionally diagnostic-only in the human
            # modes, but still emit an incomplete structured JSON report.
            args = ["scan", "missing", *selection, *require, "--max-total-file-bytes", "1"]
            raw = invoke(binary, forward, args, 2, "--json")
            assert not raw.stderr
            report = decode(raw.stdout)
            check_report(report, schema, selected, [], 0, False,
                         [("", "SCAN_FAILED", "error")])
            detail = invoke(binary, forward, args, 2, "")
            summary = invoke(binary, forward, args, 2, "--summary")
            dimensions = invoke(binary, forward, args, 2, "--dimensions")
            observed_totals = invoke(binary, forward, args, 2, "--totals")
            assert not detail.stdout and not summary.stdout and not dimensions.stdout and not observed_totals.stdout
            assert detail.stderr == summary.stderr == dimensions.stderr == observed_totals.stderr
            assert detail.stderr.decode("utf-8").strip() == (
                f"toris-asset-doctor: {report['issues'][0]['message']}")
            groups += 1
            calls += 5
        assert snapshot(base) == before, "asset trees changed during release CLI reports"
    print(f"PASS: {groups} independent catalog states, {calls} actual release CLI calls; "
          "all format selections, detailed/summary/dimensions/totals/JSON agreement, exact budgets, "
          "incomplete/empty/fatal exits, deterministic order, no asset writes")


if __name__ == "__main__":
    main()
