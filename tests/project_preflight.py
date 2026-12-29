"""Actual multi-root example CLI checks (no third-party Python packages)."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
RUNNER = SOURCE / "examples/ci/preflight_inputs.py"
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", SOURCE / "target"))
DOCTOR = (TARGET / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()


def run(cwd, manifest, reports, doctor=DOCTOR):
    return subprocess.run([sys.executable, str(RUNNER), "--manifest", str(manifest),
                           "--reports-dir", str(reports), "--doctor", str(doctor)],
                          cwd=cwd, capture_output=True, check=False, timeout=30)


def write_manifest(path, jobs):
    path.write_text(json.dumps({"schema_version": 1, "roots": jobs}), encoding="utf-8")


def job(name, root, fmt="json", required=True, options=()):
    return {"id": name, "root": str(root), "report_format": fmt,
            "require_assets": required, "options": list(options)}


def direct(cwd, entry):
    args = [str(DOCTOR), "scan", "--" + entry.get("report_format", "json")]
    if entry.get("require_assets", True):
        args.append("--require-assets")
    args.extend(entry.get("options", []))
    args.extend(["--", entry["root"]])
    return subprocess.run(args, cwd=cwd, capture_output=True, check=False, timeout=30)


def verify(cwd, jobs, result_dir, proc, expected):
    assert proc.returncode == max(expected), (proc.returncode, proc.stdout, proc.stderr)
    assert proc.stdout.decode().splitlines() == [
        *[f"{entry['id']}: exit {code}" for entry, code in zip(jobs, expected)],
        f"Overall exit {max(expected)}; see results.json",
    ]
    index = json.loads((result_dir / "results.json").read_text(encoding="utf-8"))
    assert index["schema_version"] == 1 and index["exit_code"] == max(expected)
    assert len(index["roots"]) == len(jobs)
    files = {"results.json"}
    for entry, row, code in zip(jobs, index["roots"], expected):
        cli = direct(cwd, entry)
        assert cli.returncode == code, (entry, cli.returncode, cli.stderr)
        assert row["id"] == entry["id"] and row["root"] == entry["root"]
        assert row["exit_code"] == code and row["scanner_exit_code"] == code
        fmt = entry.get("report_format", "json")
        suffix = "txt" if fmt == "summary" else fmt
        filename = f"root-{entry['id']}.{suffix}"
        assert row["report"] == filename and row["report_format"] == fmt
        assert row["report_bytes"] == len(cli.stdout)
        assert row["json_matches_status"] is (True if fmt == "json" and cli.stdout else None)
        assert (result_dir / filename).read_bytes() == cli.stdout, entry
        files.add(filename)
    assert {p.name for p in result_dir.iterdir()} == files


def snapshot(folder):
    return {str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.stat().st_mode,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in folder.rglob("*")}


def actual_cases(base):
    workspace = base / "App game project"
    workspace.mkdir()
    literal = "-Assets $(literal)"
    shutil.copytree(SOURCE / "examples/demo/clean", workspace / literal)
    shutil.copytree(SOURCE / "examples/demo/oversized", workspace / "backgrounds")
    (workspace / "optional empty").mkdir()
    mixed = workspace / "mixed art"
    mixed.mkdir()
    shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", mixed / "sprite.png")
    shutil.copyfile(SOURCE / "tests/fixtures/jpeg/orientation-6.jpg", mixed / "photo.jpg")
    shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", mixed / "atlas.webp")
    partial_root = workspace / "partial art"
    (partial_root / "z-child").mkdir(parents=True)
    for relative in ("a.png", "b.png", "z-child/c.png"):
        shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", partial_root / relative)
    naming = workspace / "naming"
    (naming / "UI").mkdir(parents=True)
    shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", naming / "UI/item.png")
    shutil.copyfile(SOURCE / "tests/fixtures/jpeg/orientation-6.jpg", naming / "photo.JPG")
    shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", naming / "Atlas.webp")
    naming_partial = workspace / "naming partial"
    (naming_partial / "z-child").mkdir(parents=True)
    for relative in ("A.png", "z-child/B.png"):
        shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", naming_partial / relative)
    before = snapshot(workspace)
    clean = job("tiles", literal, options=("--dimension-multiple", "16x16", "--aspect-ratio", "1:1"))
    photo = job("photos", mixed, "summary", options=("--jpeg", "--webp", "--max-edge-pixels", "4096"))
    mixed_json = job("mixed", mixed, options=("--jpeg", "--webp"))
    empty = job("optional", "optional empty", "html", False)
    warning = job("big", "backgrounds", "html")
    required_empty = job("required", "optional empty")
    incomplete = job("partial", literal, options=("--max-entries", "1"))
    missing = job("missing", "not here", "summary")
    invalid_range = job("invalid", literal, options=("--max-depth", "33"))
    minimum = job("minimum", literal, required=False, options=("--min-assets", "0002", "--power-of-two"))
    minimum_short = job("minimum-short", literal, required=False, options=("--min-assets", "3"))
    count_conflict = {"id": "count-conflict", "root": literal, "options": ["--min-assets", "2"]}
    count_partial = job("count-partial", literal, required=False, options=("--max-entries", "1", "--min-assets", "1"))
    count_limit_conflict = job("count-limit", literal, required=False, options=("--max-entries", "1", "--min-assets", "2"))
    count_range = job("count-range", literal, required=False, options=("--min-assets", "20001"))
    pot = job("pot", "backgrounds", options=("--power-of-two", "--max-edge-pixels", "8192"))
    mixed_count = job("mixed-count", mixed, required=False, options=("--jpeg", "--webp", "--min-assets", "3"))
    maximum = job("maximum", literal, options=("--max-assets", "0002"))
    maximum_over = job("maximum-over", literal, options=("--max-assets", "1"))
    maximum_mixed = job("maximum-mixed", mixed, options=("--jpeg", "--webp", "--max-assets", "2"))
    exact_count = job("exact-count", literal, required=False, options=("--min-assets", "2", "--max-assets", "2"))
    maximum_optional = job("maximum-optional", "optional empty", required=False, options=("--max-assets", "1"))
    maximum_required_empty = job("maximum-required-empty", "optional empty", options=("--max-assets", "1"))
    maximum_partial = job("maximum-partial", partial_root, options=("--max-assets", "1", "--max-entries", "3"))
    maximum_summary = job("maximum-summary", literal, "summary", options=("--max-assets", "1"))
    maximum_html = job("maximum-html", literal, "html", options=("--max-assets", "1"))
    reversed_count = job("reversed-count", literal, required=False, options=("--min-assets", "3", "--max-assets", "2"))
    maximum_limit = job("maximum-limit", literal, options=("--max-entries", "2", "--max-assets", "3"))
    maximum_range = job("maximum-range", literal, options=("--max-assets", "20001"))
    both_presence = job("both-presence", literal, options=("--min-assets", "1", "--max-assets", "2"))
    naming_clean = job("naming-clean", literal, options=("--lowercase-paths",))
    naming_png = job("naming-png", naming, options=("--lowercase-paths",))
    naming_all = job("naming-all", naming, options=("--lowercase-paths", "--jpeg", "--webp"))
    naming_incomplete = job("naming-partial", naming_partial, options=("--lowercase-paths", "--max-entries", "2"))
    required_png = job("required-png", literal, options=("--require-format", "png"))
    required_jpeg = job("required-jpeg", mixed, options=("--jpeg", "--require-format", "jpeg"))
    required_webp = job("required-webp", mixed, options=("--require-format", "webp", "--webp"))
    format_missing = job("format-missing", literal, options=("--jpeg", "--require-format", "jpeg"))
    format_summary = job("format-summary", literal, "summary", options=("--webp", "--require-format", "webp"))
    format_html = job("format-html", literal, "html", options=("--webp", "--require-format", "webp"))
    format_unselected = job("format-unselected", mixed, options=("--require-format", "jpeg"))
    format_empty = job("format-empty", "optional empty", required=False, options=("--require-format", "png"))
    format_both = job("format-both", "optional empty", options=("--require-format", "png"))
    format_partial = job("format-partial", partial_root, options=("--jpeg", "--require-format", "jpeg", "--max-entries", "3"))
    format_range = job("format-range", mixed, required=False, options=("--jpeg", "--webp", "--min-assets", "3", "--max-assets", "3", "--require-format", "webp"))
    format_naming_missing = job("format-naming-missing", naming_partial, options=("--jpeg", "--lowercase-paths", "--require-format", "jpeg"))
    format_naming_present = job("format-naming-present", naming, options=("--webp", "--lowercase-paths", "--require-format", "webp"))
    format_naming_partial = job("format-naming-partial", naming_partial, options=("--jpeg", "--lowercase-paths", "--require-format", "jpeg", "--max-entries", "2"))
    budget = "--max-format-total-file-bytes"
    png_length = (mixed / "sprite.png").stat().st_size
    jpeg_length = (mixed / "photo.jpg").stat().st_size
    webp_length = (mixed / "atlas.webp").stat().st_size
    byte_png = job("byte-png", mixed, options=(budget, f"png:{png_length}"))
    byte_jpeg = job("byte-jpeg", mixed, options=(budget, f"jpeg:{jpeg_length}", "--jpeg"))
    byte_webp = job("byte-webp", mixed, options=("--webp", budget, f"webp:{webp_length - 1}"))
    byte_all = job("byte-all", mixed, options=("--webp", "--jpeg", budget, f"webp:{webp_length}"))
    byte_zero = job("byte-zero", literal, options=("--webp", budget, "webp:1"))
    byte_empty = job("byte-empty", "optional empty", required=False, options=(budget, "png:0001"))
    byte_partial = job("byte-partial", partial_root, options=(budget, "png:1", "--max-entries", "3"))
    byte_summary = job("byte-summary", mixed, "summary", options=("--jpeg", budget, "jpeg:1"))
    byte_html = job("byte-html", mixed, "html", options=("--webp", budget, "webp:1"))
    byte_global = job("byte-global", mixed, options=("--jpeg", budget, f"png:{png_length}", "--max-total-file-bytes", "1"))
    byte_both = job("byte-both", mixed, options=("--jpeg", budget, "png:1", "--max-total-file-bytes", "1"))
    byte_unselected = job("byte-unselected", mixed, options=(budget, "webp:1"))
    byte_overflow = job("byte-overflow", literal, options=(budget, "png:18446744073709551616"))
    cases = [
        ([clean, photo, mixed_json, empty], [0, 0, 0, 0]),
        ([warning, required_empty, clean, photo], [1, 1, 0, 0]),
        ([incomplete, warning, missing, clean], [2, 1, 2, 0]),
        ([invalid_range, clean], [2, 0]),
        ([job("strict-photo", mixed, options=("--jpeg", "--max-edge-pixels", "100")), clean], [1, 0]),
        ([minimum, mixed_count, clean], [0, 0, 0]),
        ([minimum_short, pot, minimum], [1, 1, 0]),
        ([count_conflict, count_partial, count_limit_conflict, count_range, clean], [2, 2, 2, 2, 0]),
        ([maximum, exact_count, maximum_optional, maximum_required_empty], [0, 0, 0, 1]),
        ([maximum_over, maximum_mixed, maximum_summary, maximum_html], [1, 1, 1, 1]),
        ([maximum_partial, reversed_count, maximum_limit, maximum_range, both_presence, clean],
         [2, 2, 2, 2, 2, 0]),
        ([naming_clean, naming_png, naming_all, naming_incomplete], [0, 1, 1, 2]),
        ([required_png, required_jpeg, required_webp, format_range], [0, 0, 0, 0]),
        ([format_missing, format_summary, format_html, format_empty, format_both], [1, 1, 1, 1, 1]),
        ([format_partial, format_unselected, required_png], [2, 2, 0]),
        ([format_naming_missing, format_naming_present, format_naming_partial], [1, 1, 2]),
        ([byte_png, byte_jpeg, byte_webp, byte_all, byte_zero, byte_empty], [0, 0, 1, 0, 0, 0]),
        ([byte_partial, byte_summary, byte_html, byte_global, byte_both, byte_unselected, byte_overflow, clean], [2, 1, 1, 1, 1, 2, 2, 0]),
    ]
    roots = 0
    for i, (jobs, codes) in enumerate(cases):
        manifest = base / f"manifest-{i}.json"
        write_manifest(manifest, jobs)
        result_dir = base / f"reports-{i}"
        verify(workspace, jobs, result_dir, run(workspace, manifest, result_dir), codes)
        for name, expected_issue in (("minimum-short", "ASSET_INVENTORY_SMALL"),
                                     ("pot", "PNG_DIMENSION_NOT_POWER_OF_TWO"),
                                     ("maximum-over", "ASSET_INVENTORY_LARGE"),
                                     ("maximum-mixed", "ASSET_INVENTORY_LARGE"),
                                     ("maximum-required-empty", "ASSET_INVENTORY_EMPTY"),
                                     ("format-missing", "ASSET_REQUIRED_FORMAT_MISSING"),
                                     ("format-empty", "ASSET_REQUIRED_FORMAT_MISSING")):
            path = result_dir / f"root-{name}.json"
            if path.exists():
                assert [issue["code"] for issue in json.loads(path.read_text(encoding="utf-8"))["issues"]] == [expected_issue]
        partial = result_dir / "root-count-partial.json"
        if partial.exists():
            report = json.loads(partial.read_text(encoding="utf-8"))
            assert report["complete"] is False
            assert "ASSET_INVENTORY_SMALL" not in [issue["code"] for issue in report["issues"]]
        max_partial = result_dir / "root-maximum-partial.json"
        if max_partial.exists():
            report = json.loads(max_partial.read_text(encoding="utf-8"))
            assert report["complete"] is False and len(report["assets"]) == 2
            assert [issue["code"] for issue in report["issues"]] == ["SCAN_ENTRY_LIMIT"]
        for name, codes in (
            ("naming-png", ["PNG_PATH_ASCII_UPPERCASE"]),
            ("naming-all", ["PNG_PATH_ASCII_UPPERCASE", "JPEG_PATH_ASCII_UPPERCASE", "WEBP_PATH_ASCII_UPPERCASE"]),
            ("naming-partial", ["PNG_PATH_ASCII_UPPERCASE", "SCAN_ENTRY_LIMIT"]),
        ):
            path = result_dir / f"root-{name}.json"
            if path.exists():
                report = json.loads(path.read_text(encoding="utf-8"))
                assert sorted(issue["code"] for issue in report["issues"]) == sorted(codes)
                if name == "naming-partial":
                    assert not report["complete"] and len(report["assets"]) == 1
        format_partial = result_dir / "root-format-partial.json"
        if format_partial.exists():
            report = json.loads(format_partial.read_text(encoding="utf-8"))
            assert report["complete"] is False and len(report["assets"]) == 2
            assert [issue["code"] for issue in report["issues"]] == ["SCAN_ENTRY_LIMIT"]
        both = result_dir / "root-format-both.json"
        if both.exists():
            report = json.loads(both.read_text(encoding="utf-8"))
            assert [issue["code"] for issue in report["issues"]] == [
                "ASSET_INVENTORY_EMPTY", "ASSET_REQUIRED_FORMAT_MISSING"]
        for name, codes in (
            ("format-naming-missing", ["ASSET_REQUIRED_FORMAT_MISSING", "PNG_PATH_ASCII_UPPERCASE", "PNG_PATH_ASCII_UPPERCASE"]),
            ("format-naming-present", ["PNG_PATH_ASCII_UPPERCASE", "WEBP_PATH_ASCII_UPPERCASE"]),
            ("format-naming-partial", ["PNG_PATH_ASCII_UPPERCASE", "SCAN_ENTRY_LIMIT"]),
        ):
            path = result_dir / f"root-{name}.json"
            if path.exists():
                report = json.loads(path.read_text(encoding="utf-8"))
                assert sorted(issue["code"] for issue in report["issues"]) == sorted(codes)
                assert report["complete"] == (name != "format-naming-partial")
        for name, codes in (
            ("byte-webp", ["ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE"]),
            ("byte-global", ["ASSET_TOTAL_FILE_BYTES_LARGE"]),
            ("byte-both", ["ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE", "ASSET_TOTAL_FILE_BYTES_LARGE"]),
            ("byte-partial", ["SCAN_ENTRY_LIMIT"]),
            ("byte-zero", []),
        ):
            path = result_dir / f"root-{name}.json"
            if path.exists():
                report = json.loads(path.read_text(encoding="utf-8"))
                assert [issue["code"] for issue in report["issues"]] == codes
                if name == "byte-partial":
                    assert report["complete"] is False and len(report["assets"]) == 2
        assert snapshot(workspace) == before
        roots += len(jobs)
    sample = SOURCE / "examples/ci/preflight-demo.json"
    sample_jobs = json.loads(sample.read_text())["roots"]
    sample_reports = base / "sample-reports"
    verify(SOURCE, sample_jobs, sample_reports, run(SOURCE, sample, sample_reports), [0, 1])
    roots += len(sample_jobs)
    return workspace, literal, clean, before, roots


def refusals(base, workspace, literal, clean, before):
    manifest = base / "invalid.json"
    cases = [
        {"schema_version": 1, "roots": []},
        {"schema_version": True, "roots": [clean]},
        {"schema_version": 1, "roots": [clean, dict(clean, id="TILES")]},
        {"schema_version": 1, "roots": [dict(clean, id="../elsewhere")]},
        {"schema_version": 1, "roots": [dict(clean, root="")]},
        {"schema_version": 1, "roots": [dict(clean, report_format="text")]},
        {"schema_version": 1, "roots": [dict(clean, report_format="dimensions")]},
        {"schema_version": 1, "roots": [dict(clean, require_assets="false")]},
        {"schema_version": 1, "roots": [dict(clean, unknown=True)]},
        {"schema_version": 1, "roots": [dict(clean, options="--jpeg")]},
        {"schema_version": 1, "roots": [dict(clean, options=["--json"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--dimensions"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-assets"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--help"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--version"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--", "other"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--jpeg", "--jpeg"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-edge-pixels", "0"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-entries"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--aspect-ratio", "1:0"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--dimension-multiple", "1x2x3"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-edge-pixels", "1; literal"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--power-of-two", "--power-of-two"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--power-of-two", "true"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--min-assets", "0"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-assets", "0"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-assets", "+1"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-assets"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--max-assets", "1", "--max-assets", "2"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--lowercase-paths", "--lowercase-paths"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--lowercase-paths", "true"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format", "jpg"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format", "PNG"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format", "png,webp"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format", "png", "--require-format", "png"])]},
        {"schema_version": 1, "roots": [dict(clean, options=["--require-format", "--jpeg"])]},
        *[{"schema_version": 1, "roots": [dict(clean, options=options)]} for options in (
            ["--max-format-total-file-bytes"],
            ["--max-format-total-file-bytes", "jpg:1"],
            ["--max-format-total-file-bytes", "PNG:1"],
            ["--max-format-total-file-bytes", "png:0"],
            ["--max-format-total-file-bytes", "png:1:2"],
            ["--max-format-total-file-bytes", "png:+1"],
            ["--max-format-total-file-bytes", "png:１"],
            ["--max-format-total-file-bytes", "png:1", "--max-format-total-file-bytes", "jpeg:2"],
        )],
    ]
    for i, value in enumerate(cases):
        manifest.write_text(json.dumps(value), encoding="utf-8")
        result = base / f"must-not-exist-{i}"
        proc = run(workspace, manifest, result)
        assert proc.returncode == 2 and not result.exists() and not proc.stdout, (value, proc.stderr)
    manifest.write_text('{"schema_version":1,"schema_version":1,"roots":' + json.dumps([clean]) + "}", encoding="utf-8")
    assert run(workspace, manifest, base / "duplicate-json").returncode == 2
    assert not (base / "duplicate-json").exists()
    write_manifest(manifest, [clean])
    existing = base / "existing"
    existing.mkdir()
    (existing / "keep.txt").write_text("keep", encoding="utf-8")
    for reports in (existing, workspace / literal / "nested-report", workspace / literal,
                    workspace / literal.upper() / "nested-report", base / "missing-parent" / "reports"):
        assert run(workspace, manifest, reports).returncode == 2, reports
    assert list(existing.iterdir()) == [existing / "keep.txt"]
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert not (workspace / literal / "nested-report").exists()
    assert not (base / "missing-parent").exists()
    absent = base / "future-reports"
    write_manifest(manifest, [job("future", absent / "input")])
    assert run(workspace, manifest, absent).returncode == 2 and not absent.exists()
    # Same path under a different case, even if the spelling does not exist on
    # a case-sensitive filesystem; the overlap policy is deliberately conservative.
    write_manifest(manifest, [job("case-alias", literal.upper())])
    assert run(workspace, manifest, workspace / literal / "case-report").returncode == 2
    assert not (workspace / literal / "case-report").exists()
    write_manifest(manifest, [clean])
    no_doctor = base / "no-doctor-reports"
    assert run(workspace, manifest, no_doctor, doctor=base / "no-such-binary").returncode == 2
    assert not no_doctor.exists()
    assert snapshot(workspace) == before
    symlink_cases = 0
    link = base / "report-parent-alias"
    try:
        link.symlink_to(workspace / literal, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        print("Windows directory symlink creation unavailable; alias control not executed.")
    else:
        proc = run(workspace, manifest, link / "forbidden-report")
        assert proc.returncode == 2 and not (workspace / literal / "forbidden-report").exists()
        symlink_cases = 1
    assert snapshot(workspace) == before
    return len(cases) + 9 + symlink_cases


def failure_controls(base, workspace):
    # Deliberate test-only stand-in to exercise report validation/error mapping;
    # the actual scanner cases above establish real CLI byte parity separately.
    (workspace / "scan").write_text('''import sys
root = sys.argv[-1]
if root == "malformed":
    print("not json")
elif root == "inconsistent":
    print('{"schema_version":1,"complete":false,"assets":[],"issues":[]}')
elif root == "duplicate-report":
    print('{"schema_version":1,"schema_version":1,"complete":true,"assets":[],"issues":[]}')
elif root == "below-minimum":
    print('{"schema_version":1,"complete":true,"assets":[{}],"issues":[]}')
elif root == "above-maximum":
    print('{"schema_version":1,"complete":true,"assets":[{},{}],"issues":[]}')
elif root == "missing-format":
    print('{"schema_version":4,"complete":true,"assets":[{"format":"png","path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "empty-png":
    print('{"schema_version":1,"complete":true,"assets":[],"issues":[]}')
elif root == "wrong-format-placeholder":
    print('{"schema_version":3,"complete":true,"assets":[{"format":"jpeg"}],"issues":[]}')
elif root == "unselected-format":
    print('{"schema_version":1,"complete":true,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "format-byte-missed":
    print('{"schema_version":1,"complete":true,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "format-byte-other-finding":
    print('{"schema_version":1,"complete":true,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[{"severity":"warning","code":"PNG_DIMENSION_SMALL","path":"a.png","message":"other"}]}')
    sys.exit(1)
elif root == "format-byte-partial-false":
    print('{"schema_version":1,"complete":false,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[{"severity":"warning","code":"ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE","path":"","message":"not complete"}]}')
    sys.exit(2)
elif root == "format-byte-placeholder":
    print('{"schema_version":3,"complete":true,"assets":[{"format":"jpeg"}],"issues":[]}')
elif root == "format-byte-unselected":
    print('{"schema_version":1,"complete":true,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "format-byte-scope":
    print('{"schema_version":4,"selected_formats":["png","jpeg","webp"],"complete":true,"assets":[{"format":"png","path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "format-byte-duplicate":
    print('{"schema_version":1,"complete":true,"assets":[{"path":"a.png","width":2,"height":3,"bytes":64},{"path":"a.png","width":2,"height":3,"bytes":64}],"issues":[]}')
elif root == "unexpected":
    print('{"schema_version":1,"complete":true,"assets":[],"issues":[]}')
    sys.exit(7)
''', encoding="utf-8")
    jobs = [job("fake-invalid", "malformed"), job("fake-inconsistent", "inconsistent"),
            job("fake-duplicate", "duplicate-report", required=False),
            job("fake-minimum", "below-minimum", required=False, options=("--min-assets", "2")),
            job("fake-status", "unexpected", required=False), job("fake-empty", "empty", "summary"),
            job("fake-maximum", "above-maximum", options=("--max-assets", "1")),
            job("fake-format", "missing-format", options=("--webp", "--require-format", "webp")),
            job("fake-empty-png", "empty-png", required=False, options=("--require-format", "png")),
            job("fake-placeholder", "wrong-format-placeholder", options=("--jpeg", "--require-format", "jpeg")),
            job("fake-unselected", "unselected-format", options=("--require-format", "jpeg")),
            job("fake-byte-missed", "format-byte-missed", options=("--max-format-total-file-bytes", "png:1")),
            job("fake-byte-other", "format-byte-other-finding", options=("--max-format-total-file-bytes", "png:1")),
            job("fake-byte-false", "format-byte-partial-false", options=("--max-format-total-file-bytes", "png:1")),
            job("fake-byte-placeholder", "format-byte-placeholder", options=("--jpeg", "--max-format-total-file-bytes", "jpeg:1")),
            job("fake-byte-unselected", "format-byte-unselected", options=("--max-format-total-file-bytes", "jpeg:1")),
            job("fake-byte-scope", "format-byte-scope", options=("--webp", "--max-format-total-file-bytes", "webp:1")),
            job("fake-byte-duplicate", "format-byte-duplicate", options=("--max-format-total-file-bytes", "png:128"))]
    manifest = base / "failure-controls.json"
    write_manifest(manifest, jobs)
    reports = base / "failure-controls"
    proc = run(workspace, manifest, reports, doctor=sys.executable)
    assert proc.returncode == 2, (proc.stdout, proc.stderr)
    results = json.loads((reports / "results.json").read_text(encoding="utf-8"))["roots"]
    assert [row["exit_code"] for row in results] == [2, 2, 2, 2, 2, 2, 2] + [2] * 4 + [2] * 7
    assert [row["scanner_exit_code"] for row in results] == [0, 0, 0, 0, 7, 0, 0] + [0] * 4 + [0, 1, 2, 0, 0, 0, 0]
    assert [row["json_matches_status"] for row in results] == [False, False, False, False, None, None, False] + [False] * 4 + [False] * 7
    assert (reports / "root-fake-invalid.json").read_text(encoding="utf-8").strip() == "not json"
    assert (reports / "root-fake-empty.txt").stat().st_size == 0
    return len(jobs)


def filename_policy_cases(base):
    workspace = base / "flat-export project"
    workspace.mkdir()
    mixed = workspace / "-Art $(literal)"
    for folder in ("a", "b", "z/deep"):
        (mixed / folder).mkdir(parents=True)
    for folder in ("a", "b"):
        for name, fixture in (
            ("tile.png", SOURCE / "examples/demo/clean/gem.png"),
            ("photo.jpg", SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"),
            ("atlas.webp", SOURCE / "tests/fixtures/webp/aligned.webp"),
        ):
            shutil.copyfile(fixture, mixed / folder / name)
    shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", mixed / "z/deep/late.png")
    (workspace / "empty").mkdir()
    before = snapshot(workspace)
    flag = "--require-unique-filenames"
    cases = [
        (job("name-default", mixed), 0, []),
        (job("name-png", mixed, options=(flag,)), 1, ["a/tile.png", "b/tile.png"]),
        (job("name-all", mixed, options=(flag, "--jpeg", "--webp")), 1,
         ["a/atlas.webp", "a/photo.jpg", "a/tile.png", "b/atlas.webp", "b/photo.jpg", "b/tile.png"]),
        (job("name-partial", mixed, options=(flag, "--max-depth", "1", "--jpeg", "--webp")), 2, []),
        (job("name-summary", mixed, "summary", options=(flag,)), 1, None),
        (job("name-html", mixed, "html", options=(flag, "--webp")), 1, None),
        (job("name-empty", "empty", required=False, options=(flag,)), 0, []),
        (job("name-both-budget", mixed, options=(flag, "--max-format-total-file-bytes", "png:1",
                                               "--require-format", "png")), 1, ["a/tile.png", "b/tile.png"]),
    ]
    manifest, reports = base / "filename-project.json", base / "filename-reports"
    jobs = [entry for entry, _, _ in cases]
    write_manifest(manifest, jobs)
    verify(workspace, jobs, reports, run(workspace, manifest, reports), [code for _, code, _ in cases])
    for entry, _, expected in cases:
        if expected is not None:
            doc = json.loads((reports / f"root-{entry['id']}.json").read_bytes())
            found = [i["path"] for i in doc["issues"] if i["code"] == "ASSET_FILENAME_COLLISION"]
            assert found == expected
            if entry["id"] == "name-partial":
                assert not doc["complete"] and len(doc["assets"]) >= 2
            if entry["id"] == "name-both-budget":
                assert sum(i["code"] == "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE" for i in doc["issues"]) == 1
    assert snapshot(workspace) == before
    for i, options in enumerate(([flag, flag], [flag, "true"], [flag + "=true"])):
        write_manifest(manifest, [job("invalid", mixed, options=options)])
        destination = base / f"filename-invalid-{i}"
        p = run(workspace, manifest, destination)
        assert p.returncode == 2 and not p.stdout and not destination.exists()
    assert snapshot(workspace) == before

    # Isolated test-only scanner stand-in: the checker must reject fabricated
    # missing, duplicate, false, partial or wrong-path collision reports.
    (workspace / "scan").write_text("""import json, sys
root = sys.argv[-1]
asset = lambda path: dict(path=path,width=16,height=16,bytes=152)
issue = lambda path, severity="warning": dict(path=path,severity=severity,code="ASSET_FILENAME_COLLISION",message="test")
a,b=asset("a/tile.png"),asset("b/tile.png")
data=dict(schema_version=1,complete=True,assets=[a,b],issues=[issue(a["path"]),issue(b["path"])])
status=1
if root == "missing": data["issues"]=[]; status=0
elif root == "one": data["issues"].pop()
elif root == "duplicate": data["issues"].append(data["issues"][0])
elif root == "wrong": data["issues"][1]=issue("b/other.png")
elif root == "severity": data["issues"][0]=issue(a["path"],"error")
elif root == "partial": data["complete"]=False; status=2
elif root == "case": data["assets"][1]=asset("b/Tile.png")
elif root == "asset-duplicate": data["assets"].append(a)
else: raise AssertionError(root)
print(json.dumps(data)); sys.exit(status)
""", encoding="utf-8")
    bad = [("missing", 0), ("one", 1), ("duplicate", 1), ("wrong", 1),
           ("severity", 1), ("partial", 2), ("case", 1), ("asset-duplicate", 1)]
    jobs = [job("bad-" + name, name, options=(flag,)) for name, _ in bad]
    write_manifest(manifest, jobs)
    destination = base / "filename-bad-reports"
    result = run(workspace, manifest, destination, doctor=sys.executable)
    assert result.returncode == 2
    rows = json.loads((destination / "results.json").read_bytes())["roots"]
    assert [r["scanner_exit_code"] for r in rows] == [status for _, status in bad]
    assert all(r["exit_code"] == 2 and r["json_matches_status"] is False for r in rows)
    return len(cases), 3, len(bad)


def grid_capacity_cases(base):
    workspace = base / "sprite-grid project"
    workspace.mkdir()
    mixed = workspace / "-Sheets $(literal)"
    (mixed / "z/deep").mkdir(parents=True)
    for name, fixture in (
        ("a-equal.png", SOURCE / "examples/demo/clean/gem.png"),
        ("b-over.png", SOURCE / "examples/demo/clean/tile.png"),
        ("c-photo.jpg", SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"),
        ("d-atlas.webp", SOURCE / "tests/fixtures/webp/aligned.webp"),
        ("e-misaligned.jpg", SOURCE / "tests/fixtures/jpeg/baseline-exif.jpg"),
        ("z/deep/late.png", SOURCE / "examples/demo/clean/tile.png"),
    ):
        shutil.copyfile(fixture, mixed / name)
    (workspace / "empty").mkdir()
    before = snapshot(workspace)
    flag = "--max-grid-cells"
    grid = ("--dimension-multiple", "8x4")
    cases = [
        (job("grid-old", mixed, options=grid), 0, []),
        (job("grid-png", mixed, options=grid + (flag, "8")), 1, ["b-over.png", "z/deep/late.png"]),
        (job("grid-mixed", mixed, options=(flag, "8", "--jpeg", "--webp") + grid), 1,
         ["b-over.png", "c-photo.jpg", "d-atlas.webp", "z/deep/late.png"]),
        (job("grid-partial", mixed, options=grid + (flag, "8", "--max-depth", "1")), 2, ["b-over.png"]),
        (job("grid-summary", mixed, "summary", options=grid + (flag, "8")), 1, None),
        (job("grid-html", mixed, "html", options=grid + (flag, "8")), 1, None),
        (job("grid-empty", "empty", required=False, options=grid + (flag, "1")), 0, []),
        (job("grid-combined", mixed, options=grid + (flag, "8", "--max-format-total-file-bytes", "png:1",
                                                    "--require-unique-filenames")), 1, ["b-over.png", "z/deep/late.png"]),
        (job("grid-key-complete", mixed, options=grid + (flag, "8", "--max-relative-path-bytes", "9")),
         1, ["b-over.png", "z/deep/late.png"]),
        (job("grid-key-partial", mixed, options=grid + (flag, "8", "--max-relative-path-bytes", "9", "--max-depth", "1")),
         2, ["b-over.png"]),
        (job("grid-missing-cell", mixed, options=(flag, "8")), 2, None),
        (job("grid-overflow", mixed, options=grid + (flag, "18446744073709551616")), 2, None),
    ]
    manifest, reports = base / "grid-project.json", base / "grid-reports"
    jobs = [entry for entry, _, _ in cases]
    write_manifest(manifest, jobs)
    verify(workspace, jobs, reports, run(workspace, manifest, reports), [code for _, code, _ in cases])
    for entry, _, expected in cases:
        if expected is not None:
            doc = json.loads((reports / f"root-{entry['id']}.json").read_bytes())
            found = [x["path"] for x in doc["issues"] if x["code"] == "ASSET_GRID_CELL_COUNT_LARGE"]
            assert found == expected, (entry, found)
            if entry["id"] == "grid-partial":
                assert not doc["complete"]
            if entry["id"].startswith("grid-key-"):
                observed = [x["path"] for x in doc["issues"]
                            if x["code"] == "ASSET_RELATIVE_PATH_BYTES_LARGE"]
                assert observed == sorted(a["path"] for a in doc["assets"]
                                          if len(a["path"].encode("utf-8")) > 9)
            if entry["id"] == "grid-combined":
                assert any(x["code"] == "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE" for x in doc["issues"])
    assert snapshot(workspace) == before
    refusals = ([flag], [flag, "0"], [flag, "+1"], [flag, "1", flag, "2"])
    for i, options in enumerate(refusals):
        write_manifest(manifest, [job("invalid", mixed, options=grid+tuple(options))])
        destination = base / f"grid-invalid-{i}"
        p = run(workspace, manifest, destination)
        assert p.returncode == 2 and not p.stdout and not destination.exists()
    assert snapshot(workspace) == before

    # Test-only fake doctor: exact grid warning reconciliation (including
    # incomplete observed data) must not trust a wrong status or path set.
    (workspace / "scan").write_text("""import json, sys
root = sys.argv[-1]
asset = lambda path,w,h: dict(path=path,width=w,height=h,bytes=152)
issue = lambda path,severity="warning": dict(path=path,severity=severity,code="ASSET_GRID_CELL_COUNT_LARGE",message="test")
a=asset("sheet.png",32,16)
data=dict(schema_version=1,complete=True,assets=[a],issues=[issue(a["path"])])
status=1
if root == "missing": data["issues"]=[]; status=0
elif root == "wrong": data["issues"]=[issue("other.png")]
elif root == "duplicate": data["issues"].append(data["issues"][0])
elif root == "severity": data["issues"]=[issue(a["path"],"error")]
elif root == "misaligned": data["assets"]=[asset("sheet.png",33,16)]
elif root == "equality": data["assets"]=[asset("sheet.png",16,16)]
elif root == "partial-missing": data["complete"]=False;data["issues"]=[];status=2
elif root == "asset-duplicate": data["assets"].append(a)
elif root == "missing-key":
    data["assets"]=[asset("long-folder/sheet.png",32,16)]
    data["issues"]=[issue("long-folder/sheet.png")]
elif root == "missing-grid":
    data["assets"]=[asset("long-folder/sheet.png",32,16)]
    data["issues"]=[dict(path="long-folder/sheet.png",severity="warning",
                         code="ASSET_RELATIVE_PATH_BYTES_LARGE",message="test")]
else: raise AssertionError(root)
print(json.dumps(data)); sys.exit(status)
""", encoding="utf-8")
    bad = [("missing",0),("wrong",1),("duplicate",1),("severity",1),
           ("misaligned",1),("equality",1),("partial-missing",2),("asset-duplicate",1)]
    jobs = [job("grid-bad-" + name, name, options=grid + (flag,"8")) for name,_ in bad]
    for name in ("missing-key", "missing-grid"):
        bad.append((name,1))
        jobs.append(job("grid-bad-" + name, name,
                        options=grid + (flag,"8","--max-relative-path-bytes","9")))
    write_manifest(manifest, jobs)
    destination = base / "grid-bad-reports"
    out = run(workspace, manifest, destination, doctor=sys.executable)
    assert out.returncode == 2
    rows = json.loads((destination / "results.json").read_bytes())["roots"]
    assert [r["scanner_exit_code"] for r in rows] == [status for _,status in bad]
    assert all(r["exit_code"] == 2 and r["json_matches_status"] is False for r in rows)
    return len(cases), len(refusals), len(bad)


def relative_key_budget_cases(base):
    workspace = base / "asset key project"
    workspace.mkdir()
    mixed = workspace / "-Assets $(literal)"
    inputs = [
        ("a/漢.png", SOURCE / "examples/demo/clean/gem.png"),
        ("b/🙂.png", SOURCE / "examples/demo/clean/gem.png"),
        ("c/写真.jpg", SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"),
        ("d/絵.webp", SOURCE / "tests/fixtures/webp/aligned.webp"),
        ("z/deep/late.png", SOURCE / "examples/demo/clean/tile.png"),
    ]
    for name, fixture in inputs:
        path=mixed/name;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(fixture,path)
    (workspace/"empty").mkdir()
    before=snapshot(workspace)
    flag="--max-relative-path-bytes"
    cases=[
        (job("key-default",mixed),0,[]),
        (job("key-png",mixed,options=(flag,"9")),1,["b/🙂.png","z/deep/late.png"]),
        (job("key-mixed",mixed,options=("--jpeg","--webp",flag,"9")),1,
         ["b/🙂.png","c/写真.jpg","d/絵.webp","z/deep/late.png"]),
        (job("key-partial",mixed,options=(flag,"9","--max-depth","1")),2,["b/🙂.png"]),
        (job("key-summary",mixed,"summary",options=(flag,"9")),1,None),
        (job("key-html",mixed,"html",options=(flag,"9")),1,None),
        (job("key-empty","empty",required=False,options=(flag,"1")),0,[]),
        (job("key-max",mixed,options=(flag,"18446744073709551615")),0,[]),
        (job("key-combined",mixed,options=(flag,"9","--require-unique-filenames","--max-format-total-file-bytes","png:1")),1,
         ["b/🙂.png","z/deep/late.png"]),
        (job("key-overflow",mixed,options=(flag,"18446744073709551616")),2,None),
    ]
    manifest,reports=base/"key-project.json",base/"key-reports"
    jobs=[j for j,_,_ in cases]
    write_manifest(manifest,jobs)
    verify(workspace,jobs,reports,run(workspace,manifest,reports),[c for _,c,_ in cases])
    for entry,_,expected in cases:
        if expected is not None:
            doc=json.loads((reports/f"root-{entry['id']}.json").read_bytes())
            found=[i["path"] for i in doc["issues"] if i["code"]=="ASSET_RELATIVE_PATH_BYTES_LARGE"]
            assert found==expected
            if entry["id"]=="key-partial":assert not doc["complete"]
            if entry["id"]=="key-combined":assert any(i["code"]=="ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE" for i in doc["issues"])
    assert snapshot(workspace)==before
    refusals=([flag],[flag,"0"],[flag,"+1"],[flag,"1",flag,"2"])
    for i,options in enumerate(refusals):
        write_manifest(manifest,[job("invalid",mixed,options=options)])
        dest=base/f"key-invalid-{i}"
        p=run(workspace,manifest,dest);assert p.returncode==2 and not p.stdout and not dest.exists()
    assert snapshot(workspace)==before
    # The fake doctor is a test-only local stand-in. Actual scanner parity
    # was established above; here reject false UTF-8 path-budget claims.
    (workspace/"scan").write_text("""import json,sys
root=sys.argv[-1]
asset=lambda path:dict(path=path,width=16,height=16,bytes=152)
issue=lambda path,severity="warning":dict(path=path,severity=severity,code="ASSET_RELATIVE_PATH_BYTES_LARGE",message="test")
a,b=asset("a/漢.png"),asset("b/🙂.png")
doc=dict(schema_version=1,complete=True,assets=[a,b],issues=[issue(b["path"])])
status=1
if root=="missing":doc["issues"]=[];status=0
elif root=="equality":doc["issues"]=[issue(a["path"])]
elif root=="wrong":doc["issues"]=[issue("other.png")]
elif root=="duplicate":doc["issues"].append(doc["issues"][0])
elif root=="severity":doc["issues"]=[issue(b["path"],"error")]
elif root=="partial-missing":doc["complete"]=False;doc["issues"]=[];status=2
elif root=="asset-duplicate":doc["assets"].append(a)
elif root=="surrogate":doc["assets"][1]=asset("b/"+chr(0xd800)+".png")
else:raise AssertionError(root)
print(json.dumps(doc));sys.exit(status)
""",encoding="utf-8")
    bad=[("missing",0),("equality",1),("wrong",1),("duplicate",1),("severity",1),("partial-missing",2),("asset-duplicate",1),("surrogate",1)]
    jobs=[job("key-bad-"+name,name,options=(flag,"9")) for name,_ in bad]
    write_manifest(manifest,jobs)
    dest=base/"key-bad-reports"
    p=run(workspace,manifest,dest,doctor=sys.executable)
    assert p.returncode==2
    rows=json.loads((dest/"results.json").read_bytes())["roots"]
    assert [r["scanner_exit_code"] for r in rows]==[status for _,status in bad]
    assert all(r["exit_code"]==2 and r["json_matches_status"] is False for r in rows)
    return len(cases),len(refusals),len(bad)


def main():
    with tempfile.TemporaryDirectory(prefix="asset-ci-") as tmp:
        base = Path(tmp).resolve()
        workspace, literal, clean, before, roots = actual_cases(base)
        rejected = refusals(base, workspace, literal, clean, before)
        controls = failure_controls(base, workspace)
        name_roots, name_refused, name_controls = filename_policy_cases(base)
        grid_roots, grid_refused, grid_controls = grid_capacity_cases(base)
        key_roots, key_refused, key_controls = relative_key_budget_cases(base)
        print(f"PASS: {roots + name_roots + grid_roots + key_roots} actual root reports match release CLI; "
              f"{rejected + name_refused + grid_refused + key_refused} setup refusals; "
              f"{controls + name_controls + grid_controls + key_controls} failure controls")


if __name__ == "__main__":
    main()
