"""Exercise the read-only inventory comparison example against actual release reports."""
import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib


SOURCE = Path(__file__).resolve().parents[1]
COMPARATOR = SOURCE / "examples/ci/compare_inventory.py"
TARGET = Path(os.environ.get("CARGO_TARGET_DIR", SOURCE / "target"))
DOCTOR = (TARGET / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()
U64_MAX = (1 << 64) - 1
SCOPES = [([], 1, ["png"]), (["--jpeg"], 3, ["png", "jpeg"]),
          (["--webp"], 4, ["png", "webp"]),
          (["--jpeg", "--webp"], 4, ["png", "jpeg", "webp"])]


def png(width, height, color, level=9):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = (b"\0" + bytes(color) * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, level)) + chunk(b"IEND", b""))


def put(root, expected, path, payload, fmt, width, height):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(payload)
    if fmt:
        expected[path] = {"format": fmt, "width": width, "height": height, "bytes": len(payload)}


def fixtures(base):
    roots = [base / "before project", base / "after project"]
    maps = [{}, {}]
    for root in roots:
        root.mkdir()
    red, blue = (220, 30, 60, 255), (30, 90, 220, 255)
    same_old, same_new = png(8, 8, red, 0), png(8, 8, blue, 0)
    assert same_old != same_new and len(same_old) == len(same_new)
    byte_old, byte_new = png(8, 8, red, 0), png(8, 8, red, 9)
    assert len(byte_old) != len(byte_new)
    gem = (SOURCE / "examples/demo/clean/gem.png").read_bytes()
    tile = (SOURCE / "examples/demo/clean/tile.png").read_bytes()
    jpeg = SOURCE / "tests/fixtures/jpeg"
    webp = SOURCE / "tests/fixtures/webp"
    for index, (root, expected) in enumerate(zip(roots, maps)):
        after = index == 1
        put(root, expected, "sprites/hero.png", png(32 if after else 16, 16, red), "png", 32 if after else 16, 16)
        put(root, expected, "tiles/byte-only.png", byte_new if after else byte_old, "png", 8, 8)
        put(root, expected, "same-metadata.png", same_new if after else same_old, "png", 8, 8)
        put(root, expected, "공유 sprites/unchanged.png", gem, "png", 16, 16)
        put(root, expected, "ui/case.png" if after else "ui/Case.png", gem, "png", 16, 16)
        put(root, expected, "new/added.png" if after else "ui/retired.png", tile, "png", 32, 32)
        put(root, expected, "invalid-after.png", b"not a PNG" if after else gem, None if after else "png", 16, 16)
        photo = "progressive.jpg" if after else "baseline-exif.jpg"
        put(root, expected, "photos/hero.jpg", (jpeg / photo).read_bytes(), "jpeg", 41 if after else 17, 13 if after else 29)
        orientation = "orientation-6.jpg" if after else "orientation-1.jpg"
        put(root, expected, "photos/orientation.jpg", (jpeg / orientation).read_bytes(), "jpeg", 1200, 800)
        photo = "gray.jpg" if after else "cmyk.jpg"
        put(root, expected, "photos/new.jpg" if after else "photos/old.jpg", (jpeg / photo).read_bytes(), "jpeg", 8 if after else 25, 19 if after else 7)
        texture = "aligned.webp" if after else "simple-lossy.webp"
        put(root, expected, "textures/atlas.webp", (webp / texture).read_bytes(), "webp", 32 if after else 13, 16 if after else 9)
        put(root, expected, "textures/static.webp", (webp / "aligned.webp").read_bytes(), "webp", 32, 16)
        texture = "extended-alpha.webp" if after else "simple-lossless.webp"
        put(root, expected, "textures/new.webp" if after else "textures/old.webp", (webp / texture).read_bytes(), "webp", 16 if after else 17, 8 if after else 11)
    assert (jpeg / "orientation-1.jpg").read_bytes() != (jpeg / "orientation-6.jpg").read_bytes()
    assert maps[0]["photos/orientation.jpg"] == maps[1]["photos/orientation.jpg"]
    return roots, maps


def scan(root, flags, path, expected_code):
    proc = subprocess.run([str(DOCTOR), "scan", "--json", *flags, "--", str(root)],
                          capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected_code, (proc.returncode, proc.stdout, proc.stderr)
    path.write_bytes(proc.stdout)
    return json.loads(proc.stdout)


def write_report(path, data):
    path.write_text(json.dumps(data, ensure_ascii=True), encoding="utf-8")


def invoke(cwd, before, after, expected=0):
    proc = subprocess.run([sys.executable, str(COMPARATOR), str(before), str(after)],
                          cwd=cwd, capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
    if expected == 2:
        assert not proc.stdout and proc.stderr.startswith(b"Cannot compare inventories:"), proc
        return None, b""
    assert not proc.stderr, proc.stderr
    return json.loads(proc.stdout), proc.stdout


def snapshot(base):
    return {str(p.relative_to(base)): (p.stat().st_mtime_ns, p.stat().st_mode,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in base.rglob("*")}


def expected_totals(rows):
    return {"asset_count": len(rows), "file_bytes": sum(row["bytes"] for row in rows.values()),
            "encoded_pixels": sum(row["width"] * row["height"] for row in rows.values())}


def assert_real_comparison(comparison, schema, formats, maps):
    old, new = [{path: row for path, row in records.items() if row["format"] in formats} for records in maps]
    added = ["new/added.png", "ui/case.png"]
    removed = ["invalid-after.png", "ui/Case.png", "ui/retired.png"]
    changed = ["sprites/hero.png", "tiles/byte-only.png"]
    unchanged = 2
    if "jpeg" in formats:
        added += ["photos/new.jpg"]
        removed += ["photos/old.jpg"]
        changed += ["photos/hero.jpg"]
        unchanged += 1
    if "webp" in formats:
        added += ["textures/new.webp"]
        removed += ["textures/old.webp"]
        changed += ["textures/atlas.webp"]
        unchanged += 1
    assert comparison["comparison_schema_version"] == 1
    assert comparison["source_schema_version"] == schema and comparison["selected_formats"] == formats
    assert comparison["added"] == [{"path": p, **new[p]} for p in sorted(added)]
    assert comparison["removed"] == [{"path": p, **old[p]} for p in sorted(removed)]
    assert comparison["metadata_changed"] == [{"path": p, "before": old[p], "after": new[p]} for p in sorted(changed)]
    assert comparison["unchanged_count"] == unchanged
    before, after = expected_totals(old), expected_totals(new)
    assert comparison["before"] == before and comparison["after"] == after
    assert comparison["delta"] == {key: after[key] - before[key] for key in before}
    return comparison


def actual_cases(base):
    roots, maps = fixtures(base)
    empty = base / "empty-caller"
    empty.mkdir()
    reports = base / "explicit reports"
    reports.mkdir()
    pairs = []
    paths_empty = []
    runs = 0
    for i, (flags, schema, formats) in enumerate(SCOPES):
        before, after = [reports / f"{i}-{name}.json" for name in ("before", "after")]
        old = scan(roots[0], flags, before, 0)
        new = scan(roots[1], flags, after, 1)
        for report, expected in zip((old, new), maps):
            assert report["complete"] is True and report["schema_version"] == schema
            actual = {row["path"]: {"format": row.get("format", "png"), "width": row["width"],
                    "height": row["height"], "bytes": row["bytes"]} for row in report["assets"]}
            assert actual == {path: row for path, row in expected.items() if row["format"] in formats}
        assert new["issues"], "complete scan with findings is a valid inventory"
        # The report labels do not exist under the comparison's own cwd.
        assert not any((empty / path).exists() for path in maps[0])
        before_snapshot = snapshot(base)
        comp, wire = invoke(empty, before, after)
        assert_real_comparison(comp, schema, formats, maps)
        assert invoke(empty, before, after)[1] == wire
        reverse, _ = invoke(empty, after, before)
        assert reverse["delta"] == {key: -value for key, value in comp["delta"].items()}
        assert reverse["added"] == comp["removed"] and reverse["removed"] == comp["added"]
        assert reverse["metadata_changed"] == [dict(row, before=row["after"], after=row["before"])
                                               for row in comp["metadata_changed"]]
        same, _ = invoke(empty, before, before)
        assert not (same["added"] or same["removed"] or same["metadata_changed"])
        assert same["unchanged_count"] == len(old["assets"]) and all(v == 0 for v in same["delta"].values())
        assert snapshot(base) == before_snapshot
        shuffled = reports / f"{i}-reordered.json"
        old["assets"].reverse()
        old["issues"].reverse()
        write_report(shuffled, old)
        before_snapshot = snapshot(base)
        assert invoke(empty, shuffled, after)[1] == wire
        assert snapshot(base) == before_snapshot
        zero = reports / f"{i}-empty.json"
        scan(empty, flags, zero, 0)
        comp_zero, _ = invoke(empty, zero, zero)
        assert comp_zero["selected_formats"] == formats and all(v == 0 for v in comp_zero["delta"].values())
        assert comp_zero["before"] == {"asset_count": 0, "file_bytes": 0, "encoded_pixels": 0}
        pairs.append((before, after))
        paths_empty.append(zero)
        runs += 6
    # Different selected scopes must be rejected even when both are empty.
    before_snapshot = snapshot(base)
    invalid = 0
    for i in range(len(paths_empty)):
        for j in range(i + 1, len(paths_empty)):
            invoke(empty, paths_empty[i], paths_empty[j], 2)
            invoke(empty, pairs[j][0], pairs[i][1], 2)
            invalid += 2
    assert snapshot(base) == before_snapshot
    incomplete = reports / "incomplete.json"
    assert scan(roots[0], ["--max-entries", "1"], incomplete, 2)["complete"] is False
    before_snapshot = snapshot(base)
    invoke(empty, incomplete, pairs[0][0], 2)
    invoke(empty, pairs[0][0], incomplete, 2)
    assert snapshot(base) == before_snapshot
    return empty, reports, pairs, runs, invalid + 2


def report(schema=1, assets=None, formats=None):
    assets = [] if assets is None else assets
    result = {"schema_version": schema, "complete": True, "entries_seen": len(assets), "assets": assets, "issues": []}
    if schema == 4:
        result["selected_formats"] = formats or ["png", "webp"]
    return result


def synthetic_controls(cwd, reports, valid):
    # Synthetic contract controls exercise metadata ranges and exact path keys;
    # these are not claims that files of these sizes exist or were scanned.
    huge = [{"path": f"tile-{i}.png", "width": (1 << 31) - 1, "height": (1 << 31) - 1, "bytes": U64_MAX}
            for i in range(5)]
    old, new = reports / "wide-before.json", reports / "wide-after.json"
    write_report(old, report(assets=huge))
    write_report(new, report())
    result, _ = invoke(cwd, old, new)
    pixels = 5 * ((1 << 31) - 1) ** 2
    assert pixels > U64_MAX
    assert result["delta"] == {"asset_count": -5, "file_bytes": -5 * U64_MAX, "encoded_pixels": -pixels}
    assert invoke(cwd, new, old)[0]["delta"] == {"asset_count": 5, "file_bytes": 5 * U64_MAX, "encoded_pixels": pixels}
    # Schema-level metadata labels are not reinterpreted as filenames. A
    # same-path format field difference is a metadata change, not a rename.
    a = {"path": "opaque label", "format": "png", "width": 1, "height": 1, "bytes": 33}
    b = dict(a, format="jpeg", bytes=15)
    aliases = [{"path": path, "format": "png", "width": 1, "height": 1, "bytes": 33}
               for path in ("case/A.png", "case/a.png", "e\u0301.png")]
    after_alias = [aliases[0], aliases[1], dict(aliases[2], path="é.png")]
    write_report(old, report(4, [a, *aliases], ["png", "jpeg", "webp"]))
    write_report(new, report(4, [b, *after_alias], ["png", "jpeg", "webp"]))
    result, _ = invoke(cwd, old, new)
    assert result["unchanged_count"] == 2
    assert [row["path"] for row in result["added"]] == ["é.png"]
    assert [row["path"] for row in result["removed"]] == ["e\u0301.png"]
    assert result["metadata_changed"] == [{"path": "opaque label", "before": {k: v for k, v in a.items() if k != "path"},
                                           "after": {k: v for k, v in b.items() if k != "path"}}]
    asset = {"path": "sprite.png", "width": 1, "height": 1, "bytes": 33}
    v1 = report(assets=[asset])
    malformed = [[], {}, dict(v1, schema_version=True), dict(v1, schema_version=2), dict(v1, complete=1),
                 dict(v1, complete=False), dict(v1, entries_seen=-1), dict(v1, entries_seen=True),
                 dict(v1, entries_seen=20001), dict(v1, entries_seen=0), dict(v1, assets={}),
                 dict(v1, issues={}), dict(v1, extra=0), dict(v1, issues=[{"severity": "warning"}]),
                 dict(v1, issues=[{"severity": "note", "code": "X", "path": "", "message": "x"}]),
                 dict(v1, issues=[{"severity": "warning", "code": "", "path": "", "message": "x"}]),
                 dict(v1, issues=[{"severity": "warning", "code": "X", "path": 1, "message": "x"}]),
                 report(assets=[asset, copy.deepcopy(asset)]), report(assets=[dict(asset, format="png")])]
    for value in ("", "/absolute.png", "../parent.png", "a//b.png", "a/./b.png", "a\\b.png", "a\n.png", "a\u202e.png", "\ud800.png"):
        malformed.append(report(assets=[dict(asset, path=value)]))
    for key, value in [("width", 0), ("width", True), ("width", 1 << 31), ("height", 1.5),
                       ("bytes", 32), ("bytes", U64_MAX + 1), ("bytes", float("nan"))]:
        malformed.append(report(assets=[dict(asset, **{key: value})]))
    malformed.extend([
        report(3, [dict(asset, format="webp")]), report(3, [dict(asset, format="jpeg", width=65536)]),
        report(3, [dict(asset, format="jpeg", bytes=14)]), report(4, [dict(asset, format="jpeg")]),
        report(4, [dict(asset, format="webp", height=16385)]),
        report(4, [dict(asset, format="webp", bytes=(1 << 32) - 1)]),
        report(4, [dict(asset, format="webp", bytes=25)]),
        report(4, formats=["webp", "png"]), report(4, formats=["png", "png", "webp"]),
        dict(report(4), selected_formats=["png"]),
    ])
    invalid = reports / "invalid.json"
    caller_snapshot = snapshot(cwd)
    for value in malformed:
        write_report(invalid, value)
        invoke(cwd, invalid, valid, 2)
        invoke(cwd, valid, invalid, 2)
    for raw in (b'{"schema_version":1,"schema_version":1,"complete":true,"entries_seen":0,"assets":[],"issues":[]}',
                b'{"schema_version":1,"complete":true,"entries_seen":1,"assets":[{"path":"x.png","width":1,"width":2,"height":1,"bytes":33}],"issues":[]}',
                b'{} trailing', b'\xff', b''):
        invalid.write_bytes(raw)
        invoke(cwd, invalid, valid, 2)
    invoke(cwd, reports / "missing.json", valid, 2)
    # A deterministic OS output failure, when the platform exposes /dev/full.
    # Use the small valid comparison too, since buffered shutdown writes can
    # otherwise replace the intended exit status with Python's own error.
    output_failure = 0
    full = Path("/dev/full")
    if os.name != "nt" and full.is_char_device():
        with full.open("wb") as stream:
            proc = subprocess.run([sys.executable, str(COMPARATOR), str(valid), str(valid)],
                                  cwd=cwd, stdout=stream, stderr=subprocess.PIPE, check=False, timeout=30)
        assert proc.returncode == 2 and proc.stderr == b"Could not write inventory comparison\n", proc.stderr
        output_failure = 1
    assert snapshot(cwd) == caller_snapshot
    return 3, len(malformed) * 2 + 6, output_failure


def main():
    with tempfile.TemporaryDirectory(prefix="asset-inventory-compare-") as tmp:
        base = Path(tmp).resolve()
        cwd, reports, pairs, actual, invalid = actual_cases(base)
        synthetic, synthetic_invalid, output_failure = synthetic_controls(cwd, reports, pairs[0][0])
        print(f"PASS: {actual} comparisons of actual scope reports, {invalid} actual mismatch/incomplete refusals; "
              f"{synthetic} synthetic metadata controls, {synthetic_invalid} invalid input refusals, "
              f"{output_failure} OS output failure controls")


if __name__ == "__main__":
    main()
