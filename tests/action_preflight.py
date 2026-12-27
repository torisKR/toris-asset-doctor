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
            proc = subprocess.run(["bash", str(ACTION / "preflight.sh")], cwd=workspace, env=env,
                                  capture_output=True, check=False)
            assert proc.returncode == 0, (i, proc.returncode, proc.stderr)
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


def verify_hosted():
    # These values are supplied by the actual composite steps in ci.yml.
    # `outcome` (not `conclusion`) proves expected nonzero gates failed.
    cases = [
        ("CLEAN", HOSTED_ROOT, "summary", False,
         ["--max-edge-pixels", "4096", "--aspect-ratio", "1:1", "--min-assets", "2", "--power-of-two"], 0),
        ("FINDINGS", "examples/demo/oversized", "json", True,
         ["--max-edge-pixels", "8192", "--power-of-two"], 1),
        ("INCOMPLETE", HOSTED_ROOT, "json", True, ["--max-entries", "1"], 2),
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
    assert snapshot(SOURCE / HOSTED_ROOT) == snapshot(SOURCE / "examples/demo/clean")
    print(f"{len(cases)} actual hosted composite actions matched the release CLI exactly.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-hosted"]:
        verify_hosted()
    elif sys.argv[1:] == ["--prepare-hosted"]:
        shutil.copytree(SOURCE / "examples/demo/clean", SOURCE / HOSTED_ROOT)
    elif not sys.argv[1:]:
        run_wrapper_cases()
    else:
        sys.exit("Usage: python tests/action_preflight.py [--prepare-hosted|--verify-hosted]")
