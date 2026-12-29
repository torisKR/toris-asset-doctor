"""Actual report -> draft -> named-verifier handoff on original synthetic assets."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from preflight_verify import DOCTOR, SOURCE, invoke, png, preflight, snapshot, wire

SCOPES = [("PNG", [], ["png"]), ("JPEG", ["--jpeg"], ["png", "jpeg"]),
          ("WebP", ["--webp"], ["png", "webp"]),
          ("Mixed", ["--jpeg", "--webp"], ["png", "jpeg", "webp"])]
MAX_OUTPUT = 8 * 1024 * 1024


def put(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def scan(root, flags, destination, expected):
    status, out, err = invoke([DOCTOR, "scan", "--json", *flags, "--", root], root.parent)
    assert status == expected and out and not err, (status, err)
    destination.write_bytes(out)
    return json.loads(out)


def draft(base, script, kind, source, expected):
    before = snapshot(base)
    result = invoke([sys.executable, script, kind, source], base / "caller")
    assert result[0] == expected, (source.name, result[0], result[2])
    assert snapshot(base) == before, "draft generator modified caller data or its source checkout"
    if expected == 2:
        assert not result[1] and result[2].startswith(b"Cannot draft requirements:"), result[2]
    else:
        assert not result[2] and result[1].endswith(b"\n") and b"\r" not in result[1]
        assert len(result[1]) <= MAX_OUTPUT
    return result[1]


def verify(base, script, report, manifest, code):
    before = snapshot(base)
    result = invoke([sys.executable, script, report, manifest], base / "caller")
    assert result[0] == code and result[1] and not result[2], result
    assert snapshot(base) == before, "named verifier modified caller data"
    return json.loads(result[1])


def model(initial, formats):
    return {"schema_version": 1, "selected_formats": formats,
            "required_assets": [{"path": name, **metadata}
                                for name, metadata in sorted(initial.items())
                                if metadata["format"] in formats]}


def actual_handoffs(base, scripts):
    clean = base / "known clean assets"
    changed = base / "edited assets"
    empty = base / "empty"
    for tree in (clean, changed, empty):
        tree.mkdir()
    # Actual original PNGs; the existing JPEG/WebP fixtures' encoded sizes
    # are independently known, not derived from the scanner under test.
    initial = {
        "ui/icon.png": {"format": "png", "width": 16, "height": 16},
        "sprites/공유 atlas.png": {"format": "png", "width": 32, "height": 16},
        "photo/title.jpg": {"format": "jpeg", "width": 1200, "height": 800},
        "sheet/絵.webp": {"format": "webp", "width": 32, "height": 16},
    }
    for tree, edited in ((clean, False), (changed, True)):
        put(tree, "ui/new-icon.png" if edited else "ui/icon.png", png(16, 16, 33))
        put(tree, "sprites/공유 atlas.png", png(48 if edited else 32, 16, 54))
        put(tree, "photo/title.jpg", (SOURCE / "tests/fixtures/jpeg/orientation-6.jpg").read_bytes())
        put(tree, "sheet/絵.webp", (SOURCE / "tests/fixtures/webp/aligned.webp").read_bytes())
        if edited:
            put(tree, "extra/not-a-requirement.png", png(8, 8, 7))
    # A matching caller-side label does not satisfy a missing report record.
    put(base / "caller", "ui/icon.png", b"not the scanned asset")
    reports = base / "single reports"
    reports.mkdir()
    freeze = scripts / "freeze_requirements.py"
    saved = []
    jobs, edited_jobs = [], []
    for name, flags, formats in SCOPES:
        report, after = reports / f"{name}.json", reports / f"{name}-after.json"
        obj = scan(clean, flags, report, 0)
        scan(changed, flags, after, 0)
        expected = model(initial, formats)
        out = draft(base, freeze, "inventory", report, 0)
        assert out == wire(expected)
        manifest = reports / f"{name}-requirements.json"
        manifest.write_bytes(out)
        baseline = verify(base, scripts / "verify_inventory.py", report, manifest, 0)
        assert baseline["matched_count"] == len(expected["required_assets"])
        diff = verify(base, scripts / "verify_inventory.py", after, manifest, 1)
        assert [i["path"] for i in diff["missing"]] == ["ui/icon.png"]
        assert [i["path"] for i in diff["metadata_mismatches"]] == ["sprites/공유 atlas.png"]
        assert diff["metadata_mismatches"][0]["observed"]["width"] == 48
        shuffled = copy.deepcopy(obj)
        shuffled["assets"].reverse()
        reorder = reports / f"{name}-reordered.json"
        reorder.write_bytes(wire(shuffled))
        assert draft(base, freeze, "inventory", reorder, 0) == out
        for label, tree, options, code in (("empty", empty, flags, 0),
                                            ("findings", clean, flags + ["--max-file-bytes", "1"], 1),
                                            ("partial", clean, flags + ["--max-entries", "1"], 2)):
            bad = reports / f"{name}-{label}.json"
            scan(tree, options, bad, code)
            draft(base, freeze, "inventory", bad, 2)
        jobs.append({"id": name, "root": str(clean), "options": flags})
        edited_jobs.append({"id": name, "root": str(changed), "options": flags})
        saved.append((report, after, manifest, out))

    first, next_run = base / "first preflight", base / "edited preflight"
    preflight(base, jobs, base / "first.json", first, 0)
    preflight(base, list(reversed(edited_jobs)), base / "edited.json", next_run, 0)
    expected = {"schema_version": 1, "roots": [
        {"id": name, **{k: v for k, v in model(initial, formats).items() if k != "schema_version"}}
        for name, _, formats in sorted(SCOPES)
    ]}
    out = draft(base, freeze, "preflight", first, 0)
    assert out == wire(expected)
    manifest = base / "project-requirements.json"
    manifest.write_bytes(out)
    baseline = verify(base, scripts / "verify_preflight.py", first, manifest, 0)
    assert baseline["checked_root_count"] == 4 and not baseline["unchecked_root_ids"]
    result = verify(base, scripts / "verify_preflight.py", next_run, manifest, 1)
    assert result["missing_count"] == result["metadata_mismatch_count"] == 4
    assert result["preflight_exit_code"] == 0
    # Actual project runner refusals, including an otherwise clean optional
    # empty root: never silently omit a root or create an unchecked draft.
    refusal_jobs = [
        ([*jobs, {"id": "empty", "root": str(empty), "require_assets": False}], 0),
        ([{**jobs[0], "options": ["--max-file-bytes", "1"]}], 1),
        ([{**jobs[0], "options": ["--max-entries", "1"]}], 2),
        ([{**jobs[0], "report_format": "summary"}], 0),
    ]
    for i, (roots, status) in enumerate(refusal_jobs):
        path = base / f"refusal-run-{i}"
        preflight(base, roots, base / f"refusal-manifest-{i}.json", path, status)
        draft(base, freeze, "preflight", path, 2)

    # Reorder the actual index and add an unrelated file. Only canonical
    # indexed JSON leaves are read; the original root labels are not used.
    index_path = first / "results.json"
    index = json.loads(index_path.read_bytes())
    index["roots"].reverse()
    index_path.write_bytes(wire(index))
    (first / "unlisted.json").write_bytes(b"not an inventory")
    assert draft(base, freeze, "preflight", first, 0) == out
    shutil.rmtree(clean)
    shutil.rmtree(changed)
    for report, after, requirement, previous in saved:
        assert draft(base, freeze, "inventory", report, 0) == previous
        verify(base, scripts / "verify_inventory.py", report, requirement, 0)
        verify(base, scripts / "verify_inventory.py", after, requirement, 1)
    assert draft(base, freeze, "preflight", first, 0) == out
    verify(base, scripts / "verify_preflight.py", first, manifest, 0)
    verify(base, scripts / "verify_preflight.py", next_run, manifest, 1)
    return first, manifest


def inventory(paths):
    return {"schema_version": 1, "complete": True, "entries_seen": len(paths),
            "assets": [{"path": p, "width": 16, "height": 16, "bytes": 33} for p in paths],
            "issues": []}


def synthetic_controls(base, scripts, first):
    freeze = scripts / "freeze_requirements.py"
    synthetic = base / "controls"
    synthetic.mkdir()
    good = inventory(["a.png", "b.png"])
    malformed = [
        b"{", b"\xff", b"\xef\xbb\xbf{}", b'{"schema_version":1,"schema_version":1}',
        b'{"x":NaN}', b"null", wire({**good, "complete": False}),
        wire({**good, "schema_version": True}), wire({**good, "unexpected": 1}),
        wire(inventory(["same.png", "same.png"])),
        wire(inventory(["../outside.png"])), wire(inventory(["/absolute.png"])),
        wire(inventory(["bad\\label.png"])), wire(inventory(["bad\ud800.png"])),
        wire({**good, "issues": [{"severity": "warning", "code": "TEST", "path": "", "message": "x"}]}),
        wire({**good, "assets": [{**good["assets"][0], "width": True}]}),
    ]
    for i, raw in enumerate(malformed):
        report = synthetic / f"bad-{i}.json"
        report.write_bytes(raw)
        draft(base, freeze, "inventory", report, 2)
    draft(base, freeze, "inventory", synthetic / "missing.json", 2)
    draft(base, freeze, "inventory", synthetic, 2)

    index = json.loads((first / "results.json").read_bytes())
    for i, transform in enumerate((
        lambda v: v["roots"][0].update(report="../outside.json"),
        lambda v: v["roots"][0].update(report_bytes=v["roots"][0]["report_bytes"] + 1),
        lambda v: v["roots"][0].update(json_matches_status=False),
        lambda v: v["roots"].append(copy.deepcopy(v["roots"][0])),
        lambda v: v["roots"][0].update(exit_code=1, scanner_exit_code=1),
        lambda v: v.update(exit_code=1),
    )):
        target = synthetic / f"index-{i}"
        shutil.copytree(first, target)
        data = copy.deepcopy(index)
        transform(data)
        (target / "results.json").write_bytes(wire(data))
        draft(base, freeze, "preflight", target, 2)
    late = synthetic / "late-root-bad"
    shutil.copytree(first, late)
    row = sorted(index["roots"], key=lambda x: x["id"])[-1]
    (late / row["report"]).unlink()
    draft(base, freeze, "preflight", late, 2)
    contradiction = synthetic / "contradiction"
    shutil.copytree(first, contradiction)
    doc = json.loads((contradiction / row["report"]).read_bytes())
    doc["issues"].append({"severity": "warning", "code": "TEST", "path": "", "message": "x"})
    raw = wire(doc)
    (contradiction / row["report"]).write_bytes(raw)
    data = copy.deepcopy(index)
    next(x for x in data["roots"] if x["id"] == row["id"])["report_bytes"] = len(raw)
    (contradiction / "results.json").write_bytes(wire(data))
    draft(base, freeze, "preflight", contradiction, 2)
    links = 0
    try:
        leaf = synthetic / "link.json"
        leaf.symlink_to(first / row["report"])
        directory = synthetic / "linked-directory"
        directory.symlink_to(first, target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    else:
        draft(base, freeze, "inventory", leaf, 2)
        draft(base, freeze, "preflight", directory, 2)
        linked_report = synthetic / "linked-report"
        shutil.copytree(first, linked_report)
        (linked_report / row["report"]).unlink()
        (linked_report / row["report"]).symlink_to(first / row["report"])
        draft(base, freeze, "preflight", linked_report, 2)
        links = 3
    return len(malformed) + 2 + 6 + 2 + links


def synthetic_preflight(path, inventories):
    path.mkdir()
    rows = []
    for name, doc in inventories:
        report = f"root-{name}.json"
        raw = wire(doc)
        (path / report).write_bytes(raw)
        rows.append({"id": name, "root": "not-an-asset-path", "report_format": "json",
                     "exit_code": 0, "scanner_exit_code": 0, "report": report,
                     "report_bytes": len(raw), "json_matches_status": True})
    (path / "results.json").write_bytes(wire({"schema_version": 1, "exit_code": 0, "roots": rows}))


def limits(base, scripts):
    freeze = scripts / "freeze_requirements.py"
    tests = base / "bounded inputs"
    tests.mkdir()
    path = tests / "catalog.json"
    # Synthetic report metadata bounds, not a claim to have scanned 20k
    # actual image files or an enormous path on a real filesystem.
    path.write_bytes(wire(inventory([f"x/{i:05}.png" for i in range(20000)])))
    exact = draft(base, freeze, "inventory", path, 0)
    assert len(json.loads(exact)["required_assets"]) == 20000
    path.write_bytes(wire(inventory([f"x/{i:05}.png" for i in range(20001)])))
    draft(base, freeze, "inventory", path, 2)

    for count in (64, 65):
        target = tests / f"roots-{count}"
        synthetic_preflight(target, [(f"Root{i:02}", inventory(["one.png"])) for i in range(count)])
        out = draft(base, freeze, "preflight", target, 0 if count == 64 else 2)
        if out:
            assert len(json.loads(out)["roots"]) == count
            manifest = target / "draft.json"
            manifest.write_bytes(out)
            result = verify(base, scripts / "verify_preflight.py", target, manifest, 0)
            assert result["checked_root_count"] == count
    for count in (10000, 10001):
        target = tests / f"requirements-{count}"
        synthetic_preflight(target, [(name, inventory([f"x/{i:05}.png" for i in range(count)]))
                                     for name in ("A", "B")])
        out = draft(base, freeze, "preflight", target, 0 if count == 10000 else 2)
        if out:
            assert sum(len(row["required_assets"]) for row in json.loads(out)["roots"]) == 20000
            manifest = target / "draft.json"
            manifest.write_bytes(out)
            result = verify(base, scripts / "verify_preflight.py", target, manifest, 0)
            assert result["matched_count"] == 20000

    # Exact output maximum and just above: the actual wire representation,
    # with ASCII escaping and final LF, is the limit being tested.
    unit = {"schema_version": 1, "selected_formats": ["png"],
            "required_assets": [{"path": "x", "format": "png", "width": 16, "height": 16}]}
    length = MAX_OUTPUT - len(wire(unit)) + 1
    for n in (length, length + 1):
        path.write_bytes(wire(inventory(["x" * n])))
        out = draft(base, freeze, "inventory", path, 0 if n == length else 2)
        if out:
            assert len(out) == MAX_OUTPUT
    path.unlink()

    # Sparse oversized regular leaves fail before parsing; an exact 32 MiB
    # single input with valid JSON and trailing whitespace remains accepted.
    report_limit = 32 * 1024 * 1024
    payload = wire(inventory(["one.png"]))
    with path.open("wb") as stream:
        stream.write(payload)
        for i in range(0, report_limit-len(payload), 1024*1024):
            stream.write(b" " * min(1024*1024, report_limit-len(payload)-i))
    assert path.stat().st_size == report_limit
    draft(base, freeze, "inventory", path, 0)
    with path.open("ab") as stream:
        stream.write(b" ")
    draft(base, freeze, "inventory", path, 2)
    path.unlink()
    target = tests / "index-size"
    synthetic_preflight(target, [("A", inventory(["one.png"]))])
    index_path = target / "results.json"
    data = index_path.read_bytes()
    index_path.write_bytes(data + b" " * (1024*1024-len(data)))
    assert index_path.stat().st_size == 1024*1024
    draft(base, freeze, "preflight", target, 0)
    with index_path.open("ab") as stream:
        stream.write(b" ")
    draft(base, freeze, "preflight", target, 2)
    target = tests / "claimed-size"
    synthetic_preflight(target, [(f"Root{i}", inventory(["one.png"])) for i in range(3)])
    index_path = target / "results.json"
    index = json.loads(index_path.read_bytes())
    index["roots"][0]["report_bytes"] = report_limit+1
    index_path.write_bytes(wire(index))
    draft(base, freeze, "preflight", target, 2)
    for row in index["roots"]:
        row["report_bytes"] = report_limit
    index_path.write_bytes(wire(index))
    draft(base, freeze, "preflight", target, 2)

    full = Path("/dev/full")
    if os.name == "posix" and full.exists():
        path.write_bytes(wire(inventory(["one.png"])))
        with full.open("wb") as stream:
            proc = subprocess.run([sys.executable, freeze, "inventory", path],
                                  stdout=stream, stderr=subprocess.PIPE, check=False, timeout=45)
        assert proc.returncode == 2 and b"Could not write draft requirements" in proc.stderr


def main():
    with tempfile.TemporaryDirectory(prefix="asset-freeze-requirements-") as name:
        base = Path(name).resolve()
        (base / "caller").mkdir()
        scripts = base / "helpers"
        scripts.mkdir()
        for file in ("compare_inventory.py", "compare_preflight.py", "verify_inventory.py",
                     "verify_preflight.py", "freeze_requirements.py"):
            shutil.copyfile(SOURCE / "examples/ci" / file, scripts / file)
        first, _ = actual_handoffs(base, scripts)
        count = synthetic_controls(base, scripts, first)
        limits(base, scripts)
        assert not list(base.rglob("__pycache__"))
        print(f"PASS: four actual selected-format inventory handoffs and four-root preflight; "
              f"real baseline/edited/archived named gates; 16 real source refusals; "
              f"{count} malformed/link controls; exact requirement/root/output/input size bounds; "
              "deterministic ASCII LF, no source writes")


if __name__ == "__main__":
    main()
