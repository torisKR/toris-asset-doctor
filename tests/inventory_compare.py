"""Exercise the read-only inventory comparison example against actual release reports."""
import argparse
import copy
from html.parser import HTMLParser
import hashlib
import json
import os
import shutil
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
BASELINE = None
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


def file_state(path):
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_mode, stat.st_size, hashlib.sha256(path.read_bytes()).hexdigest()


def invoke(cwd, before, after, expected=0, options=()):
    inputs = [file_state(p) for p in (before, after)]
    caller = snapshot(cwd)
    proc = subprocess.run([sys.executable, str(COMPARATOR), str(before), str(after), *options],
                          cwd=cwd, capture_output=True, check=False, timeout=30)
    assert proc.returncode == expected, (proc.returncode, proc.stdout, proc.stderr)
    if BASELINE and not options:
        prior = subprocess.run([sys.executable, str(BASELINE), str(before), str(after)],
                               cwd=cwd, capture_output=True, check=False, timeout=30)
        assert (proc.returncode, proc.stdout, proc.stderr) == (prior.returncode, prior.stdout, prior.stderr)
    if expected == 2:
        assert not proc.stdout and proc.stderr.startswith(b"Cannot compare inventories:"), proc
        html = subprocess.run([sys.executable, str(COMPARATOR), "--html", str(before), str(after), *options],
                              cwd=cwd, capture_output=True, check=False, timeout=30)
        assert (html.returncode, html.stdout, html.stderr) == (proc.returncode, proc.stdout, proc.stderr)
    assert inputs == [file_state(p) for p in (before, after)] and snapshot(cwd) == caller
    if expected == 2:
        return None, b""
    assert not proc.stderr, proc.stderr
    return json.loads(proc.stdout), proc.stdout


class HTMLAudit(HTMLParser):
    """Independent stdlib check of text cells, static links and generated IDs."""
    fields = {"path", "path-note", "metric-before", "metric-after", "metric-delta",
              "record-format", "record-dimensions", "record-bytes", "change-fields"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = {}
        self.links = []
        self.ids = []
        self.capture = None

    def handle_starttag(self, tag, attrs):
        assert tag not in ("script", "img", "svg", "iframe", "object", "embed", "link", "form"), tag
        attrs = dict(attrs)
        assert not any(k.startswith("on") for k in attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if "href" in attrs:
            assert tag == "a"
            self.links.append(attrs["href"])
        classes = attrs.get("class", "").split()
        key = next((k for k in classes if k in self.fields), None)
        if tag == "dd" and classes == ["number"]:
            key = "count"
        if attrs.get("id") in ("selected-formats", "source-schema", "added-title", "removed-title", "metadata-changed-title",
                               "byte-growth-title", "byte-growth-verdict", "byte-growth-limit", "byte-growth-delta"):
            key = attrs["id"]
        if key is not None:
            assert self.capture is None
            self.capture = (tag, key, [])

    def handle_data(self, text):
        if self.capture:
            self.capture[2].append(text)

    def handle_endtag(self, tag):
        if self.capture and tag == self.capture[0]:
            _, key, chunks = self.capture
            self.values.setdefault(key, []).append("".join(chunks))
            self.capture = None


def assert_html_model(wire, comparison):
    assert wire.startswith(b"<!doctype html>\n") and wire.endswith(b"</html>\n")
    assert b"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'" in wire
    audit = HTMLAudit()
    audit.feed(wire.decode("utf-8"))
    audit.close()
    assert audit.capture is None and len(audit.ids) == len(set(audit.ids))
    def value(key):
        return audit.values.get(key, [])
    keys = ("asset_count", "file_bytes", "encoded_pixels")
    assert value("metric-before") == [str(comparison["before"][k]) for k in keys]
    assert value("metric-after") == [str(comparison["after"][k]) for k in keys]
    assert value("metric-delta") == [f"+{comparison['delta'][k]}" if comparison["delta"][k] > 0
                                     else str(comparison["delta"][k]) for k in keys]
    groups = ("added", "removed", "metadata_changed")
    counts = [len(comparison[g]) for g in groups]
    assert value("count") == list(map(str, counts + [comparison["unchanged_count"]]))
    labels = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
    assert value("selected-formats") == [", ".join(labels[f] for f in comparison["selected_formats"])]
    assert value("source-schema") == [str(comparison["source_schema_version"])]
    assert value("added-title") == [f"Added inventory records ({counts[0]})"]
    assert value("removed-title") == [f"Removed inventory records ({counts[1]})"]
    assert value("metadata-changed-title") == [f"Metadata changed ({counts[2]})"]
    paths = [row["path"].replace("\ufeff", r"\u{feff}") for group in groups for row in comparison[group]]
    assert value("path") == paths
    records = comparison["added"] + comparison["removed"] + [entry for row in comparison["metadata_changed"] for entry in (row["before"], row["after"])]
    assert value("record-format") == [labels[r["format"]] for r in records]
    assert value("record-dimensions") == [f"{r['width']} × {r['height']} px" for r in records]
    assert value("record-bytes") == [str(r["bytes"]) for r in records]
    expected_fields = []
    for row in comparison["metadata_changed"]:
        old, new = row["before"], row["after"]
        fields = [label for label, keys in (("format", ("format",)), ("encoded dimensions", ("width", "height")), ("file bytes", ("bytes",)))
                  if any(old[k] != new[k] for k in keys)]
        expected_fields.append("Changed: " + ", ".join(fields))
    assert value("change-fields") == expected_fields
    assert audit.links == ["#added-title", "#removed-title", "#metadata-changed-title"] + ["#comparison-title"] * sum(n >= 20 for n in counts)
    expected_ids = {"comparison-title", "selected-formats", "source-schema", "changes-title", "totals-title", "added-title", "added-hint", "removed-title", "removed-hint", "metadata-changed-title", "metadata-changed-hint"}
    gate = comparison.get("byte_growth_gate")
    if gate is not None:
        delta = comparison["delta"]["file_bytes"]
        assert value("byte-growth-title") == ["Net file-byte growth gate"]
        assert value("byte-growth-verdict") == ["Passed" if gate["passed"] else "Exceeded"]
        assert value("byte-growth-limit") == [str(gate["limit_bytes"])]
        assert value("byte-growth-delta") == [f"+{delta}" if delta > 0 else str(delta)]
        assert (delta <= gate["limit_bytes"]) == gate["passed"]
        expected_ids |= {"byte-growth-title", "byte-growth-verdict", "byte-growth-limit", "byte-growth-delta"}
        assert b"the optional byte-growth verdict is not a general policy" in wire
    else:
        assert b"Net file-byte growth gate" not in wire
        assert b"this is not a policy verdict or a file-content check" in wire
    assert set(audit.ids) == expected_ids
    return audit


def invoke_html(cwd, before, after, comparison, form="after", options=None):
    inputs = [file_state(p) for p in (before, after)]
    caller = snapshot(cwd)
    gate = comparison.get("byte_growth_gate")
    if options is None:
        options = ("--max-byte-growth", str(gate["limit_bytes"])) if gate is not None else ()
    args = (["--html", *options, "--", str(before), str(after)] if form == "before" else
            [str(before), str(after), "--html", *options])
    proc = subprocess.run([sys.executable, str(COMPARATOR), *args], cwd=cwd,
                          capture_output=True, check=False, timeout=30)
    expected = 1 if gate is not None and not gate["passed"] else 0
    assert proc.returncode == expected and not proc.stderr, (proc.returncode, proc.stderr)
    assert_html_model(proc.stdout, comparison)
    assert inputs == [file_state(p) for p in (before, after)] and snapshot(cwd) == caller
    return proc.stdout


def assert_growth(cwd, before, after, limit, comparison, passed, options=None):
    if options is None:
        options = ("--max-byte-growth", str(limit))
    result, wire = invoke(cwd, before, after, 0 if passed else 1, options)
    expected = dict(comparison, byte_growth_gate={"limit_bytes": limit, "passed": passed})
    assert result == expected
    assert wire == (json.dumps(expected, indent=2, ensure_ascii=True) + "\n").encode("ascii")
    html = invoke_html(cwd, before, after, expected, options=options)
    assert invoke_html(cwd, before, after, expected, form="before") == html
    return wire, html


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
    growth_checks = 0
    archived = []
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
        html = invoke_html(empty, before, after, comp)
        assert invoke_html(empty, before, after, comp, form="before") == html
        reverse, _ = invoke(empty, after, before)
        assert reverse["delta"] == {key: -value for key, value in comp["delta"].items()}
        assert reverse["added"] == comp["removed"] and reverse["removed"] == comp["added"]
        assert reverse["metadata_changed"] == [dict(row, before=row["after"], after=row["before"])
                                               for row in comp["metadata_changed"]]
        invoke_html(empty, after, before, reverse)
        same, _ = invoke(empty, before, before)
        invoke_html(empty, before, before, same)
        assert not (same["added"] or same["removed"] or same["metadata_changed"])
        assert same["unchanged_count"] == len(old["assets"]) and all(v == 0 for v in same["delta"].values())
        # Both directions use genuine selected-scope reports; additions and
        # removals cancel by net bytes, not by the size of new paths alone.
        delta = comp["delta"]["file_bytes"]
        assert delta != 0
        first, second, growing, shrinking = (before, after, comp, reverse) if delta > 0 else (after, before, reverse, comp)
        growth = abs(delta)
        assert growing["added"] and growing["removed"]
        assert sum(a["bytes"] for a in growing["added"]) != growth
        gate_wire, gate_html = assert_growth(empty, first, second, growth, growing, True)
        fail_wire, fail_html = assert_growth(empty, first, second, growth - 1, growing, False)
        assert_growth(empty, first, second, 0, growing, False)
        assert_growth(empty, first, second, growth + 1, growing, True)
        assert_growth(empty, first, second, growth, growing, True, ("--max-byte-growth", str(growth).zfill(24)))
        assert_growth(empty, second, first, 0, shrinking, True)
        assert_growth(empty, before, before, 0, same, True, ("--max-byte-growth=0",))
        archived.append((first, second, growth, growing, gate_wire, fail_wire, gate_html, fail_html))
        growth_checks += 7
        assert snapshot(base) == before_snapshot
        shuffled = reports / f"{i}-reordered.json"
        old["assets"].reverse()
        old["issues"].reverse()
        write_report(shuffled, old)
        before_snapshot = snapshot(base)
        assert invoke(empty, shuffled, after)[1] == wire
        assert invoke_html(empty, shuffled, after, comp) == html
        assert snapshot(base) == before_snapshot
        zero = reports / f"{i}-empty.json"
        scan(empty, flags, zero, 0)
        comp_zero, _ = invoke(empty, zero, zero)
        invoke_html(empty, zero, zero, comp_zero)
        assert comp_zero["selected_formats"] == formats and all(v == 0 for v in comp_zero["delta"].values())
        assert comp_zero["before"] == {"asset_count": 0, "file_bytes": 0, "encoded_pixels": 0}
        before_snapshot = snapshot(base)
        assert_growth(empty, zero, zero, 0, comp_zero, True)
        growth_checks += 1
        assert snapshot(base) == before_snapshot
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
    for wrong_before, wrong_after in ((incomplete, pairs[0][0]), (pairs[0][0], incomplete),
                                      (paths_empty[0], paths_empty[1]), (paths_empty[2], paths_empty[3])):
        invoke(empty, wrong_before, wrong_after, 2, ("--max-byte-growth", "0"))
    assert snapshot(base) == before_snapshot

    # Replay real report pairs after deleting the source trees. The CLI must
    # use only the supplied report files, not attempt to inspect asset labels.
    for root in roots:
        shutil.rmtree(root)
    before_snapshot = snapshot(base)
    for first, second, growth, growing, gate_wire, fail_wire, gate_html, fail_html in archived:
        assert assert_growth(empty, first, second, growth, growing, True) == (gate_wire, gate_html)
        assert assert_growth(empty, first, second, growth - 1, growing, False) == (fail_wire, fail_html)
        growth_checks += 2
    assert snapshot(base) == before_snapshot
    return empty, reports, pairs, runs, invalid + 2, growth_checks, 8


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
    invoke_html(cwd, old, new, result)
    growth = 5 * U64_MAX
    reverse = invoke(cwd, new, old)[0]
    assert reverse["delta"] == {"asset_count": 5, "file_bytes": growth, "encoded_pixels": pixels}
    assert growth > U64_MAX
    invoke_html(cwd, new, old, reverse)
    before_snapshot = snapshot(reports.parent)
    assert_growth(cwd, new, old, growth, reverse, True)
    assert_growth(cwd, new, old, growth - 1, reverse, False)
    assert_growth(cwd, new, old, U64_MAX, reverse, False)
    assert_growth(cwd, new, old, 20000 * U64_MAX, reverse, True)
    assert_growth(cwd, old, new, 0, result, True)
    assert snapshot(reports.parent) == before_snapshot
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
    invoke_html(cwd, old, new, result)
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
    before_snapshot = snapshot(reports.parent)
    invoke(cwd, invalid, valid, 2, ("--max-byte-growth", "0"))
    invoke(cwd, valid, reports / "missing.json", 2, ("--max-byte-growth", "0"))
    malformed_options = [("--max-byte-growth", value) for value in
                         ("", "-1", "+1", " 1", "1 ", "1.0", "1e2", "1_000", "1,000", "１２", "١",
                          "0" * 25, "9" * 100, str(20000 * U64_MAX + 1))]
    malformed_options += [("--max-byte-growth",), ("--max-byte-growth=",),
                          ("--max-byte-growth", "0", "--max-byte-growth", "1"),
                          ("--max-byte-growth=0", "--max-byte-growth=0"),
                          ("--max-byte-grow", "0"), ("--m=0",),
                          ("--max-byte-growth=0", "--max-byte-g=1")]
    for options in malformed_options:
        for flags in ((), ("--html",)):
            proc = subprocess.run([sys.executable, str(COMPARATOR), str(valid), str(valid), *flags, *options],
                                  cwd=cwd, capture_output=True, check=False, timeout=30)
            assert proc.returncode == 2 and not proc.stdout and b"error:" in proc.stderr, proc
    assert snapshot(reports.parent) == before_snapshot

    # Preserve old argument dialect and literal option-looking paths.
    zero, wire = invoke(cwd, valid, valid)
    normal_html = invoke_html(cwd, valid, valid, zero)
    gated_html = invoke_html(cwd, valid, valid, dict(zero, byte_growth_gate={"limit_bytes": 0, "passed": True}))
    for option in ("--ht", "--htm", "--html"):
        for flags, expected_html in (((), normal_html), (("--max-byte-growth=0",), gated_html)):
            proc = subprocess.run([sys.executable, str(COMPARATOR), option, *flags, str(valid), str(valid)],
                                  cwd=cwd, capture_output=True, check=False, timeout=30)
            assert (proc.returncode, proc.stdout, proc.stderr) == (0, expected_html, b"")
    literal = reports / "--max-byte-growth"
    literal.write_bytes(valid.read_bytes())
    literal_eq = reports / "--max-byte-growth=0"
    literal_eq.write_bytes(valid.read_bytes())
    literal_snapshot = snapshot(reports.parent)
    for name in (literal.name, literal_eq.name):
        proc = subprocess.run([sys.executable, str(COMPARATOR), "--", name, name],
                              cwd=reports, capture_output=True, check=False, timeout=30)
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, wire, b"")
        proc = subprocess.run([sys.executable, str(COMPARATOR), "--max-byte-growth=0", "--html", "--", name, name],
                              cwd=reports, capture_output=True, check=False, timeout=30)
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, gated_html, b"")
    assert snapshot(reports.parent) == literal_snapshot
    for options in (("-h",), ("--help",), ("--he",), ("--hel",)):
        p = subprocess.run([sys.executable, str(COMPARATOR), *options], cwd=cwd,
                           capture_output=True, check=False, timeout=30)
        assert p.returncode == 0 and b"--max-byte-growth" in p.stdout and not p.stderr
    # A deterministic OS output failure, when the platform exposes /dev/full.
    # Use the small valid comparison too, since buffered shutdown writes can
    # otherwise replace the intended exit status with Python's own error.
    output_failure = 0
    full = Path("/dev/full")
    if os.name != "nt" and full.is_char_device():
        for flags in ([], ["--html"], ["--max-byte-growth=0"], ["--html", "--max-byte-growth=0"]):
            with full.open("wb") as stream:
                proc = subprocess.run([sys.executable, str(COMPARATOR), *flags, str(valid), str(valid)],
                                      cwd=cwd, stdout=stream, stderr=subprocess.PIPE, check=False, timeout=30)
            assert proc.returncode == 2 and proc.stderr == b"Could not write inventory comparison\n", proc.stderr
            output_failure += 1
    assert snapshot(cwd) == caller_snapshot
    return 3, len(malformed) * 2 + 6, output_failure, 5, len(malformed_options) * 2 + 4


def max_png_header():
    edge = (1 << 31) - 1
    data = struct.pack(">IIBBBBB", edge, edge, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(data)) + b"IHDR" + data
            + struct.pack(">I", zlib.crc32(b"IHDR" + data) & 0xffffffff))


def html_controls(base, cwd, reports):
    # Actual maximum encoded PNG dimensions from tiny, header-only files.
    # This is metadata validation, not pixel decoding or an allocation.
    big = base / "huge-header-only"
    big.mkdir()
    edge = (1 << 31) - 1
    for index in range(5):
        (big / f"tile-{index}.png").write_bytes(max_png_header())
    wide = reports / "actual-wide.json"
    scan_report = scan(big, [], wide, 1)
    assert scan_report["complete"] and len(scan_report["assets"]) == 5
    empty = reports / "0-empty.json"
    before = snapshot(base)
    pixels = 5 * edge ** 2
    assert pixels > U64_MAX
    for first, second, expected_sign in ((empty, wide, 1), (wide, empty, -1)):
        comparison, _ = invoke(cwd, first, second)
        assert comparison["delta"]["encoded_pixels"] == expected_sign * pixels
        invoke_html(cwd, first, second, comparison)
    assert snapshot(base) == before

    # Valid synthetic literal labels, not files or real content claims.
    before_path, after_path = reports / "private before $.json", reports / "private after $.json"
    old_paths = ["hero.png", " folder /tail.png", "b\ufeffom.png", "e\u0301.png", "meta <svg onload=\"x\"> & '.png"]
    new_paths = ["he\u200bro.png", "hero\u200b.png", "é.png", "👩\u200d💻.png"]
    def row(path):
        return {"path": path, "format": "png", "width": 1, "height": 1, "bytes": 33}
    write_report(before_path, report(4, list(map(row, old_paths)), ["png", "jpeg", "webp"]))
    write_report(after_path, report(4, list(map(row, new_paths)), ["png", "jpeg", "webp"]))
    before = snapshot(base)
    comparison, _ = invoke(cwd, before_path, after_path)
    assert [x["path"] for x in comparison["removed"]] == sorted(old_paths)
    assert [x["path"] for x in comparison["added"]] == sorted(new_paths)
    html = invoke_html(cwd, before_path, after_path, comparison)
    audit = assert_html_model(html, comparison)
    assert len(audit.values["path-note"]) == 3
    assert b"1-based scalar position 3" in html and b"1-based scalar position 5" in html
    assert b"1 leading ASCII space (U+0020), 1 trailing ASCII space (U+0020)" in html
    assert b"private before $.json" not in html and b"private after $.json" not in html
    assert b"&lt;svg onload=&quot;x&quot;&gt; &amp; &#x27;.png" in html
    assert snapshot(base) == before


def main():
    global BASELINE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="pre-HTML comparator for exact default JSON/status/stderr parity")
    args = parser.parse_args()
    BASELINE = args.baseline.resolve() if args.baseline else None
    with tempfile.TemporaryDirectory(prefix="asset-inventory-compare-") as tmp:
        base = Path(tmp).resolve()
        cwd, reports, pairs, actual, invalid, growth, growth_invalid = actual_cases(base)
        synthetic, synthetic_invalid, output_failure, wide_growth, wide_invalid = synthetic_controls(cwd, reports, pairs[0][0])
        html_controls(base, cwd, reports)
        print(f"PASS: {actual} comparisons of actual scope reports, {invalid} actual mismatch/incomplete refusals; "
              f"{synthetic} synthetic metadata controls, {synthetic_invalid} invalid input refusals, "
              f"{output_failure} OS output failure controls; {growth} actual and {wide_growth} widened growth gates, "
              f"{growth_invalid + wide_invalid} invalid gated input/option refusals; HTML parity, all scopes, exact large values, literal labels and no writes")


if __name__ == "__main__":
    main()
