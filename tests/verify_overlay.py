"""Actual multi-root overlay metadata checks and bounds."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from preflight_verify import SOURCE, invoke, png, preflight, snapshot, wire
from freeze_requirements import inventory, synthetic_preflight

MAX_OUTPUT = 8 * 1024 * 1024


def put(root, name, payload):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def check(base, script, reports, roots, code):
    before = snapshot(base)
    args = [sys.executable, script, reports]
    for name in roots:
        args.extend(["--root", name])
    status, raw, error = invoke(args, base / "caller")
    assert status == code, (reports.name, roots[:5], status, error)
    assert snapshot(base) == before, "overlay modified caller data or copied helpers"
    if code == 2:
        assert not raw and error
    else:
        assert not error and raw.endswith(b"\n") and b"\r" not in raw
        assert len(raw) <= MAX_OUTPUT
    return raw


def expected(pools, scopes, statuses, roots):
    selected = sorted(roots)
    counts = {path: [name for name in selected if path in pools[name]]
              for path in set().union(*(set(pools[name]) for name in selected))}
    conflicts = [{"path": path, "roots": names}
                 for path, names in sorted(counts.items()) if len(names) > 1]
    return {
        "overlay_verification_schema_version": 1,
        "preflight_exit_code": max(statuses.values()),
        "indexed_root_count": len(pools),
        "selected_root_count": len(selected),
        "selected_asset_count": sum(len(pools[name]) for name in selected),
        "distinct_relative_key_count": len(counts),
        "collision_count": len(conflicts),
        "conflicting_record_count": sum(len(x["roots"]) for x in conflicts),
        "selected_roots": [{"id": name, "scanner_exit_code": statuses[name],
                            "selected_formats": scopes[name], "observed_asset_count": len(pools[name])}
                           for name in selected],
        "unselected_root_ids": sorted(pools.keys() - set(selected)),
        "collisions": conflicts,
    }


def actual(base, script):
    projects = base / "game export inputs"
    projects.mkdir()
    paths = {
        "Common": ["ui/icon.png", "terrain/tile.png", "ui/Case.png", "共通/星.png",
                   "atlas/main.webp", "photo/splash.jpg"],
        "Android": ["ui/icon.png", "other/tile.png", "ui/case.png", "共通/星.png",
                    "atlas/main.webp", "photo/splash.jpg"],
        "iOS": ["ui/icon.png", "共通/星.png", "atlas/main.webp", "photo/splash.jpg"],
        "Separate": ["package/icon.png", "ui/case.png"],
        "Optional": [],
    }
    scopes = {"Common": ["png", "jpeg", "webp"], "Android": ["png", "webp"],
              "iOS": ["png", "jpeg"], "Separate": ["png"], "Optional": ["png"]}
    options = {"Common": ["--jpeg", "--webp"], "Android": ["--webp"],
               "iOS": ["--jpeg"], "Separate": [], "Optional": []}
    fmt = {".png": "png", ".jpg": "jpeg", ".webp": "webp"}
    payloads = {".jpg": (SOURCE / "tests/fixtures/jpeg/orientation-6.jpg").read_bytes(),
                ".webp": (SOURCE / "tests/fixtures/webp/aligned.webp").read_bytes()}
    pools = {}
    jobs, dirty_jobs = [], []
    for i, (name, labels) in enumerate(paths.items()):
        tree = projects / name
        tree.mkdir()
        for path in reversed(labels):
            suffix = Path(path).suffix
            data = png(16+16*(i%2), 16, i+40) if suffix == ".png" else payloads[suffix]
            put(tree, path, data)
        pools[name] = [path for path in labels if fmt[Path(path).suffix] in scopes[name]]
        job = {"id": name, "root": str(tree), "options": options[name],
               "require_assets": name != "Optional"}
        jobs.append(job)
        dirty_jobs.append({**job, "options": [*job["options"], "--max-file-bytes", "1"]}
                          if name == "Separate" else job)

    before = snapshot(projects)
    clean, dirty = base / "clean reports", base / "findings reports"
    preflight(base, jobs, base / "clean.json", clean, 0)
    preflight(base, list(reversed(dirty_jobs)), base / "dirty.json", dirty, 1)
    assert snapshot(projects) == before

    selections = [
        ("Common", "Android"), ("Common", "iOS"), ("Android", "iOS"),
        ("Common", "Separate"), ("Separate", "Optional"), ("Common", "Android", "iOS"),
        ("Common", "Android", "iOS", "Separate", "Optional"), ("Optional", "Common"),
    ]
    before_wire = []
    for reports, status in ((clean, 0), (dirty, 1)):
        statuses = {name: status if name == "Separate" else 0 for name in paths}
        for roots in selections:
            model = expected(pools, scopes, statuses, roots)
            code = int(bool(model["collision_count"]))
            raw = check(base, script, reports, roots, code)
            assert raw == wire(model), (roots, model)
            assert check(base, script, reports, tuple(reversed(roots)), code) == raw
            before_wire.append((reports, roots, code, raw))
    assert expected(pools, scopes, {name: 0 for name in paths}, ("Common", "Android"))["collisions"] == [
        {"path": "atlas/main.webp", "roots": ["Android", "Common"]},
        {"path": "ui/icon.png", "roots": ["Android", "Common"]},
        {"path": "共通/星.png", "roots": ["Android", "Common"]},
    ]
    # Same basenames across different directories and case-only full paths
    # are not this exact full-key check; explicitly unselected roots do not
    # participate even when they share keys with selected roots.
    assert not expected(pools, scopes, {name: 0 for name in paths},
                        ("Common", "Separate"))["collisions"]
    assert expected(pools, scopes, {name: 0 for name in paths},
                    ("Common", "Android", "iOS"))["conflicting_record_count"] == 10
    # Actual incomplete or non-JSON reports are refused, even in an
    # unselected root. An output directory must represent a complete run.
    incomplete = base / "incomplete"
    subset = [*jobs[:3], {**jobs[3], "options": ["--max-entries", "1"]}]
    preflight(base, subset, base / "incomplete.json", incomplete, 2)
    check(base, script, incomplete, ("Common", "Android"), 2)
    text = base / "non-json"
    subset = [*jobs[:3], {**jobs[3], "report_format": "summary"}]
    preflight(base, subset, base / "non-json.json", text, 0)
    check(base, script, text, ("Common", "Android"), 2)
    for roots in ((), ("Common",), ("Common", "Common"), ("common", "Android"),
                  ("Common", "missing"), tuple(f"Root{i}" for i in range(65))):
        check(base, script, clean, roots, 2)
    # Index order and unrelated labels/files do not affect output.
    indexpath = clean / "results.json"
    index = json.loads(indexpath.read_bytes())
    index["roots"].reverse()
    for row in index["roots"]:
        row["root"] = "not-an-existing-input"
    indexpath.write_bytes(wire(index))
    (clean / "unlisted.json").write_bytes(b"not an inventory")
    # Existing source roots are removed; all accepted comparisons still
    # yield identical bytes from canonical archived reports.
    shutil.rmtree(projects)
    for reports, roots, code, raw in before_wire:
        assert check(base, script, reports, roots, code) == raw
    return clean


def controls(base, script, clean):
    tests = base / "controls"
    tests.mkdir()
    source_index = json.loads((clean / "results.json").read_bytes())
    selected = ("Common", "Android")
    mutations = (
        lambda x: x["roots"][0].update(report="../outside.json"),
        lambda x: x["roots"][0].update(json_matches_status=False),
        lambda x: x["roots"][0].update(report_bytes=x["roots"][0]["report_bytes"]+1),
        lambda x: x["roots"][0].update(scanner_exit_code=1),
        lambda x: x["roots"].append(copy.deepcopy(x["roots"][0])),
        lambda x: x.update(exit_code=1),
        lambda x: x["roots"][0].update(id="bad/id"),
        lambda x: x.update(schema_version=True),
    )
    for i, mutate in enumerate(mutations):
        project = tests / f"index-{i}"
        shutil.copytree(clean, project)
        doc = copy.deepcopy(source_index)
        mutate(doc)
        (project / "results.json").write_bytes(wire(doc))
        check(base, script, project, selected, 2)
    late = next(row for row in source_index["roots"] if row["id"] == "iOS")
    for i, raw in enumerate((b"{", b"\xff", b'{"a":1,"a":2}',
                             wire(inventory(["same.png", "same.png"])),
                             wire(inventory(["../outside.png"])),
                             wire(inventory(["bad\ud800.png"])),
                             wire({**inventory(["one.png"]), "complete": False}),
                             wire({**inventory(["one.png"]), "issues": [
                                 {"severity": "warning", "code": "TEST", "path": "", "message": "contradiction"}]}))):
        project = tests / f"late-{i}"
        shutil.copytree(clean, project)
        doc = copy.deepcopy(source_index)
        next(row for row in doc["roots"] if row["id"] == late["id"])["report_bytes"] = len(raw)
        (project / "results.json").write_bytes(wire(doc))
        (project / late["report"]).write_bytes(raw)
        check(base, script, project, selected, 2)
    missing = tests / "missing"
    shutil.copytree(clean, missing)
    (missing / late["report"]).unlink()
    check(base, script, missing, selected, 2)
    try:
        alias = tests / "link"
        alias.symlink_to(clean, target_is_directory=True)
    except (OSError, NotImplementedError):
        links = 0
    else:
        check(base, script, alias, selected, 2)
        leaf = tests / "linked-leaf"
        shutil.copytree(clean, leaf)
        (leaf / late["report"]).unlink()
        (leaf / late["report"]).symlink_to(clean / late["report"])
        check(base, script, leaf, selected, 2)
        idx = tests / "linked-index"
        shutil.copytree(clean, idx)
        (idx / "results.json").unlink()
        (idx / "results.json").symlink_to(clean / "results.json")
        check(base, script, idx, selected, 2)
        links = 3
    return len(mutations)+8+1+links


def limits(base, script):
    tests = base / "bounds"
    tests.mkdir()
    # Synthetic report labels, not files: preserve distinct normalization
    # spellings and full paths regardless of the native filesystem.
    pools = {"A": ["x/e\u0301.png", "x/é.png", "x/Case.png", "a/tile.png"],
             "B": ["x/e\u0301.png", "x/é.png", "x/case.png", "b/tile.png"]}
    unicode_run = tests / "raw-unicode"
    synthetic_preflight(unicode_run, [(name, inventory(paths)) for name, paths in pools.items()])
    model = expected(pools, {n: ["png"] for n in pools}, {n: 0 for n in pools}, ("A", "B"))
    assert model["collision_count"] == 2 and model["conflicting_record_count"] == 4
    assert check(base, script, unicode_run, ("B", "A"), 1) == wire(model)

    # 64 exact roots sharing a key produce one group, not 2,016 pairs.
    for count in (64, 65):
        names = [f"Root{i:02}" for i in range(count)]
        target = tests / f"roots-{count}"
        synthetic_preflight(target, [(name, inventory(["same.png"])) for name in names])
        result = check(base, script, target, names[:64], 1 if count == 64 else 2)
        if result:
            data = json.loads(result)
            assert data["collision_count"] == 1 and data["conflicting_record_count"] == 64
            assert data["collisions"] == [{"path": "same.png", "roots": names}]
    # Exactly 20k selected records accepted, +1 refused. The unselected
    # inventory is thoroughly validated but its records are excluded.
    for count in (10000, 10001):
        target = tests / f"records-{count}"
        names = [f"tiles/{i:05}.png" for i in range(count)]
        synthetic_preflight(target, [(name, inventory(names)) for name in ("A", "B")]
                             + [("Unselected", inventory(["tiles/00000.png"]))])
        result = check(base, script, target, ("A", "B"), 1 if count == 10000 else 2)
        if result:
            data = json.loads(result)
            assert data["collision_count"] == 10000 and data["conflicting_record_count"] == 20000
            assert data["unselected_root_ids"] == ["Unselected"]

    # Exact output wire limit, including final LF and ASCII escaping.
    unit = expected({"A": ["x"], "B": ["x"]}, {"A": ["png"], "B": ["png"]},
                    {"A": 0, "B": 0}, ("A", "B"))
    size = MAX_OUTPUT-len(wire(unit))+1
    for i, n in enumerate((size, size+1)):
        target = tests / f"wire-{i}"
        synthetic_preflight(target, [(name, inventory(["x"*n])) for name in ("A", "B")])
        out = check(base, script, target, ("A", "B"), 1 if i == 0 else 2)
        if out:
            assert len(out) == MAX_OUTPUT
        shutil.rmtree(target)

    target = tests / "index-size"
    synthetic_preflight(target, [(name, inventory(["one.png"])) for name in ("A", "B")])
    idx = target / "results.json"
    raw = idx.read_bytes()
    idx.write_bytes(raw + b" "*(1024*1024-len(raw)))
    check(base, script, target, ("A", "B"), 1)
    with idx.open("ab") as out:
        out.write(b" ")
    check(base, script, target, ("A", "B"), 2)
    # Individual/aggregate input caps are checked from the strict index
    # before reading any oversized canonical leaves.
    target = tests / "report-size"
    synthetic_preflight(target, [(name, inventory(["one.png"])) for name in ("A", "B", "C")])
    idx = target / "results.json"
    doc = json.loads(idx.read_bytes())
    doc["roots"][0]["report_bytes"] = 32*1024*1024+1
    idx.write_bytes(wire(doc))
    check(base, script, target, ("A", "B"), 2)
    for row in doc["roots"]:
        row["report_bytes"] = 32*1024*1024
    idx.write_bytes(wire(doc))
    check(base, script, target, ("A", "B"), 2)
    if os.name == "posix" and Path("/dev/full").exists():
        with Path("/dev/full").open("wb") as out:
            proc = subprocess.run([sys.executable, script, unicode_run, "--root", "A", "--root", "B"],
                                  stdout=out, stderr=subprocess.PIPE, check=False, timeout=45)
        assert proc.returncode == 2 and b"Could not write overlay verification" in proc.stderr


def main():
    with tempfile.TemporaryDirectory(prefix="asset-overlay-check-") as name:
        base = Path(name).resolve()
        (base / "caller").mkdir()
        helpers = base / "helpers"
        helpers.mkdir()
        for file in ("compare_inventory.py", "compare_preflight.py", "verify_inventory.py",
                     "verify_preflight.py", "freeze_requirements.py", "verify_overlay.py"):
            shutil.copyfile(SOURCE / "examples/ci" / file, helpers / file)
        script = helpers / "verify_overlay.py"
        clean = actual(base, script)
        count = controls(base, script, clean)
        limits(base, script)
        assert not list(base.rglob("__pycache__"))
        print(f"PASS: actual five-root clean/findings preflights, 16 explicit overlay models, "
              f"16 reordered + 16 archived byte matches; 8 actual setup/selection refusals; "
              f"{count} malformed/link controls; exact raw Unicode keys, selected scopes, "
              "64/65 root and 20,000 selected records, 8 MiB result and source bounds; no writes")


if __name__ == "__main__":
    main()
