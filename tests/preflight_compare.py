"""Actual two-manifest preflight comparison integration and report-only refusals."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
RUNNER = SOURCE / "examples/ci/preflight_inputs.py"
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", SOURCE / "target"))
DOCTOR = (TARGET / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()
TOTAL_FIELDS = ("asset_count", "file_bytes", "encoded_pixels")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def snapshot(base):
    result = {}
    for path in base.rglob("*"):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            contents = os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            contents = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            contents = None
        result[path.relative_to(base).as_posix()] = (info.st_mode, info.st_mtime_ns, contents)
    return result


def fixture(workspace, stage):
    app = f"App art {stage}/Sprites"
    shared = f"Shared {stage}/Photos and WebP"
    optional = f"Optional {stage}"
    for root in (app, shared, optional):
        (workspace / root).mkdir(parents=True)
    gem = SOURCE / "examples/demo/clean/gem.png"
    tile = SOURCE / "examples/demo/clean/tile.png"
    jpeg = SOURCE / "tests/fixtures/jpeg"
    webp = SOURCE / "tests/fixtures/webp"
    after = stage == "after"
    shutil.copyfile(gem, workspace / app / "same.png")
    shutil.copyfile(tile if after else gem, workspace / app / "changed.png")
    shutil.copyfile(gem, workspace / app / ("added.png" if after else "retired.png"))
    if after:
        shutil.copyfile(tile, workspace / app / "bonus.png")
    shutil.copyfile(gem, workspace / shared / "shared.png")
    shutil.copyfile(jpeg / ("orientation-6.jpg" if after else "orientation-1.jpg"), workspace / shared / "Photo.JPG")
    shutil.copyfile(webp / ("aligned.webp" if after else "simple-lossy.webp"), workspace / shared / "atlas.webp")
    return [
        {"id": "App", "root": app, "options": ["--max-edge-pixels", "16"]},
        {"id": "JPEG", "root": shared, "options": ["--jpeg"]},
        {"id": "Mixed", "root": shared, "options": ["--jpeg", "--webp", "--lowercase-paths"]},
        {"id": "Optional", "root": optional, "require_assets": False},
        # Deliberate overlap: totals are per-root metadata path sums.
        {"id": "Repeat", "root": app, "options": ["--max-edge-pixels", "16"]},
        {"id": "WebP", "root": shared, "options": ["--webp"]},
    ]


def preflight(workspace, jobs, manifest, reports, expected):
    write_json(manifest, {"schema_version": 1, "roots": jobs})
    proc = subprocess.run([sys.executable, str(RUNNER), "--manifest", str(manifest),
                           "--reports-dir", str(reports), "--doctor", str(DOCTOR)],
                          cwd=workspace, capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
    return read_json(reports / "results.json")


def invoke(script, cwd, before, after, expected=0):
    proc = subprocess.run([sys.executable, str(script), str(before), str(after)],
                          cwd=cwd, capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
    if expected == 2:
        assert not proc.stdout and proc.stderr.startswith(b"Cannot compare preflight outputs:"), proc
        return b""
    assert not proc.stderr, proc.stderr
    return proc.stdout


def checked(base, script, cwd, before, after, expected=0):
    prior = snapshot(base)
    result = invoke(script, cwd, before, after, expected)
    assert snapshot(base) == prior, "comparison changed source or report files"
    return result


def raw_totals(reports, root_names):
    total = {key: 0 for key in TOTAL_FIELDS}
    for name in root_names:
        report = read_json(reports / f"root-{name}.json")
        total["asset_count"] += len(report["assets"])
        total["file_bytes"] += sum(a["bytes"] for a in report["assets"])
        total["encoded_pixels"] += sum(a["width"] * a["height"] for a in report["assets"])
    return total


def actual_cases(base):
    tools = base / "fresh comparison scripts"
    tools.mkdir()
    for file in ("compare_inventory.py", "compare_preflight.py"):
        shutil.copyfile(SOURCE / "examples/ci" / file, tools / file)
    script = tools / "compare_preflight.py"
    single = tools / "compare_inventory.py"
    cwd = base / "empty caller"
    cwd.mkdir()
    before_project = base / "before project"
    after_project = base / "after project"
    old_jobs = fixture(before_project, "before")
    new_jobs = fixture(after_project, "after")[::-1]
    before = base / "before reports"
    after = base / "after reports"
    first = preflight(before_project, old_jobs, base / "before manifest.json", before, 1)
    second = preflight(after_project, new_jobs, base / "after manifest.json", after, 1)
    assert [row["id"] for row in first["roots"]] == [row["id"] for row in second["roots"]][::-1]
    names = sorted(row["id"] for row in first["roots"])
    assert all(row["json_matches_status"] is True for index in (first, second) for row in index["roots"])
    assert {row["id"]: row["exit_code"] for row in first["roots"]} == {name: int(name == "Mixed") for name in names}
    assert {row["id"]: row["exit_code"] for row in second["roots"]} == {name: int(name in ("App", "Repeat", "Mixed")) for name in names}
    wire = checked(base, script, cwd, before, after)
    result = json.loads(wire)
    assert result["preflight_comparison_schema_version"] == 1 and result["root_count"] == len(names)
    assert [row["id"] for row in result["roots"]] == names
    for row in result["roots"]:
        name = row["id"]
        # Check every nested result against the already-published single
        # inventory comparison's actual CLI output on the canonical inputs.
        proc = subprocess.run([sys.executable, str(single), str(before / f"root-{name}.json"),
                               str(after / f"root-{name}.json")], cwd=cwd, capture_output=True, check=True, timeout=30)
        assert row["comparison"] == json.loads(proc.stdout)
    old, new = raw_totals(before, names), raw_totals(after, names)
    assert result["before"] == old and result["after"] == new
    assert result["delta"] == {key: new[key] - old[key] for key in TOTAL_FIELDS}
    assert old["asset_count"] == 13 and new["asset_count"] == 15
    assert result["delta"]["asset_count"] == 2  # Same app paths intentionally occur under two IDs.
    rows = {row["id"]: row["comparison"] for row in result["roots"]}
    assert rows["App"] == rows["Repeat"]
    assert rows["Optional"]["before"] == rows["Optional"]["after"] == dict.fromkeys(TOTAL_FIELDS, 0)
    assert rows["JPEG"]["selected_formats"] == ["png", "jpeg"]
    assert rows["WebP"]["selected_formats"] == ["png", "webp"]
    assert rows["Mixed"]["selected_formats"] == ["png", "jpeg", "webp"]
    assert rows["App"]["selected_formats"] == ["png"]
    assert [item["path"] for item in rows["App"]["added"]] == ["added.png", "bonus.png"]
    assert [item["path"] for item in rows["App"]["removed"]] == ["retired.png"]
    assert [item["path"] for item in rows["App"]["metadata_changed"]] == ["changed.png"]
    assert checked(base, script, cwd, before, after) == wire
    inverse = json.loads(checked(base, script, cwd, after, before))
    assert inverse["delta"] == {key: -result["delta"][key] for key in TOTAL_FIELDS}
    same = json.loads(checked(base, script, cwd, before, before))
    assert all(value == 0 for value in same["delta"].values())
    assert not (tools / "__pycache__").exists()

    # Real invalid comparison inputs produced by the actual preflight runner.
    variants = [
        ("changed-id", [dict(row, id="app") if row["id"] == "App" else row for row in new_jobs], 1),
        ("different-scope", [dict(row, options=["--jpeg", "--webp"]) if row["id"] == "WebP" else row for row in new_jobs], 1),
        ("partial", [dict(row, options=["--max-entries", "1"]) if row["id"] == "Repeat" else row for row in new_jobs], 2),
        ("summary", [dict(row, report_format="summary") if row["id"] == "JPEG" else row for row in new_jobs], 1),
    ]
    for label, jobs, code in variants:
        reports = base / f"{label} reports"
        preflight(after_project, jobs, base / f"{label}.json", reports, code)
        checked(base, script, cwd, before, reports, 2)
    return script, cwd, before, after, wire, len(names), len(variants)


def controls(base, script, cwd, before, after, expected_wire):
    parent = base / "invalid output cases"
    parent.mkdir()
    count = 0

    def clone(label):
        target = parent / label
        shutil.copytree(before, target)
        return target, read_json(target / "results.json")

    def rejected(target):
        nonlocal count
        checked(base, script, cwd, target, after, 2)
        count += 1

    def index_case(label, mutate):
        target, index = clone(label)
        value = mutate(index)
        write_json(target / "results.json", index if value is None else value)
        rejected(target)

    def app(index):
        return next(row for row in index["roots"] if row["id"] == "App")

    for label, change in [
        ("bad-version", lambda i: i.update(schema_version=True)),
        ("bad-aggregate", lambda i: i.update(exit_code=0)),
        ("partial-index", lambda i: i.update(exit_code=2)),
        ("empty-index", lambda i: i.update(roots=[])),
        ("extra-index-field", lambda i: i.update(extra=True)),
        ("duplicate-id", lambda i: i["roots"].append(dict(app(i), id="app"))),
        ("non-ascii-id", lambda i: app(i).update(id="한국")),
        ("traversal-id", lambda i: app(i).update(id="../elsewhere")),
        ("bad-root-label", lambda i: app(i).update(root="invalid\0label")),
        ("unexpected-field", lambda i: app(i).update(other=True)),
        ("row-status", lambda i: app(i).update(scanner_exit_code=1)),
        ("boolean-status", lambda i: app(i).update(exit_code=False, scanner_exit_code=False)),
        ("false-validator", lambda i: app(i).update(json_matches_status=False)),
        ("different-format", lambda i: app(i).update(report_format="html")),
        ("wrong-name", lambda i: app(i).update(report="../root-App.json")),
        ("wrong-case-name", lambda i: app(i).update(report="root-app.json")),
        ("absolute-name", lambda i: app(i).update(report=str(before / "root-App.json"))),
        ("wrong-size", lambda i: app(i).update(report_bytes=app(i)["report_bytes"]+1)),
        ("boolean-size", lambda i: app(i).update(report_bytes=True)),
        ("issue-status-contradiction", lambda i: app(i).update(exit_code=1, scanner_exit_code=1)),
    ]:
        index_case(label, change)

    target, index = clone("duplicate-json-index")
    (target / "results.json").write_text('{"schema_version":1,"schema_version":1,"exit_code":1,"roots":'
                                         + json.dumps(index["roots"]) + "}", encoding="utf-8")
    rejected(target)
    target, _ = clone("missing-index")
    (target / "results.json").rename(target / "results.json.tmp")
    rejected(target)
    target, _ = clone("missing-report")
    (target / "root-App.json").unlink()
    rejected(target)
    target, _ = clone("report-directory")
    (target / "root-App.json").unlink()
    (target / "root-App.json").mkdir()
    rejected(target)
    # Index bytes/status may look consistent; validate the actual JSON too.
    for label, mutate in [
        ("incomplete-actual-report", lambda r: r.update(complete=False)),
        ("duplicate-actual-path", lambda r: (r["assets"].append(dict(r["assets"][0])), r.update(entries_seen=r["entries_seen"] + 1))),
        ("wrong-actual-schema", lambda r: r.update(schema_version=2)),
        ("actual-finding-with-zero-status", lambda r: r["issues"].append({"severity": "warning", "code": "CHECK", "path": "", "message": "finding"})),
    ]:
        target, index = clone(label)
        path = target / "root-App.json"
        report = read_json(path)
        mutate(report)
        write_json(path, report)
        app(index)["report_bytes"] = path.stat().st_size
        write_json(target / "results.json", index)
        rejected(target)
    target, index = clone("malformed-actual-json")
    path = target / "root-App.json"
    path.write_bytes(b"not JSON")
    app(index)["report_bytes"] = path.stat().st_size
    write_json(target / "results.json", index)
    rejected(target)
    # A canonical leaf must be an actual regular file, not an alias elsewhere.
    link_count = 0
    target, _ = clone("linked-report")
    path = target / "root-App.json"
    path.unlink()
    try:
        path.symlink_to(before / "root-App.json")
    except OSError:
        if os.name != "nt":
            raise
        print("Windows file symlink creation unavailable; alias controls skipped.")
    else:
        rejected(target)
        link_count += 1
        target, _ = clone("linked-index")
        (target / "results.json").unlink()
        (target / "results.json").symlink_to(before / "results.json")
        rejected(target)
        link_count += 1
        alias = parent / "directory-alias"
        try:
            alias.symlink_to(before, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            print("Windows directory symlink creation unavailable; directory alias control skipped.")
        else:
            rejected(alias)
            link_count += 1
    # Extra unindexed files and non-existent root labels are never followed.
    target, index = clone("extra-unindexed")
    (target / "root-unlisted.json").write_text("not a JSON report", encoding="utf-8")
    for row in index["roots"]:
        row["root"] = "nonexistent root label"
    write_json(target / "results.json", index)
    assert checked(base, script, cwd, target, after) == expected_wire
    checked(base, script, cwd, parent / "does-not-exist", after, 2)
    count += 1
    assert not (script.parent / "__pycache__").exists()
    return count, link_count


def synthetic_totals(base, script, cwd):
    # Valid report/index shape, synthetic widened numeric controls only;
    # no claim that files this large were scanned or exist on disk.
    u64_max = (1 << 64) - 1
    edge = (1 << 31) - 1
    old, new = base / "wide before", base / "wide after"
    for directory, count in ((old, 3), (new, 0)):
        directory.mkdir()
        roots = []
        for name in ("A", "B"):
            assets = [{"path": f"tile-{i}.png", "width": edge, "height": edge, "bytes": u64_max}
                      for i in range(count)]
            file = directory / f"root-{name}.json"
            write_json(file, {"schema_version": 1, "complete": True, "entries_seen": count,
                              "assets": assets, "issues": []})
            roots.append({"id": name, "root": "label only", "report_format": "json", "exit_code": 0,
                          "scanner_exit_code": 0, "report": file.name, "report_bytes": file.stat().st_size,
                          "json_matches_status": True})
        write_json(directory / "results.json", {"schema_version": 1, "exit_code": 0, "roots": roots})
    expected = {"asset_count": 6, "file_bytes": 6*u64_max, "encoded_pixels": 6*edge*edge}
    assert expected["encoded_pixels"] > u64_max
    result = json.loads(checked(base, script, cwd, old, new))
    assert result["before"] == expected and result["after"] == dict.fromkeys(TOTAL_FIELDS, 0)
    assert result["delta"] == {key: -value for key, value in expected.items()}
    inverse = json.loads(checked(base, script, cwd, new, old))
    assert inverse["delta"] == expected
    output_failure = 0
    full = Path("/dev/full")
    if os.name != "nt" and full.is_char_device():
        with full.open("wb") as stream:
            proc = subprocess.run([sys.executable, str(script), str(old), str(new)], cwd=cwd,
                                  stdout=stream, stderr=subprocess.PIPE, check=False, timeout=30)
        assert proc.returncode == 2 and proc.stderr == b"Could not write preflight comparison\n", proc.stderr
        output_failure = 1
    return output_failure


def main():
    with tempfile.TemporaryDirectory(prefix="asset-preflight-compare-") as tmp:
        base = Path(tmp).resolve()
        script, cwd, before, after, wire, root_count, real_refusals = actual_cases(base)
        invalid, links = controls(base, script, cwd, before, after, wire)
        output_failure = synthetic_totals(base, script, cwd)
        print(f"PASS: {root_count} actual paired root inventories, exact single-comparison parity and aggregate path sums; "
              f"{real_refusals} actual malformed/mismatched runs refused, {invalid} index/report/path controls refused "
              f"({links} symlink controls); widened synthetic signed totals, {output_failure} OS output failure controls; no writes")


if __name__ == "__main__":
    main()
