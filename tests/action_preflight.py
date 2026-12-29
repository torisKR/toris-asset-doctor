"""Exercise the actual source-build action wrapper and hosted composite outputs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
ACTION = SOURCE / ".github/actions/preflight"
HOSTED_ROOT = "-ci assets $(literal)"
BINARY = SOURCE / "target/release" / (
    "toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor"
)


def direct(cwd, root, fmt, required, options):
    args = [str(BINARY), "scan", f"--{fmt}"]
    if required:
        args.append("--require-assets")
    args.extend(options)
    return subprocess.run([*args, "--", root], cwd=cwd, capture_output=True, check=False)


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def run_wrapper_cases():
    with tempfile.TemporaryDirectory(prefix="asset-workflow-") as name:
        sandbox = Path(name)
        workspace = sandbox / "Caller project with spaces"
        temp = sandbox / "Runner temporary files"
        workspace.mkdir()
        temp.mkdir()
        # The root is a literal path, not a shell program or a CLI option.
        literal_root = "-Assets $(literal)"
        shutil.copytree(SOURCE / "examples/demo/clean", workspace / literal_root)
        (workspace / "empty").mkdir()
        shutil.copytree(SOURCE / "examples/demo/oversized", workspace / "non-power-of-two")
        mixed = workspace / "mixed formats"
        mixed.mkdir()
        shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", mixed / "gem.png")
        shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", mixed / "atlas.webp")
        # A caller may have an app-specific cross-compilation Cargo config.
        (workspace / ".cargo").mkdir()
        (workspace / ".cargo/config.toml").write_text('[build]\ntarget = "inapplicable-app-target"\n')
        before = snapshot(workspace)
        cases = [
            (literal_root, "summary", "true", ["--aspect-ratio", "1:1"], 0),
            (literal_root, "json", "true", ["--max-edge-pixels", "1"], 1),
            (literal_root, "json", "true", ["--max-entries", "1"], 2),
            (literal_root, "html", "true", ["--webp", "--jpeg"], 0),
            ("empty", "summary", "true", [], 1),
            ("empty", "summary", "false", [], 0),
            ("missing", "json", "true", [], 2),
            (literal_root, "json", "true", ["--max-edge-pixels", "1; literal"], 2),
            (str(workspace / literal_root), "json", "true", [], 0),
            # New native policies: explicit conflict and selected-format count.
            (literal_root, "summary", "false", ["--min-assets", "2", "--power-of-two"], 0),
            (literal_root, "json", "false", ["--min-assets", "3"], 1),
            (literal_root, "json", "true", ["--min-assets", "2"], 2),
            ("non-power-of-two", "json", "true", ["--max-edge-pixels", "8192", "--power-of-two"], 1),
            ("mixed formats", "json", "false", ["--webp", "--min-assets", "2", "--power-of-two"], 0),
            (literal_root, "json", "false", ["--max-entries", "1", "--min-assets", "1"], 2),
            (literal_root, "summary", "true", ["--html"], 2),
            # Direct CLI dimensions reports are not action report formats.
            (literal_root, "summary", "true", ["--dimensions"], 2),
            (literal_root, "dimensions", "true", [], 2),
            (literal_root, "invalid", "true", [], 2),
            (literal_root, "summary", "invalid", [], 2),
            ("", "summary", "true", [], 2),
        ]
        for i, (root, fmt, required, options, expected) in enumerate(cases):
            output = sandbox / f"outputs-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target",
                       ASSET_DOCTOR_ROOT=root, ASSET_DOCTOR_FORMAT=fmt,
                       ASSET_DOCTOR_REQUIRE=required, ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            before_temp = set(temp.iterdir())
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace, env=env,
                                  capture_output=True, check=False)
            assert proc.returncode == 0, (i, proc.returncode, proc.stderr)
            if "--dimensions" in options or fmt == "dimensions":
                # Fail before building/running the scanner or creating reports.
                assert set(temp.iterdir()) == before_temp
                assert b"report-format" in proc.stderr
            outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert outputs["exit-code"] == str(expected), (i, outputs, proc.stderr)
            if i < 15:
                actual = direct(workspace, root, fmt, required == "true", options)
                assert actual.returncode == expected, (i, actual.stderr)
                if "--min-assets" in options and required == "true":
                    assert b"Choose either --min-assets or --require-assets" in actual.stderr
                    assert b"Choose either --min-assets or --require-assets" in proc.stderr
                if fmt == "json" and "--min-assets" in options and expected == 1:
                    assert [issue["code"] for issue in json.loads(actual.stdout)["issues"]] == ["ASSET_INVENTORY_SMALL"]
                if root == "non-power-of-two":
                    assert [issue["code"] for issue in json.loads(actual.stdout)["issues"]] == ["PNG_DIMENSION_NOT_POWER_OF_TWO"]
                if "--min-assets" in options and "--max-entries" in options:
                    assert "ASSET_INVENTORY_SMALL" not in [issue["code"] for issue in json.loads(actual.stdout)["issues"]]
                if actual.stdout:
                    report = Path(outputs["report-path"])
                    assert report.is_absolute() and report.resolve().is_relative_to(temp.resolve())
                    assert report.read_bytes() == actual.stdout, i
                    assert proc.stdout == (actual.stdout if fmt == "summary" else b""), i
                else:
                    assert "report-path" not in outputs, (i, outputs)
            else:
                assert "report-path" not in outputs and not proc.stdout, (i, outputs)
            assert snapshot(workspace) == before, i
        # Actual Cargo failure (not a fake scanner result) must also leave no report.
        output = sandbox / "build-failure-output"
        env.update(GITHUB_OUTPUT=str(output), ASSET_DOCTOR_ROOT=literal_root,
                   ASSET_DOCTOR_FORMAT="summary", ASSET_DOCTOR_REQUIRE="true",
                   ASSET_DOCTOR_OPTIONS="", RUSTC=str(sandbox / "no-such-compiler"))
        proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace, env=env,
                              capture_output=True, check=False)
        assert proc.returncode == 0 and output.read_text().splitlines() == ["exit-code=2"]
        assert b"offline source build failed" in proc.stderr
        assert snapshot(workspace) == before
        print(f"{len(cases) + 1} wrapper cases passed; reports and caller files verified.")



def run_max_assets_wrapper_cases():
    """Exercise new count policy through the unchanged literal source wrapper."""
    with tempfile.TemporaryDirectory(prefix="asset-workflow-count-") as name:
        sandbox = Path(name)
        workspace = sandbox / "Caller project"
        temp = sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        root = "-Count assets"
        shutil.copytree(SOURCE / "examples/demo/clean", workspace / root)
        (workspace / "empty").mkdir()
        mixed = workspace / "mixed"
        mixed.mkdir()
        gem = SOURCE / "examples/demo/clean/gem.png"
        shutil.copyfile(gem, mixed / "gem.png")
        shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", mixed / "atlas.webp")
        partial = workspace / "partial"
        (partial / "z-child").mkdir(parents=True)
        shutil.copyfile(gem, partial / "a.png")
        shutil.copyfile(gem, partial / "b.png")
        shutil.copyfile(gem, partial / "z-child/c.png")
        before = snapshot(workspace)
        # Required remains compatible with maximum alone. An explicit
        # inclusive range instead chooses require-assets false.
        cases = [
            (root, "summary", True, ["--max-assets", "2"], 0, None, None),
            (root, "json", True, ["--max-assets", "1"], 1,
             ["ASSET_INVENTORY_LARGE"], None),
            ("mixed", "json", True, ["--webp", "--max-assets", "1"], 1,
             ["ASSET_INVENTORY_LARGE"], None),
            (root, "json", False, ["--min-assets", "2", "--max-assets", "2"], 0, [], None),
            (root, "json", False, ["--min-assets", "3", "--max-assets", "2"], 2,
             None, b"--min-assets (3) cannot exceed --max-assets (2)."),
            (root, "json", True, ["--max-assets", "3", "--max-entries", "2"], 2,
             None, b"--max-assets (3) cannot exceed the effective --max-entries (2)."),
            ("partial", "json", True, ["--max-assets", "1", "--max-entries", "3"], 2,
             ["SCAN_ENTRY_LIMIT"], None),
            ("empty", "json", True, ["--max-assets", "1"], 1,
             ["ASSET_INVENTORY_EMPTY"], None),
            ("empty", "json", False, ["--max-assets", "1"], 0, [], None),
        ]
        for i, (path, fmt, required, options, expected, codes, usage_error) in enumerate(cases):
            output = sandbox / f"max-outputs-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=path,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE=str(required).lower(),
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            actual = direct(workspace, path, fmt, required, options)
            assert proc.returncode == 0, (i, proc.returncode, proc.stderr)
            outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert outputs["exit-code"] == str(expected) and actual.returncode == expected, (i, outputs)
            if usage_error is not None:
                assert usage_error in actual.stderr and usage_error in proc.stderr
                assert not actual.stdout and "report-path" not in outputs and not proc.stdout
            else:
                report_path = Path(outputs["report-path"])
                assert report_path.is_absolute() and report_path.resolve().is_relative_to(temp.resolve())
                assert report_path.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt == "summary" else b"")
                if codes is not None:
                    report = json.loads(actual.stdout)
                    assert report["complete"] == (expected != 2)
                    assert [issue["code"] for issue in report["issues"]] == codes, (i, report)
                    if path == "partial":
                        # Observed subset already exceeds the configured upper
                        # bound, yet the complete-only verdict is suppressed.
                        assert len(report["assets"]) == 2
            assert snapshot(workspace) == before, i
        print(f"{len(cases)} extra maximum-inventory wrapper cases passed; exact CLI reports and statuses.")


def run_lowercase_paths_wrapper_cases():
    """Use the actual source action with the optional relative-path convention."""
    with tempfile.TemporaryDirectory(prefix="asset-workflow-naming-") as name:
        sandbox = Path(name)
        workspace = sandbox / "Caller project"
        temp = sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        clean = workspace / "Upper Root"
        clean.mkdir()
        mixed = workspace / "mixed"
        (mixed / "UI").mkdir(parents=True)
        partial = workspace / "partial"
        (partial / "z-child").mkdir(parents=True)
        gem = SOURCE / "examples/demo/clean/gem.png"
        for path in (clean / "hero.png", mixed / "UI/item.png",
                     partial / "A.png", partial / "z-child/B.png"):
            shutil.copyfile(gem, path)
        shutil.copyfile(SOURCE / "tests/fixtures/jpeg/orientation-6.jpg", mixed / "photo.JPG")
        shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", mixed / "Atlas.webp")
        before = snapshot(workspace)
        flag = "--lowercase-paths"
        cases = [
            ("Upper Root", "summary", [flag], 0, None, None),
            ("mixed", "json", [flag], 1, ["PNG_PATH_ASCII_UPPERCASE"], None),
            ("mixed", "json", [flag, "--jpeg", "--webp"], 1,
             ["PNG_PATH_ASCII_UPPERCASE", "JPEG_PATH_ASCII_UPPERCASE", "WEBP_PATH_ASCII_UPPERCASE"], None),
            ("partial", "json", [flag, "--max-entries", "2"], 2,
             ["PNG_PATH_ASCII_UPPERCASE", "SCAN_ENTRY_LIMIT"], None),
            ("mixed", "json", [flag, flag], 2, None, b"Duplicate option"),
        ]
        for i, (root, fmt, options, expected, codes, usage_error) in enumerate(cases):
            output = sandbox / f"naming-outputs-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=root,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE="true",
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            actual = direct(workspace, root, fmt, True, options)
            assert proc.returncode == 0 and actual.returncode == expected
            outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert outputs["exit-code"] == str(expected)
            if usage_error is not None:
                assert usage_error in actual.stderr and usage_error in proc.stderr
                assert not actual.stdout and not proc.stdout and "report-path" not in outputs
            else:
                report_path = Path(outputs["report-path"])
                assert report_path.is_absolute() and report_path.resolve().is_relative_to(temp.resolve())
                assert report_path.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt == "summary" else b"")
                if codes is not None:
                    report = json.loads(actual.stdout)
                    assert report["complete"] == (expected != 2)
                    assert sorted(issue["code"] for issue in report["issues"]) == sorted(codes)
                    if root == "partial":
                        assert len(report["assets"]) == 1
            assert snapshot(workspace) == before, i
        print(f"{len(cases)} extra lowercase-path wrapper cases passed; exact CLI reports and statuses.")


def run_required_format_wrapper_cases():
    """Check the new typed value through the existing literal source wrapper."""
    with tempfile.TemporaryDirectory(prefix="asset-workflow-format-") as name:
        sandbox = Path(name)
        workspace, temp = sandbox / "Caller project", sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        root = "-Required assets"
        shutil.copytree(SOURCE / "examples/demo/clean", workspace / root)
        (workspace / "empty").mkdir()
        (workspace / "mixed").mkdir()
        (workspace / "partial" / "z-child").mkdir(parents=True)
        (workspace / "naming" / "z-child").mkdir(parents=True)
        gem = SOURCE / "examples/demo/clean/gem.png"
        jpeg = SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"
        webp = SOURCE / "tests/fixtures/webp/aligned.webp"
        for target, payload in (("mixed/tile.png", gem), ("mixed/photo.jpg", jpeg),
                                ("mixed/atlas.webp", webp), ("partial/a.png", gem),
                                ("partial/z-child/b.jpg", jpeg), ("naming/A.png", gem),
                                ("naming/z-child/b.jpg", jpeg)):
            shutil.copyfile(payload, workspace / target)
        before = snapshot(workspace)
        missing = "ASSET_REQUIRED_FORMAT_MISSING"
        cases = [
            (root, "summary", True, ["--require-format", "png"], 0, None, None),
            ("mixed", "json", True, ["--require-format", "jpeg", "--jpeg"], 0, [], None),
            ("mixed", "json", False, ["--webp", "--require-format", "webp", "--min-assets", "2"], 0, [], None),
            (root, "json", True, ["--webp", "--require-format", "webp"], 1, [missing], None),
            (root, "html", True, ["--jpeg", "--require-format", "jpeg"], 1, None, None),
            ("empty", "json", True, ["--require-format", "png"], 1, ["ASSET_INVENTORY_EMPTY", missing], None),
            ("partial", "json", True, ["--jpeg", "--require-format", "jpeg", "--max-entries", "2"], 2,
             ["SCAN_ENTRY_LIMIT"], None),
            (root, "json", True, ["--require-format", "webp"], 2, None, b"--require-format webp needs --webp"),
            (root, "json", True, ["--require-format", "PNG"], 2, None, b"--require-format needs exactly one"),
            ("naming", "json", True, ["--webp", "--lowercase-paths", "--require-format", "webp"], 1,
             [missing, "PNG_PATH_ASCII_UPPERCASE"], None),
            ("naming", "json", True, ["--jpeg", "--lowercase-paths", "--require-format", "jpeg"], 1,
             ["PNG_PATH_ASCII_UPPERCASE"], None),
            ("naming", "json", True, ["--jpeg", "--lowercase-paths", "--require-format", "jpeg", "--max-entries", "2"], 2,
             ["PNG_PATH_ASCII_UPPERCASE", "SCAN_ENTRY_LIMIT"], None),
        ]
        for i, (path, fmt, required, options, expected, codes, usage_error) in enumerate(cases):
            output = sandbox / f"format-outputs-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=path,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE=str(required).lower(),
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            actual = direct(workspace, path, fmt, required, options)
            assert proc.returncode == 0 and actual.returncode == expected, (i, proc.stderr, actual.stderr)
            outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert outputs["exit-code"] == str(expected)
            if usage_error is not None:
                assert usage_error in actual.stderr and usage_error in proc.stderr
                assert not actual.stdout and "report-path" not in outputs and not proc.stdout
            else:
                report_path = Path(outputs["report-path"])
                assert report_path.is_absolute() and report_path.resolve().is_relative_to(temp.resolve())
                assert report_path.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt == "summary" else b"")
                if codes is not None:
                    report = json.loads(actual.stdout)
                    assert report["complete"] == (expected != 2)
                    assert [issue["code"] for issue in report["issues"]] == codes, (i, report)
            assert snapshot(workspace) == before, i
        print(f"{len(cases)} extra selected-format wrapper cases passed; exact CLI reports and statuses.")


def run_format_total_bytes_wrapper_cases():
    with tempfile.TemporaryDirectory(prefix="asset-workflow-format-bytes-") as name:
        sandbox = Path(name)
        workspace, temp = sandbox / "Caller project", sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        literal = "-Assets $(literal)"
        shutil.copytree(SOURCE / "examples/demo/clean", workspace / literal)
        mixed = workspace / "mixed"
        mixed.mkdir()
        partial = workspace / "partial"
        (partial / "z-child").mkdir(parents=True)
        fixtures = SOURCE / "tests/fixtures"
        gem = SOURCE / "examples/demo/clean/gem.png"
        jpeg = fixtures / "jpeg/orientation-6.jpg"
        webp = fixtures / "webp/aligned.webp"
        for target, payload in (("mixed/tile.png", gem), ("mixed/photo.jpg", jpeg),
                                ("mixed/sheet.webp", webp), ("partial/a.png", gem),
                                ("partial/z-child/late.jpg", jpeg)):
            shutil.copyfile(payload, workspace / target)
        before = snapshot(workspace)
        flag = "--max-format-total-file-bytes"
        code = "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE"
        cases = [
            (literal, "json", ["--jpeg", "--webp", flag, "png:1"], 1, [code]),
            ("mixed", "json", [flag, f"jpeg:{jpeg.stat().st_size}", "--jpeg"], 0, []),
            ("mixed", "json", ["--webp", flag, f"webp:{webp.stat().st_size - 1}"], 1, [code]),
            ("mixed", "summary", ["--jpeg", "--webp", flag, f"png:{gem.stat().st_size}"], 0, None),
            ("mixed", "html", ["--jpeg", "--max-total-file-bytes", "1", flag, f"jpeg:{jpeg.stat().st_size}"], 1, None),
            (literal, "json", ["--webp", flag, "webp:1", "--require-format", "webp"], 1, ["ASSET_REQUIRED_FORMAT_MISSING"]),
            ("partial", "json", ["--jpeg", "--max-entries", "2", flag, "png:1"], 2, ["SCAN_ENTRY_LIMIT"]),
            (literal, "json", [flag, "jpeg:1"], 2, None),
            (literal, "json", [flag, "png:0"], 2, None),
            (literal, "json", [flag, "png:1", flag, "png:2"], 2, None),
        ]
        for i, (root, fmt, options, expected, codes) in enumerate(cases):
            output = sandbox / f"format-byte-output-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=root,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE="true",
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace, env=env,
                                  capture_output=True, check=False)
            actual = direct(workspace, root, fmt, True, options)
            assert proc.returncode == 0 and actual.returncode == expected, (i, proc.stderr, actual.stderr)
            outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert outputs["exit-code"] == str(expected)
            if not actual.stdout:
                assert expected == 2 and actual.stderr and "report-path" not in outputs and not proc.stdout
            else:
                report = Path(outputs["report-path"])
                assert report.is_absolute() and report.resolve().is_relative_to(temp.resolve())
                assert report.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt == "summary" else b"")
                if codes is not None:
                    payload = json.loads(actual.stdout)
                    assert payload["complete"] == (expected != 2)
                    assert [issue["code"] for issue in payload["issues"]] == codes
            assert snapshot(workspace) == before
        print(f"{len(cases)} selected-format byte-budget wrapper cases passed; exact CLI reports and statuses.")


def run_totals_wrapper_cases():
    """New opt-in compact totals, identical to direct CLI; old controls remain."""
    with tempfile.TemporaryDirectory(prefix="asset-workflow-totals-") as name:
        sandbox = Path(name)
        workspace = sandbox / "Caller project"
        temp = sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        root = "-Totals assets $(literal)"
        mixed = workspace / root
        mixed.mkdir()
        gem = SOURCE / "examples/demo/clean/gem.png"
        shutil.copyfile(gem, mixed / "secret-sprite.png")
        shutil.copyfile(SOURCE / "tests/fixtures/jpeg/orientation-6.jpg", mixed / "secret-photo.JPG")
        shutil.copyfile(SOURCE / "tests/fixtures/webp/aligned.webp", mixed / "secret-atlas.webp")
        (workspace / "empty").mkdir()
        partial = workspace / "partial"
        (partial / "z-child").mkdir(parents=True)
        shutil.copyfile(gem, partial / "a.png")
        shutil.copyfile(gem, partial / "z-child/b.png")
        (workspace / ".cargo").mkdir()
        (workspace / ".cargo/config.toml").write_text('[build]\ntarget = "inapplicable-app-target"\n')
        before = snapshot(workspace)
        before_times = {p.relative_to(workspace): p.stat().st_mtime_ns
                        for p in workspace.rglob("*") if p.is_file()}

        def unchanged():
            assert snapshot(workspace) == before
            assert {p.relative_to(workspace): p.stat().st_mtime_ns
                    for p in workspace.rglob("*") if p.is_file()} == before_times

        def wrapper(label, path, fmt, required, options, crlf=False, extra=None):
            output = sandbox / ("totals-" + label)
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=path,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE=required,
                       ASSET_DOCTOR_OPTIONS=("\r\n".join(options)+"\r\n") if crlf else "\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            if extra:
                env.update(extra)
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            assert proc.returncode == 0, (label, proc)
            lines = output.read_text().splitlines()
            outputs = dict(line.split("=", 1) for line in lines)
            assert len(lines) == len(outputs) and set(outputs) <= {"exit-code", "report-path"}
            unchanged()
            return proc, outputs

        selected = ["--jpeg", "--webp"]
        cases = [
            ("clean", root, True, selected + ["--require-format", "webp"], 0),
            ("findings", root, True, selected + ["--max-image-pixels", "1"], 1),
            ("incomplete", "partial", True, selected + [
                "--max-entries", "2", "--max-total-file-bytes", "1",
                "--require-format", "webp"], 2),
            ("empty-required", "empty", True, selected, 1),
            ("empty-optional", "empty", False, selected, 0),
            ("fatal-root", "missing", True, [], 2),
            ("bad-option", root, True, ["--max-file-bytes", "1; literal"], 2),
        ]
        for label, path, required, options, status in cases:
            proc, outputs = wrapper(label, path, "totals", str(required).lower(), options,
                                    crlf=(label == "clean"))
            actual = direct(workspace, path, "totals", required, options)
            assert actual.returncode == status and outputs["exit-code"] == str(status), (label, proc)
            if not actual.stdout:
                assert status == 2
                assert outputs == {"exit-code": "2"} and not proc.stdout
                assert actual.stderr and actual.stderr in proc.stderr, {
                    "fixture": label,
                    "direct_status": actual.returncode, "wrapper_status": proc.returncode,
                    "direct_stderr_bytes": len(actual.stderr), "wrapper_stderr_bytes": len(proc.stderr),
                    "scanner_diagnostic": b"toris-asset-doctor:" in proc.stderr,
                    "preflight_diagnostic": b"Asset Doctor preflight:" in proc.stderr,
                    "source_build_failed": b"offline source build failed." in proc.stderr,
                    "host_target_failed": b"could not identify the native Rust target." in proc.stderr,
                    "runner_temp_failed": (b"could not locate the runner temporary directory." in proc.stderr
                                           or b"could not create temporary report directory." in proc.stderr),
                }
                continue
            report = Path(outputs["report-path"])
            assert report.is_absolute() and report.resolve().is_relative_to(temp.resolve())
            assert report.name == "report.txt" and report.read_bytes() == proc.stdout == actual.stdout
            assert not actual.stderr
            model = direct(workspace, path, "json", required, options)
            assert model.returncode == status and not model.stderr
            decoded = json.loads(model.stdout)
            labels = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
            assets = decoded["assets"]
            formats = decoded.get("selected_formats", ["png"])

            def row(label, subset):
                return (f"{label}: {len(subset)} record(s); {sum(a['bytes'] for a in subset)} file bytes; "
                        f"{sum(a['width']*a['height'] for a in subset)} encoded pixels.").encode()

            for fmt in formats:
                assert row("  " + labels[fmt], [a for a in assets if a.get("format", "png") == fmt]) in actual.stdout
            assert row("Total observed", assets) in actual.stdout
            errors = sum(issue["severity"] == "error" for issue in decoded["issues"])
            assert f"{errors} error(s), {len(decoded['issues'])-errors} warning(s)".encode() in actual.stdout
            assert (b"Status: complete." if decoded["complete"] else
                    b"Status: incomplete (observed subset only; not exhaustive).") in actual.stdout
            assert b"secret-" not in actual.stdout
        # Report-format is the only way to select totals. Reject other output
        # modes and help before making a temporary build/report directory.
        controls = [(fmt, ["--totals"]) for fmt in ("summary", "json", "html", "totals")]
        controls += [("totals", [option]) for option in ("--summary", "--json", "--html", "--dimensions", "--help", "--require-assets")]
        for i, (fmt, options) in enumerate(controls):
            temp_before = set(temp.iterdir())
            proc, outputs = wrapper(f"format-control-{i}", root, fmt, "true", options)
            assert outputs == {"exit-code": "2"} and not proc.stdout
            assert b"scan-options cannot set the root, help/version, report-format or require-assets." in proc.stderr
            assert set(temp.iterdir()) == temp_before
        for i, fmt in enumerate(("Totals", "totals ", "dimensions")):
            temp_before = set(temp.iterdir())
            proc, outputs = wrapper(f"bad-format-{i}", root, fmt, "true", [])
            assert outputs == {"exit-code": "2"} and not proc.stdout
            assert b"report-format must be summary, totals, json or html." in proc.stderr
            assert set(temp.iterdir()) == temp_before
        temp_before = set(temp.iterdir())
        proc, outputs = wrapper("bad-require", root, "totals", "invalid", [])
        assert outputs == {"exit-code": "2"} and not proc.stdout
        assert b"require-assets must be true or false." in proc.stderr
        assert set(temp.iterdir()) == temp_before
        proc, outputs = wrapper("missing-root", "", "totals", "true", [])
        assert outputs == {"exit-code": "2"} and not proc.stdout
        assert b"root is required." in proc.stderr
        assert set(temp.iterdir()) == temp_before
        proc, outputs = wrapper("build-failure", root, "totals", "true", [],
                                extra={"RUSTC": str(sandbox / "no-such-compiler")})
        assert outputs == {"exit-code": "2"} and not proc.stdout
        assert b"offline source build failed" in proc.stderr
        unchanged()
        print(f"{len(cases)} totals scanner cases and {len(controls)+6} wrapper controls passed; exact saved/logged reports, CLI statuses, caller unchanged.")


def run_unique_filename_wrapper_cases():
    with tempfile.TemporaryDirectory(prefix="asset-workflow-filenames-") as name:
        sandbox = Path(name).resolve()
        workspace, temp = sandbox / "Caller project", sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        root = "-Flat assets $(literal)"
        for folder in ("a", "b", "z/deep"):
            (workspace / root / folder).mkdir(parents=True)
        for folder in ("a", "b"):
            for dest, fixture in (
                ("tile.png", SOURCE / "examples/demo/clean/gem.png"),
                ("photo.jpg", SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"),
                ("atlas.webp", SOURCE / "tests/fixtures/webp/aligned.webp"),
            ):
                shutil.copyfile(fixture, workspace / root / folder / dest)
        shutil.copyfile(SOURCE / "examples/demo/clean/gem.png", workspace / root / "z/deep/late.png")
        before = snapshot(workspace)
        flag = "--require-unique-filenames"
        cases = [
            ("json", [], 0, 0),
            ("json", [flag], 1, 2),
            ("json", [flag, "--jpeg", "--webp"], 1, 6),
            ("totals", [flag, "--webp", "--max-format-total-file-bytes", "webp:1"], 1, None),
            ("html", [flag, "--max-depth", "1"], 2, None),
            ("json", [flag, "--max-depth", "1"], 2, 0),
            ("json", [flag, flag], 2, None),
        ]
        for i, (fmt, options, status, count) in enumerate(cases):
            output = sandbox / f"filename-output-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=root,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE="true",
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            actual = direct(workspace, root, fmt, True, options)
            assert proc.returncode == 0 and actual.returncode == status, (i, proc.stderr, actual.stderr)
            values = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert values["exit-code"] == str(status)
            if actual.stdout:
                path = Path(values["report-path"])
                assert path.is_absolute() and path.resolve().is_relative_to(temp.resolve())
                assert path.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt in ("summary", "totals") else b"")
                if count is not None:
                    report = json.loads(actual.stdout)
                    assert sum(x["code"] == "ASSET_FILENAME_COLLISION" for x in report["issues"]) == count
            else:
                assert status == 2 and values == {"exit-code": "2"} and not proc.stdout
                assert actual.stderr and actual.stderr in proc.stderr
            assert snapshot(workspace) == before
        print(f"{len(cases)} unique-filename wrapper cases passed; exact CLI reports and statuses.")


def run_grid_capacity_wrapper_cases():
    with tempfile.TemporaryDirectory(prefix="asset-workflow-grid-") as name:
        sandbox = Path(name).resolve()
        workspace, temp = sandbox / "Caller project", sandbox / "Runner temp"
        workspace.mkdir()
        temp.mkdir()
        root = "-Sheets $(literal)"
        (workspace / root / "z/deep").mkdir(parents=True)
        for dest, fixture in (
            ("a-small.png", SOURCE / "examples/demo/clean/gem.png"),
            ("b-big.png", SOURCE / "examples/demo/clean/tile.png"),
            ("c-photo.jpg", SOURCE / "tests/fixtures/jpeg/orientation-6.jpg"),
            ("d-atlas.webp", SOURCE / "tests/fixtures/webp/aligned.webp"),
            ("e-misaligned.jpg", SOURCE / "tests/fixtures/jpeg/baseline-exif.jpg"),
            ("z/deep/late.png", SOURCE / "examples/demo/clean/tile.png"),
        ):
            shutil.copyfile(fixture, workspace / root / dest)
        before = snapshot(workspace)
        flag = "--max-grid-cells"
        grid = ["--dimension-multiple", "8x4"]
        cases = [
            ("json", grid + [flag, "32"], 0, 0),
            ("json", grid + [flag, "8"], 1, 2),
            ("json", ["--jpeg", "--webp", flag, "8"] + grid, 1, 4),
            ("totals", grid + [flag, "8", "--require-unique-filenames", "--max-format-total-file-bytes", "png:1"], 1, None),
            ("html", grid + [flag, "8", "--max-depth", "1"], 2, None),
            ("json", grid + [flag, "8", "--max-depth", "1"], 2, 1),
            ("json", grid + [flag, "8", "--max-relative-path-bytes", "9"], 1, 2),
            ("json", grid + [flag, "8", "--max-relative-path-bytes", "9", "--max-depth", "1"], 2, 1),
            ("totals", grid + [flag, "8", "--max-relative-path-bytes", "9"], 1, None),
            ("json", [flag, "8"], 2, None),
            ("json", grid + [flag, "8", flag, "8"], 2, None),
        ]
        for i, (fmt, options, status, count) in enumerate(cases):
            output = sandbox / f"grid-output-{i}"
            env = dict(os.environ, GITHUB_OUTPUT=str(output), GITHUB_WORKSPACE=str(workspace),
                       RUNNER_TEMP=str(temp), ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                       CARGO_BUILD_TARGET="inapplicable-app-target", ASSET_DOCTOR_ROOT=root,
                       ASSET_DOCTOR_FORMAT=fmt, ASSET_DOCTOR_REQUIRE="true",
                       ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name == "nt":
                env["RUNNER_OS"] = "Windows"
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace,
                                  env=env, capture_output=True, check=False)
            actual = direct(workspace, root, fmt, True, options)
            assert proc.returncode == 0 and actual.returncode == status, (i, proc.stderr, actual.stderr)
            values = dict(line.split("=", 1) for line in output.read_text().splitlines())
            assert values["exit-code"] == str(status)
            if actual.stdout:
                path = Path(values["report-path"])
                assert path.is_absolute() and path.resolve().is_relative_to(temp.resolve())
                assert path.read_bytes() == actual.stdout
                assert proc.stdout == (actual.stdout if fmt in ("summary", "totals") else b"")
                if count is not None:
                    report = json.loads(actual.stdout)
                    assert sum(x["code"] == "ASSET_GRID_CELL_COUNT_LARGE" for x in report["issues"]) == count
                    if "--max-relative-path-bytes" in options:
                        observed = [x["path"] for x in report["issues"]
                                    if x["code"] == "ASSET_RELATIVE_PATH_BYTES_LARGE"]
                        assert observed == sorted(a["path"] for a in report["assets"]
                                                  if len(a["path"].encode("utf-8")) > 9)
            else:
                assert status == 2 and values == {"exit-code": "2"} and not proc.stdout
                assert actual.stderr and actual.stderr in proc.stderr, (
                    i, len(actual.stderr), len(proc.stderr), b"offline source build failed." in proc.stderr
                )
            assert snapshot(workspace) == before
        print(f"{len(cases)} grid-capacity wrapper cases passed; exact CLI reports and statuses.")


def run_relative_key_budget_wrapper_cases():
    with tempfile.TemporaryDirectory(prefix="asset-workflow-relative-key-") as name:
        sandbox=Path(name).resolve()
        workspace,temp=sandbox/"Caller project",sandbox/"Runner temp"
        workspace.mkdir();temp.mkdir()
        root="-Assets $(literal)"
        for dest,fixture in (
            ("a/漢.png",SOURCE/"examples/demo/clean/gem.png"),
            ("b/🙂.png",SOURCE/"examples/demo/clean/gem.png"),
            ("c/写真.jpg",SOURCE/"tests/fixtures/jpeg/orientation-6.jpg"),
            ("d/絵.webp",SOURCE/"tests/fixtures/webp/aligned.webp"),
            ("z/deep/late.png",SOURCE/"examples/demo/clean/tile.png"),
        ):
            path=workspace/root/dest;path.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(fixture,path)
        before=snapshot(workspace)
        flag="--max-relative-path-bytes"
        cases=[
            ("json",[flag,"18446744073709551615"],0,0),
            ("json",[flag,"9"],1,2),
            ("json",[flag,"9","--jpeg","--webp"],1,4),
            ("totals",[flag,"9","--require-unique-filenames","--max-format-total-file-bytes","png:1"],1,None),
            ("html",[flag,"9","--max-depth","1"],2,None),
            ("json",[flag,"9","--max-depth","1"],2,1),
            ("json",[flag,"0"],2,None),
            ("json",[flag,"9",flag,"10"],2,None),
        ]
        for i,(fmt,options,status,count) in enumerate(cases):
            output=sandbox/f"key-output-{i}"
            env=dict(os.environ,GITHUB_OUTPUT=str(output),GITHUB_WORKSPACE=str(workspace),
                     RUNNER_TEMP=str(temp),ASSET_DOCTOR_ACTION_PATH=str(ACTION),
                     CARGO_BUILD_TARGET="inapplicable-app-target",ASSET_DOCTOR_ROOT=root,
                     ASSET_DOCTOR_FORMAT=fmt,ASSET_DOCTOR_REQUIRE="true",
                     ASSET_DOCTOR_OPTIONS="\n".join(options))
            if os.name=="nt":env["RUNNER_OS"]="Windows"
            proc=subprocess.run(["bash",str(ACTION/"preflight.sh")],cwd=workspace,
                                env=env,capture_output=True,check=False)
            actual=direct(workspace,root,fmt,True,options)
            assert proc.returncode==0 and actual.returncode==status,(i,proc.stderr,actual.stderr)
            values=dict(line.split("=",1) for line in output.read_text().splitlines())
            assert values["exit-code"]==str(status)
            if actual.stdout:
                path=Path(values["report-path"])
                assert path.is_absolute() and path.resolve().is_relative_to(temp.resolve())
                assert path.read_bytes()==actual.stdout
                assert proc.stdout==(actual.stdout if fmt in ("summary","totals") else b"")
                if count is not None:
                    doc=json.loads(actual.stdout)
                    assert sum(i["code"]=="ASSET_RELATIVE_PATH_BYTES_LARGE" for i in doc["issues"])==count
            else:
                assert status==2 and values=={"exit-code":"2"} and not proc.stdout
                assert actual.stderr and actual.stderr in proc.stderr, (
                    i,len(actual.stderr),len(proc.stderr),b"offline source build failed." in proc.stderr
                )
            assert snapshot(workspace)==before
        print(f"{len(cases)} relative-key budget wrapper cases passed; exact CLI reports and statuses.")


def verify_hosted():
    # These values are supplied by the actual composite steps in ci.yml.
    # `outcome` (not `conclusion`) proves expected nonzero gates failed.
    cases = [
        ("CLEAN", HOSTED_ROOT, "summary", False,
         ["--max-edge-pixels", "4096", "--aspect-ratio", "1:1", "--min-assets", "2", "--power-of-two"], 0),
        ("FINDINGS", "examples/demo/oversized", "json", True,
         ["--max-edge-pixels", "8192", "--power-of-two"], 1),
        ("INCOMPLETE", HOSTED_ROOT, "json", True, ["--max-entries", "1"], 2),
        ("REQUIRED_FORMAT", HOSTED_ROOT, "json", True, ["--webp", "--require-format", "webp"], 1),
        ("FORMAT_BYTES", HOSTED_ROOT, "json", True, ["--jpeg", "--webp", "--max-format-total-file-bytes", "png:1"], 1),
        ("TOTALS_CLEAN", HOSTED_ROOT, "totals", True, ["--jpeg", "--webp"], 0),
        ("TOTALS_FINDINGS", "examples/demo/oversized", "totals", True,
         ["--max-edge-pixels", "8192", "--power-of-two"], 1),
        ("TOTALS_INCOMPLETE", HOSTED_ROOT, "totals", True,
         ["--max-entries", "1", "--max-total-file-bytes", "1"], 2),
    ]
    for name, root, fmt, required, options, status in cases:
        assert os.environ[f"ACTION_{name}_OUTCOME"] == ("success" if status == 0 else "failure"), name
        assert os.environ[f"ACTION_{name}_EXIT"] == str(status), name
        path = Path(os.environ[f"ACTION_{name}_REPORT"])
        assert path.is_absolute() and path.resolve().is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve()), name
        expected = direct(SOURCE, root, fmt, required, options)
        assert expected.returncode == status and path.read_bytes() == expected.stdout, name
        if fmt == "json":
            report = json.loads(path.read_text(encoding="utf-8"))
            assert report["complete"] == (status != 2), name
            if name == "FINDINGS":
                assert [issue["code"] for issue in report["issues"]] == ["PNG_DIMENSION_NOT_POWER_OF_TWO"]
            if name == "REQUIRED_FORMAT":
                assert [issue["code"] for issue in report["issues"]] == ["ASSET_REQUIRED_FORMAT_MISSING"]
                assert report["selected_formats"] == ["png", "webp"]
                assert len(report["assets"]) == 2
            if name == "FORMAT_BYTES":
                assert report["selected_formats"] == ["png", "jpeg", "webp"]
                assert len(report["assets"]) == 2
                assert [issue["code"] for issue in report["issues"]] == ["ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE"]
                total = sum(a["bytes"] for a in report["assets"] if a["format"] == "png")
                assert total > 1 and f"total {total} bytes on disk" in report["issues"][0]["message"]
        if fmt == "totals":
            assert path.name == "report.txt" and not expected.stderr
            assert b"Total observed:" in expected.stdout
            marker = (b"Status: incomplete (observed subset only; not exhaustive)."
                      if status == 2 else b"Status: complete.")
            assert marker in expected.stdout
            if name == "TOTALS_CLEAN":
                assert b"  JPEG: 0 record(s); 0 file bytes; 0 encoded pixels." in expected.stdout
                assert b"  WebP: 0 record(s); 0 file bytes; 0 encoded pixels." in expected.stdout
                assert b"0 error(s), 0 warning(s)" in expected.stdout
            elif name == "TOTALS_FINDINGS":
                assert b"0 error(s), 1 warning(s)" in expected.stdout
    assert snapshot(SOURCE / HOSTED_ROOT) == snapshot(SOURCE / "examples/demo/clean")
    print(f"{len(cases)} actual hosted composite actions matched the release CLI exactly.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-hosted"]:
        verify_hosted()
    elif sys.argv[1:] == ["--prepare-hosted"]:
        shutil.copytree(SOURCE / "examples/demo/clean", SOURCE / HOSTED_ROOT)
    elif not sys.argv[1:]:
        run_wrapper_cases()
        run_max_assets_wrapper_cases()
        run_lowercase_paths_wrapper_cases()
        run_required_format_wrapper_cases()
        run_format_total_bytes_wrapper_cases()
        run_totals_wrapper_cases()
        run_unique_filename_wrapper_cases()
        run_grid_capacity_wrapper_cases()
        run_relative_key_budget_wrapper_cases()
    else:
        sys.exit("Usage: python tests/action_preflight.py [--prepare-hosted|--verify-hosted]")
