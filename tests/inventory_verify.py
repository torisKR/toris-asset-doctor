"""Exercise named inventory requirements against actual release reports."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parents[1]
HELPERS = SOURCE / "examples/ci"
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", SOURCE / "target"))
DOCTOR = (TARGET / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()
SCOPES = [([], 1, ["png"]), (["--jpeg"], 3, ["png", "jpeg"]),
          (["--webp"], 4, ["png", "webp"]), (["--jpeg", "--webp"], 4, ["png", "jpeg", "webp"])]


def snapshot(base):
    return {str(p.relative_to(base)): (p.stat().st_mtime_ns, p.stat().st_mode,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in base.rglob("*")}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")


def manifest(formats, requirements):
    return {"schema_version": 1, "selected_formats": formats, "required_assets": requirements}


def scan(root, flags, path, expected_code):
    proc = subprocess.run([str(DOCTOR), "scan", "--json", *flags, "--", str(root)],
                          capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected_code, (proc.returncode, proc.stdout, proc.stderr)
    path.write_bytes(proc.stdout)
    return json.loads(proc.stdout)


def invoke(base, report, requirements, expected):
    before = snapshot(base)
    proc = subprocess.run([sys.executable, str(base / "scripts/verify_inventory.py"),
                           str(report), str(requirements)], cwd=base / "caller",
                          capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
    assert snapshot(base) == before, "verifier modified inputs, assets, or its copied scripts"
    if expected == 2:
        assert not proc.stdout and proc.stderr.startswith(b"Cannot verify inventory:"), proc
        return None, b""
    assert not proc.stderr and proc.stdout.endswith(b"\n") and b"\r" not in proc.stdout, proc
    result = json.loads(proc.stdout)
    assert set(result) == {"verification_schema_version", "source_schema_version", "selected_formats",
                           "required_asset_count", "matched_count", "missing", "metadata_mismatches"}
    assert result["verification_schema_version"] == 1
    assert result["required_asset_count"] == result["matched_count"] + len(result["missing"]) + len(result["metadata_mismatches"])
    assert bool(result["missing"] or result["metadata_mismatches"]) == (expected == 1)
    return result, proc.stdout


def put(root, relative, payload):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def fixture_roots(base):
    sources = [base / name for name in ("before project", "after project", "invalid-only", "empty")]
    for root in sources:
        root.mkdir()
    before, after, invalid, _ = sources
    gem = (SOURCE / "examples/demo/clean/gem.png").read_bytes()
    tile = (SOURCE / "examples/demo/clean/tile.png").read_bytes()
    jpeg = (SOURCE / "tests/fixtures/jpeg/baseline-exif.jpg").read_bytes()
    webp = (SOURCE / "tests/fixtures/webp/aligned.webp").read_bytes()
    for root in (before, after):
        put(root, "ui/icon.png" if root == before else "ui/replacement.png", gem)
        put(root, "ui/Case.png" if root == before else "ui/case.png", gem)
        put(root, "共有 art/splash.png", tile)
        put(root, "photo/title.jpg", jpeg)
        put(root, "textures/atlas.webp", webp)
    put(after, "bad.png", b"not a PNG")
    put(invalid, "ui/icon.png", b"not a PNG")
    # A file at a manifest/report label in the caller's own cwd must never
    # satisfy a missing requirement or invalidate an observed metadata record.
    put(base / "caller", "ui/icon.png", b"not the scanned image")
    return sources


def require_rows(formats, after=False):
    result = [
        {"path": "共有 art/splash.png", "width": 32, "height": 32},
        {"path": "ui/replacement.png" if after else "ui/icon.png", "format": "png", "width": 16, "height": 16},
        {"path": "ui/case.png" if after else "ui/Case.png"},
    ]
    if "jpeg" in formats:
        result.append({"path": "photo/title.jpg", "format": "jpeg"})
    if "webp" in formats:
        result.append({"path": "textures/atlas.webp", "format": "webp", "width": 32, "height": 16})
    return result


def actual_cases(base):
    before, after, invalid, empty = fixture_roots(base)
    reports = base / "explicit reports"
    reports.mkdir()
    requirements = reports / "expected.json"
    scope_reports = []
    runs, refusals = 0, 0
    for i, (flags, schema, formats) in enumerate(SCOPES):
        paths = [reports / f"{i}-{name}.json" for name in ("before", "after", "invalid", "empty", "partial")]
        old, new, bad, zero, partial = [
            scan(root, scan_flags, path, code)
            for root, scan_flags, path, code in zip(
                (before, after, invalid, empty, before), (flags, flags, flags, flags, flags + ["--max-entries", "1"]),
                paths, (0, 1, 1, 0, 2))
        ]
        assert old["schema_version"] == new["schema_version"] == schema
        assert old["complete"] and new["complete"] and new["issues"] and bad["complete"] and bad["issues"]
        assert not bad["assets"] and zero["complete"] and not zero["assets"] and not partial["complete"]
        # The renamed replacement has the same metadata, so aggregate counts,
        # selected bytes, and pixels alone cannot detect the missing icon.
        assert sum(a["bytes"] for a in old["assets"]) == sum(a["bytes"] for a in new["assets"])
        assert len(old["assets"]) == len(new["assets"])
        assert sum(a["width"] * a["height"] for a in old["assets"]) == sum(a["width"] * a["height"] for a in new["assets"])
        expected = require_rows(formats)
        write_json(requirements, manifest(formats, expected))
        success, wire = invoke(base, paths[0], requirements, 0)
        assert success == {"verification_schema_version": 1, "source_schema_version": schema,
                           "selected_formats": formats, "required_asset_count": len(expected),
                           "matched_count": len(expected), "missing": [], "metadata_mismatches": []}
        failure, _ = invoke(base, paths[1], requirements, 1)
        assert failure["missing"] == [{"path": "ui/Case.png"},
                                      {"path": "ui/icon.png", "format": "png", "width": 16, "height": 16}]
        assert not failure["metadata_mismatches"] and failure["matched_count"] == len(expected) - 2
        for report in paths[2:4]:
            result, _ = invoke(base, report, requirements, 1)
            assert result["matched_count"] == 0 and result["missing"] == sorted(expected, key=lambda row: row["path"])
        invoke(base, paths[4], requirements, 2)
        refusals += 1
        # A complete scanner exit 1 isn't proof that named requirements failed.
        write_json(requirements, manifest(formats, require_rows(formats, after=True)))
        assert invoke(base, paths[1], requirements, 0)[0] == success
        # Wrong dimensions and wrong selected format are metadata mismatches,
        # not absent paths. One expectation deliberately has no format.
        wrong = [{"path": "共有 art/splash.png", "width": 32, "height": 31},
                 {"path": "ui/icon.png", "format": "png", "width": 15, "height": 16}]
        mismatches = [
            {"path": "ui/icon.png", "expected": {"format": "png", "width": 15, "height": 16},
             "observed": {"format": "png", "width": 16, "height": 16}},
            {"path": "共有 art/splash.png", "expected": {"width": 32, "height": 31},
             "observed": {"format": "png", "width": 32, "height": 32}},
        ]
        if "jpeg" in formats:
            wrong.append({"path": "photo/title.jpg", "format": "png"})
            mismatches.append({"path": "photo/title.jpg", "expected": {"format": "png"},
                               "observed": {"format": "jpeg", "width": 17, "height": 29}})
        if "webp" in formats:
            wrong.append({"path": "textures/atlas.webp", "format": "png", "width": 32, "height": 16})
            mismatches.append({"path": "textures/atlas.webp", "expected": {"format": "png", "width": 32, "height": 16},
                               "observed": {"format": "webp", "width": 32, "height": 16}})
        write_json(requirements, manifest(formats, wrong))
        result, mismatch_wire = invoke(base, paths[0], requirements, 1)
        assert result["matched_count"] == 0 and not result["missing"]
        assert result["metadata_mismatches"] == sorted(mismatches, key=lambda row: row["path"])
        # Reverse arrays and expectation field order, preserve exact output.
        old["assets"].reverse()
        old["issues"].reverse()
        reordered = reports / f"{i}-reordered.json"
        write_json(reordered, old)
        write_json(requirements, manifest(formats, [dict(reversed(list(row.items()))) for row in reversed(wrong)]))
        assert invoke(base, reordered, requirements, 1)[1] == mismatch_wire
        write_json(requirements, manifest(formats, list(reversed(expected))))
        assert invoke(base, reordered, requirements, 0)[1] == wire
        scope_reports.append((paths[0], paths[3], formats))
        runs += 8
    # Refuse every other selected scope, including an empty report, rather than
    # inferring scope from observed inventories or from the required paths.
    for report, zero, formats in scope_reports:
        for _, _, other in scope_reports:
            if other != formats:
                write_json(requirements, manifest(other, [{"path": "ui/icon.png"}]))
                invoke(base, report, requirements, 2)
                invoke(base, zero, requirements, 2)
                refusals += 2
    # The verifier must still work after the actual source trees disappear.
    for root in (before, after, invalid, empty):
        shutil.rmtree(root)
    for report, _, formats in scope_reports:
        write_json(requirements, manifest(formats, require_rows(formats)))
        invoke(base, report, requirements, 0)
        runs += 1
    return reports, scope_reports, runs, refusals


def report(assets=None, schema=1, formats=None):
    assets = [] if assets is None else assets
    result = {"schema_version": schema, "complete": True, "entries_seen": len(assets),
              "assets": assets, "issues": []}
    if schema == 4:
        result["selected_formats"] = formats or ["png", "webp"]
    return result


def row(path, width=1, height=1, **extra):
    return {"path": path, "width": width, "height": height, "bytes": 33, **extra}


def synthetic_controls(base, reports, scope_reports):
    source, contract = reports / "synthetic.json", reports / "synthetic-requirements.json"
    # Exact string keys are independent of the local filesystem's case and
    # Unicode normalization behavior. These rows are synthetic metadata.
    names = ["ui/Icon.png", "ui/icon.png", "ui/caf\u00e9.png", "ui/cafe\u0301.png"]
    data = report([row(name) for name in names] + [row("huge.png", (1 << 31) - 1, (1 << 31) - 1)])
    write_json(source, data)
    expected = [{"path": name} for name in reversed(names)]
    expected.append({"path": "huge.png", "format": "png", "width": (1 << 31) - 1, "height": (1 << 31) - 1})
    write_json(contract, manifest(["png"], expected))
    assert invoke(base, source, contract, 0)[0]["matched_count"] == 5
    data["assets"] = [a for a in data["assets"] if a["path"] not in (names[0], names[2])]
    write_json(source, data)
    result, _ = invoke(base, source, contract, 1)
    assert result["missing"] == [{"path": names[0]}, {"path": names[2]}]
    assert result["matched_count"] == 3

    # The explicit format's native maximum is inclusive. This is an
    # intentionally synthetic metadata control, not an image decode claim.
    write_json(source, report([
        row("max.jpg", 65535, 65535, format="jpeg", bytes=15),
        row("max.webp", 16384, 16384, format="webp", bytes=26),
    ], schema=4, formats=["png", "jpeg", "webp"]))
    write_json(contract, manifest(["png", "jpeg", "webp"], [
        {"path": "max.webp", "format": "webp", "width": 16384, "height": 16384},
        {"path": "max.jpg", "format": "jpeg", "width": 65535, "height": 65535},
    ]))
    assert invoke(base, source, contract, 0)[0]["matched_count"] == 2

    valid_manifest = manifest(["png"], [{"path": "ui/icon.png"}])
    valid_report = scope_reports[0][0]
    malformed = [None, [], {}, dict(valid_manifest, schema_version=True), dict(valid_manifest, schema_version=2),
                 dict(valid_manifest, extra=1), dict(valid_manifest, required_assets=[]),
                 dict(valid_manifest, required_assets={}), dict(valid_manifest, required_assets=[{}]),
                 dict(valid_manifest, required_assets=[{"path": "a"}, {"path": "a"}]),
                 dict(valid_manifest, required_assets=[{"path": "p", "width": 1}]),
                 dict(valid_manifest, required_assets=[{"path": "p", "height": 1}]),
                 dict(valid_manifest, required_assets=[{"path": "p", "unknown": 1}]),
                 dict(valid_manifest, required_assets=[{"path": "p"}] * 20001)]
    for scope in (None, "png", [], ["jpeg"], ["png", "jpeg", "jpeg"], ["webp", "png"], ["png", "bad"]):
        malformed.append(dict(valid_manifest, selected_formats=scope))
    for path in (None, "", 1, "/a.png", "../a.png", "a//b.png", "a/./b.png", "a/../b.png",
                 "a\\b.png", "a\0.png", "a\n.png", "a\u202e.png", "a\ud800.png"):
        malformed.append(manifest(["png"], [{"path": path}]))
    for fmt in (None, 1, [], "jpg", "PNG", "jpeg", "webp"):
        malformed.append(manifest(["png"], [{"path": "p", "format": fmt}]))
    for dim in (None, True, 0, -1, 1.0, "1", 1 << 31):
        for key in ("width", "height"):
            requirement = {"path": "p", "width": 1, "height": 1}
            requirement[key] = dim
            malformed.append(manifest(["png"], [requirement]))
    for fmt, limit in (("jpeg", 65535), ("webp", 16384)):
        malformed.append(manifest(["png", fmt], [{"path": "p", "format": fmt, "width": limit + 1, "height": 1}]))
    invalid = 0
    for value in malformed:
        write_json(contract, value)
        invoke(base, valid_report, contract, 2)
        invalid += 1
    for raw in (b'{"schema_version":1,"schema_version":1,"selected_formats":["png"],"required_assets":[{"path":"p"}]}',
                b'{"schema_version":1,"selected_formats":["png"],"required_assets":[{"path":"p","path":"q"}]}',
                b'{"schema_version":1,"selected_formats":["png"],"required_assets":[{"path":"p","width":NaN,"height":1}]}',
                b'{} trailing', b'\xff', b'', b'[' * 2000 + b']' * 2000):
        contract.write_bytes(raw)
        invoke(base, valid_report, contract, 2)
        invalid += 1
    invoke(base, valid_report, reports / "not found.json", 2)
    invalid += 1

    write_json(contract, valid_manifest)
    bad_reports = [None, [], {}, dict(report(), schema_version=2), dict(report(), complete=False),
                   dict(report(), complete=1), dict(report(), entries_seen=False),
                   dict(report(), entries_seen=20001), dict(report([row("a")]), entries_seen=0),
                   dict(report(), issues=[{"severity": "unknown", "path": ".", "code": "X", "message": "m"}]),
                   report([row("a"), row("a")]), report([row("a", 0)]), report([row("a", 1 << 31)]),
                   report([row("a", bytes=32)]), report([row("../a")]),
                   report([row("a", format="png")]), report([row("a", format="webp")], schema=3),
                   dict(report(schema=4), selected_formats=["png"])]
    for value in bad_reports:
        write_json(source, value)
        invoke(base, source, contract, 2)
        invalid += 1
    for raw in (b'{"schema_version":1,"schema_version":1,"complete":true,"entries_seen":0,"assets":[],"issues":[]}',
                b'{"schema_version":1,"complete":true,"entries_seen":1,"assets":[{"path":"x","width":1,"width":2,"height":1,"bytes":33}],"issues":[]}',
                b'{} trailing', b'\xff', b''):
        source.write_bytes(raw)
        invoke(base, source, contract, 2)
        invalid += 1
    invoke(base, reports / "not found.json", contract, 2)
    invalid += 1

    # A native output failure must not masquerade as a successful gate.
    output_failure = 0
    full = Path("/dev/full")
    if os.name != "nt" and full.is_char_device():
        before = snapshot(base)
        with full.open("wb") as stream:
            proc = subprocess.run([sys.executable, str(base / "scripts/verify_inventory.py"),
                                   str(valid_report), str(contract)], cwd=base / "caller",
                                  stdout=stream, stderr=subprocess.PIPE, check=False, timeout=30)
        assert proc.returncode == 2 and proc.stderr == b"Could not write inventory verification\n", proc.stderr
        assert snapshot(base) == before
        output_failure = 1
    return 3, invalid, output_failure


def main():
    with tempfile.TemporaryDirectory(prefix="asset-inventory-verify-") as tmp:
        base = Path(tmp).resolve()
        scripts = base / "scripts"
        scripts.mkdir()
        (base / "caller").mkdir()
        for helper in ("compare_inventory.py", "verify_inventory.py"):
            shutil.copyfile(HELPERS / helper, scripts / helper)
        reports, pairs, actual, refused = actual_cases(base)
        synthetic, malformed, output_failure = synthetic_controls(base, reports, pairs)
        print(f"PASS: {actual} checks of actual complete reports, {refused} actual scope/incomplete refusals; "
              f"{synthetic} synthetic exact-label/bound controls, {malformed} invalid input refusals, "
              f"{output_failure} OS output failure controls")


if __name__ == "__main__":
    main()
