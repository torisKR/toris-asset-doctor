"""Exercise a named multi-root gate using actual preflight artifacts."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zlib


SOURCE = Path(__file__).resolve().parents[1]
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", SOURCE / "target"))
DOCTOR = (TARGET / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()
RUNNER = SOURCE / "examples/ci/preflight_inputs.py"
SCOPES = {"App": (1, ["png"]), "JPEG": (3, ["png", "jpeg"]),
          "WebP": (4, ["png", "webp"]), "Mixed": (4, ["png", "jpeg", "webp"]),
          "Optional": (1, ["png"])}


def wire(data):
    return (json.dumps(data, indent=2, ensure_ascii=True) + "\n").encode("ascii")


def write_json(path, data):
    path.write_bytes(wire(data))


def read_json(path):
    return json.loads(path.read_bytes())


def snapshot(base):
    result = {}
    for path in base.rglob("*"):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            content = os.readlink(path)
        elif stat.S_ISREG(info.st_mode):
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            content = None
        result[path.relative_to(base).as_posix()] = (info.st_mode, info.st_mtime_ns, content)
    return result


def png(width, height, shade):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    raw = (b"\0" + bytes((shade, 78, 143)) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def fixture(project, after):
    app = project / "App art"
    shared = project / "Shared stage"
    optional = project / "Optional add-ons"
    for root in (app, shared, optional):
        root.mkdir(parents=True)
    model = {"app": {}, "shared": {}, "optional": {}}

    def put(root, name, fmt, width, height, raw, bucket):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        model[bucket][name] = {"format": fmt, "width": width, "height": height}

    put(app, "new-icon.png" if after else "icon.png", "png", 16, 16, png(16, 16, 33), "app")
    put(app, "sprites/atlas.png", "png", 32 if after else 16, 8,
        png(32 if after else 16, 8, 54), "app")
    put(app, "sprites/deep/frame.png", "png", 8, 8, png(8, 8, 23), "app")
    # Same relative label in distinct roots, but different encoded metadata.
    put(shared, "icon.png", "png", 32, 32, png(32, 32, 73), "shared")
    put(shared, "Photo.JPG", "jpeg", 1200, 800,
        (SOURCE / "tests/fixtures/jpeg/orientation-6.jpg").read_bytes(), "shared")
    variant = "simple-lossy.webp" if after else "aligned.webp"
    dims = (13, 9) if after else (32, 16)
    put(shared, "atlas.webp", "webp", *dims, (SOURCE / "tests/fixtures/webp" / variant).read_bytes(), "shared")
    jobs = [
        {"id": "App", "root": str(app), "options": ["--max-edge-pixels", "16"]},
        {"id": "JPEG", "root": str(shared), "options": ["--jpeg"]},
        {"id": "WebP", "root": str(shared), "options": ["--webp"]},
        {"id": "Mixed", "root": str(shared), "options": ["--jpeg", "--webp", "--lowercase-paths"]},
        {"id": "Optional", "root": str(optional), "require_assets": False},
    ]
    by_role = {}
    for row in jobs:
        name = row["id"]
        scope = SCOPES[name][1]
        bucket = "app" if name == "App" else "optional" if name == "Optional" else "shared"
        by_role[name] = {p: a for p, a in model[bucket].items() if a["format"] in scope}
    return jobs, by_role


def requirements():
    entries = [
        ("App", [{"path": "sprites/atlas.png", "width": 16, "height": 8},
                 {"path": "icon.png", "format": "png", "width": 16, "height": 16},
                 {"path": "sprites/deep/frame.png"}]),
        ("JPEG", [{"path": "Photo.JPG", "format": "jpeg"},
                  {"path": "icon.png", "width": 32, "height": 32}]),
        ("WebP", [{"path": "atlas.webp", "format": "webp", "width": 32, "height": 16}]),
        ("Mixed", [{"path": "atlas.webp", "width": 32, "height": 16},
                   {"path": "Photo.JPG"}, {"path": "icon.png", "format": "png"}]),
    ]
    return {"schema_version": 1, "roots": [
        {"id": name, "selected_formats": SCOPES[name][1], "required_assets": names}
        for name, names in entries]}


def invoke(args, cwd):
    # Verify the examples suppress bytecode without relying on inherited env.
    env = dict(os.environ)
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    env.pop("PYTHONPYCACHEPREFIX", None)
    proc = subprocess.run([str(x) for x in args], cwd=cwd, env=env, capture_output=True,
                          check=False, timeout=45)
    return proc.returncode, proc.stdout, proc.stderr


def preflight(project, jobs, manifest, reports, expected):
    write_json(manifest, {"schema_version": 1, "roots": jobs})
    result = invoke([sys.executable, RUNNER, "--manifest", manifest, "--reports-dir", reports,
                     "--doctor", DOCTOR], project)
    assert result[0] == expected, result
    index = read_json(reports / "results.json")
    assert index["exit_code"] == expected and len(index["roots"]) == len(jobs)
    return index


def expected_named(schema, scope, inventory, requirements):
    missing, mismatches = [], []
    matched = 0
    for requirement in sorted(requirements, key=lambda row: row["path"]):
        name = requirement["path"]
        wanted = {k: v for k, v in requirement.items() if k != "path"}
        if name not in inventory:
            missing.append({"path": name, **wanted})
        elif any(inventory[name][k] != v for k, v in wanted.items()):
            mismatches.append({"path": name, "expected": wanted, "observed": inventory[name]})
        else:
            matched += 1
    return {"verification_schema_version": 1, "source_schema_version": schema,
            "selected_formats": scope, "required_asset_count": len(requirements), "matched_count": matched,
            "missing": missing, "metadata_mismatches": mismatches}


def expected_project(index, model, manifest):
    wanted = {row["id"]: row for row in manifest["roots"]}
    rows = []
    for item in sorted(index["roots"], key=lambda row: row["id"]):
        name = item["id"]
        result = None
        if name in wanted:
            req = wanted[name]
            result = expected_named(SCOPES[name][0], req["selected_formats"],
                                    model[name], req["required_assets"])
        rows.append({"id": name, "scanner_exit_code": item["exit_code"], "verification": result})
    results = [row["verification"] for row in rows if row["verification"] is not None]
    return {"preflight_verification_schema_version": 1, "preflight_exit_code": index["exit_code"],
            "root_count": len(rows), "checked_root_count": len(wanted),
            "unchecked_root_ids": sorted(set(model) - wanted.keys()),
            "required_asset_count": sum(r["required_asset_count"] for r in results),
            "matched_count": sum(r["matched_count"] for r in results),
            "missing_count": sum(len(r["missing"]) for r in results),
            "metadata_mismatch_count": sum(len(r["metadata_mismatches"]) for r in results), "roots": rows}


def checked(base, tools, caller, reports, manifest, expected):
    before = snapshot(base)
    actual = invoke([sys.executable, tools / "verify_preflight.py", reports, manifest], caller)
    assert snapshot(base) == before, "verification changed caller, report, source fixture or script"
    if expected == 2:
        assert actual[0] == 2 and not actual[1] and actual[2].startswith(b"Cannot verify preflight:"), actual
    else:
        assert actual == expected, (actual, expected)
    return actual


def actual_cases(base, tools, caller):
    first_project, second_project = base / "before project", base / "after project"
    first_jobs, first_model = fixture(first_project, False)
    second_jobs, second_model = fixture(second_project, True)
    before, after = base / "before reports", base / "after reports"
    first_index = preflight(first_project, first_jobs, base / "before.json", before, 1)
    second_index = preflight(second_project, second_jobs[::-1], base / "after.json", after, 1)
    reordered = base / "reordered reports"
    third_index = preflight(second_project, second_jobs, base / "reordered.json", reordered, 1)
    valid = requirements()
    path = base / "requirements.json"
    write_json(path, valid)
    archive = []
    calls = 0
    for rep, index, model, code in ((before, first_index, first_model, 0),
                                    (after, second_index, second_model, 1),
                                    (reordered, third_index, second_model, 1)):
        result = expected_project(index, model, valid)
        expected = (code, wire(result), b"")
        assert result["required_asset_count"] == 9 and result["unchecked_root_ids"] == ["Optional"]
        assert result["matched_count"] == (9 if code == 0 else 5)
        assert result["missing_count"] == code
        assert result["metadata_mismatch_count"] == 3 * code
        for variant in (valid, {"schema_version": 1, "roots": [
                dict(row, required_assets=row["required_assets"][::-1]) for row in valid["roots"][::-1]]}):
            write_json(path, variant)
            checked(base, tools, caller, rep, path, expected)
            calls += 1
        # The nested verifier output must exactly match the current individual
        # named gate as well as the independent expected metadata map above.
        for row in valid["roots"]:
            name = row["id"]
            individual = base / f"single-{name}.json"
            write_json(individual, {"schema_version": 1, "selected_formats": row["selected_formats"],
                                    "required_assets": row["required_assets"]})
            before_scan = snapshot(base)
            p = invoke([sys.executable, tools / "verify_inventory.py", rep / f"root-{name}.json",
                        individual], caller)
            assert snapshot(base) == before_scan
            nested = next(x["verification"] for x in result["roots"] if x["id"] == name)
            assert p == (int(bool(nested["missing"] or nested["metadata_mismatches"])), wire(nested), b"")
            calls += 1
        archive.append((rep, expected))
    assert archive[1][1] == archive[2][1], "index order changed wire output"

    # One explicit subset may be clean while the scanner findings remain.
    subset = {"schema_version": 1, "roots": [valid["roots"][1]]}
    write_json(path, subset)
    result = expected_project(second_index, second_model, subset)
    assert result["checked_root_count"] == 1 and result["preflight_exit_code"] == 1
    checked(base, tools, caller, after, path, (0, wire(result), b""))
    calls += 1
    write_json(path, valid)

    # A failure in an omitted root is not a clean named verification.
    partial_jobs = [dict(row, root=str(second_project / "App art"), options=["--max-entries", "1"])
                    if row["id"] == "Optional" else row for row in second_jobs]
    partial = base / "partial reports"
    preflight(second_project, partial_jobs, base / "partial.json", partial, 2)
    checked(base, tools, caller, partial, path, 2)
    wrong_format = base / "summary reports"
    preflight(second_project, [dict(row, report_format="summary") if row["id"] == "Optional" else row
                              for row in second_jobs], base / "summary.json", wrong_format, 1)
    checked(base, tools, caller, wrong_format, path, 2)

    # Actual report-only archived checks: source root labels no longer exist.
    shutil.rmtree(first_project)
    shutil.rmtree(second_project)
    for rep, expected in archive:
        checked(base, tools, caller, rep, path, expected)
        calls += 1
    return before, path, valid, calls


def controls(base, tools, caller, reports, path, valid):
    count = 0

    def reject_manifest(data):
        nonlocal count
        write_json(path, data)
        checked(base, tools, caller, reports, path, 2)
        count += 1

    for mutate in (
        lambda d: d.update(schema_version=True), lambda d: d.update(extra=True), lambda d: d.update(roots=[]),
        lambda d: d.update(roots=None), lambda d: d["roots"][0].update(id="app"),
        lambda d: d["roots"][0].update(id="Unindexed"),
        lambda d: d["roots"][0].update(id="bad/root"), lambda d: d["roots"][0].update(id="x" * 65),
        lambda d: d["roots"].append(dict(d["roots"][0], id="app")),
        lambda d: d["roots"].append(d["roots"][0]),
        lambda d: d["roots"][0].update(root="not allowed"),
        lambda d: d["roots"][0].update(selected_formats=["png", "jpeg"]),
        lambda d: d["roots"][1].update(selected_formats=["jpeg", "png"]),
        lambda d: d["roots"][0].update(required_assets=[]),
        lambda d: d["roots"][0].update(required_assets=[{"path": "../asset.png"}]),
        lambda d: d["roots"][0].update(required_assets=[{"path": "icon.png", "width": 1}]),
        lambda d: d["roots"][0].update(required_assets=[{"path": "icon.png", "width": True, "height": 1}]),
        lambda d: d["roots"][0].update(required_assets=[{"path": "icon.png", "format": "jpeg"}]),
        lambda d: d["roots"][0].update(required_assets=[{"path": "icon.png"}, {"path": "icon.png"}]),
    ):
        data = copy.deepcopy(valid)
        mutate(data)
        reject_manifest(data)
    for raw in (b'{"schema_version":1,"schema_version":1,"roots":[]}', b'\xff', b"{broken", b'{"schema_version":NaN}'):
        path.write_bytes(raw)
        checked(base, tools, caller, reports, path, 2)
        count += 1
    # Exact manifest byte cap boundary (JSON trailing whitespace).
    ordinary = wire(valid)
    padded = ordinary + b" " * (8 * 1024 * 1024 - len(ordinary))
    write_json(path, valid)
    good = invoke([sys.executable, tools / "verify_preflight.py", reports, path], caller)
    assert good[0] == 0 and not good[2]
    path.write_bytes(padded)
    checked(base, tools, caller, reports, path, good)
    path.write_bytes(padded + b" ")
    checked(base, tools, caller, reports, path, 2)
    count += 1
    write_json(path, valid)
    checked(base, tools, caller, reports, base / "missing manifest.json", 2)
    checked(base, tools, caller, reports, caller, 2)
    count += 2

    # Index/report refusal cases, including the unchecked root.
    def clone(label):
        dest = base / f"invalid {label}"
        shutil.copytree(reports, dest)
        return dest

    for label, edit in (
        ("version", lambda i: i.update(schema_version=False)),
        ("overall", lambda i: i.update(exit_code=0)),
        ("duplicate", lambda i: i["roots"].append(i["roots"][0])),
        ("name", lambda i: i["roots"][0].update(report="wrong-name.json")),
        ("bytes", lambda i: i["roots"][-1].update(report_bytes=1)),
        ("status", lambda i: i["roots"][-1].update(json_matches_status=False)),
    ):
        dest = clone(label)
        index = read_json(dest / "results.json")
        edit(index)
        write_json(dest / "results.json", index)
        checked(base, tools, caller, dest, path, 2)
        count += 1
    dest = clone("unchecked-missing")
    (dest / "root-Optional.json").unlink()
    checked(base, tools, caller, dest, path, 2)
    count += 1
    dest = clone("unchecked-invalid")
    bad = dest / "root-Optional.json"
    invalid = read_json(bad)
    invalid["complete"] = False
    write_json(bad, invalid)
    index = read_json(dest / "results.json")
    next(row for row in index["roots"] if row["id"] == "Optional")["report_bytes"] = bad.stat().st_size
    write_json(dest / "results.json", index)
    checked(base, tools, caller, dest, path, 2)
    count += 1
    dest = clone("extra-unlisted")
    (dest / "unlisted.json").write_bytes(b"not a report")
    checked(base, tools, caller, dest, path, good)
    checked(base, tools, caller, base / "absent output", path, 2)
    count += 1
    link_checks = 0
    try:
        link = base / "linked manifest.json"
        link.symlink_to(path)
    except (OSError, NotImplementedError):
        pass
    else:
        checked(base, tools, caller, reports, link, 2)
        link.unlink()
        link_checks += 1
        dest = clone("linked-report")
        report = dest / "root-Optional.json"
        report.unlink()
        report.symlink_to(reports / "root-Optional.json")
        checked(base, tools, caller, dest, path, 2)
        link_checks += 1
    output_checks = 0
    if Path("/dev/full").exists():
        before = snapshot(base)
        with open("/dev/full", "wb") as out:
            p = subprocess.run([sys.executable, str(tools / "verify_preflight.py"), str(reports), str(path)],
                               stdout=out, stderr=subprocess.PIPE, cwd=caller, timeout=45, check=False)
        assert p.returncode == 2 and b"Could not write preflight verification" in p.stderr
        assert snapshot(base) == before
        output_checks += 1
    return count, link_checks, output_checks


def boundary_cases(base, tools, caller, reports):
    # Report-only synthetic copies of a genuine complete scanner report,
    # exercising the new explicit project bounds without thousands of scans.
    many = base / "boundary reports"
    many.mkdir()
    raw = (reports / "root-App.json").read_bytes()
    index_rows = []
    root_reqs = []
    for i in range(65):
        name = f"root{i:02}"
        (many / f"root-{name}.json").write_bytes(raw)
        index_rows.append({"id": name, "root": "archived root label", "report_format": "json",
                           "exit_code": 0, "scanner_exit_code": 0, "report": f"root-{name}.json",
                           "report_bytes": len(raw), "json_matches_status": True})
        root_reqs.append({"id": name, "selected_formats": ["png"], "required_assets": [{"path": "icon.png"}]})
    index = many / "results.json"
    path = base / "boundary manifest.json"
    write_json(index, {"schema_version": 1, "exit_code": 0, "roots": index_rows[:64]})
    write_json(path, {"schema_version": 1, "roots": root_reqs[:64]})
    before = snapshot(base)
    result = invoke([sys.executable, tools / "verify_preflight.py", many, path], caller)
    assert snapshot(base) == before
    payload = json.loads(result[1])
    assert result[0] == 0 and not result[2]
    assert payload["root_count"] == payload["checked_root_count"] == payload["matched_count"] == 64
    # 65 indexed roots is rejected even if only 64 have requirements.
    write_json(index, {"schema_version": 1, "exit_code": 0, "roots": index_rows})
    checked(base, tools, caller, many, path, 2)
    write_json(index, {"schema_version": 1, "exit_code": 0, "roots": index_rows[:64]})
    write_json(path, {"schema_version": 1, "roots": root_reqs})
    checked(base, tools, caller, many, path, 2)

    write_json(index, {"schema_version": 1, "exit_code": 0, "roots": index_rows[:2]})
    requirements = [{"path": f"missing-{i:05}.png"} for i in range(10000)]
    entries = [dict(row, required_assets=requirements) for row in root_reqs[:2]]
    write_json(path, {"schema_version": 1, "roots": entries})
    before = snapshot(base)
    result = invoke([sys.executable, tools / "verify_preflight.py", many, path], caller)
    assert snapshot(base) == before and result[0] == 1 and not result[2]
    payload = json.loads(result[1])
    assert payload["required_asset_count"] == payload["missing_count"] == 20000
    assert payload["matched_count"] == payload["metadata_mismatch_count"] == 0
    entries[1] = dict(entries[1], required_assets=requirements + [{"path": "one-more.png"}])
    write_json(path, {"schema_version": 1, "roots": entries})
    checked(base, tools, caller, many, path, 2)


def demo(base, tools, caller):
    reports = base / "actual demo reports"
    original = snapshot(SOURCE / "examples/demo")
    p = invoke([sys.executable, RUNNER, "--manifest", SOURCE / "examples/ci/preflight-named-demo.json",
                "--doctor", DOCTOR, "--reports-dir", reports], SOURCE)
    assert p[0] == 1
    before = snapshot(base)
    verified = invoke([sys.executable, tools / "verify_preflight.py", reports,
                       SOURCE / "examples/ci/required-project-demo.json"], caller)
    assert verified[0] == 0 and not verified[2]
    result = json.loads(verified[1])
    assert result["preflight_exit_code"] == 1 and result["required_asset_count"] == result["matched_count"] == 3
    assert result["root_count"] == result["checked_root_count"] == 2 and not result["unchecked_root_ids"]
    assert snapshot(base) == before and snapshot(SOURCE / "examples/demo") == original


def main():
    with tempfile.TemporaryDirectory(prefix="asset-preflight-verify-") as name:
        # The native scanner rejects any link in an absolute scan root.
        # Resolve only our test-owned temporary base (e.g. macOS TMPDIR).
        base = Path(name).resolve()
        tools, caller = base / "copied tools", base / "empty caller"
        tools.mkdir()
        caller.mkdir()
        for script in ("verify_preflight.py", "verify_inventory.py", "compare_inventory.py", "compare_preflight.py"):
            shutil.copyfile(SOURCE / "examples/ci" / script, tools / script)
        before, path, valid, checks = actual_cases(base, tools, caller)
        refused, links, output = controls(base, tools, caller, before, path, valid)
        boundary_cases(base, tools, caller, before)
        demo(base, tools, caller)
        assert not list(base.rglob("__pycache__"))
    print(f"PASS: 5 actual roots, 4 selected scopes, {checks} exact combined/individual/archived checks; "
          f"2 real incomplete/non-JSON runs refused, {refused} malformed controls, "
          f"{links} link and {output} output controls; 64/65 root, 20000/20001 requirement, "
          "8 MiB manifest boundaries and actual demo; no writes.")


if __name__ == "__main__":
    main()
