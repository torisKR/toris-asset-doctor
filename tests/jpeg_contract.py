"""Actual release-binary checks for additive JPEG scope, using stdlib only.
Real JPEG fixtures are original synthetic encodings; deliberately truncated
and header-only fixtures exercise metadata/limit paths, not image decoding.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from json_contract import png

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "jpeg"


def frame(width, height, marker=0xc0):
    return b"\xff" + bytes([marker]) + struct.pack(">HBHHBBBB", 11, 8, height, width, 1, 1, 0x11, 0)


def capped_offset(extra):
    sof = frame(1, 1)
    room = 1024 * 1024 - 2 - len(sof)
    data = bytearray(b"\xff\xd8")
    while room:
        segment = min(room, 65537)
        assert segment >= 4
        data.extend(b"\xff\xe2" + struct.pack(">H", segment - 2) + bytes(segment - 4))
        room -= segment
    return bytes(data) + b"\xff" * extra + sof


def put(root, rel, payload):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def snapshot(root):
    rows = {}
    for p in root.rglob("*"):
        st = p.lstat()
        kind = "link" if p.is_symlink() else "file" if p.is_file() else "dir" if p.is_dir() else "other"
        value = os.readlink(p) if kind == "link" else hashlib.sha256(p.read_bytes()).hexdigest() if kind == "file" else None
        rows[p.relative_to(root).as_posix()] = (kind, value, st.st_mtime_ns, st.st_mode, st.st_size)
    return rows


def run(binary, cwd, args, code):
    result = subprocess.run([str(binary), *args], cwd=cwd, capture_output=True, timeout=30)
    assert result.returncode == code, (args, result.returncode, result.stdout, result.stderr)
    return result.stdout, result.stderr


def decode(raw, version):
    def strict_pairs(pairs):
        obj = {}
        for k, v in pairs:
            assert k not in obj, k
            obj[k] = v
        return obj

    def nonfinite(v):
        raise AssertionError(v)

    value = json.loads(raw.decode("utf-8", "strict"), object_pairs_hook=strict_pairs, parse_constant=nonfinite)
    keys = {"schema_version", "complete", "entries_seen", "assets", "issues"}
    assert set(value) == keys
    assert type(value["schema_version"]) is int and value["schema_version"] == version
    assert type(value["complete"]) is bool and type(value["entries_seen"]) is int
    assert 0 <= value["entries_seen"] <= 20000
    for asset in value["assets"]:
        assert set(asset) == {"path", "width", "height", "bytes"} | ({"format"} if version == 3 else set())
        assert type(asset["path"]) is str and asset["path"]
        fmt = asset.get("format", "png")
        assert fmt in ("png", "jpeg")
        dimension_max = 65535 if fmt == "jpeg" else 2147483647
        for side in ("width", "height"):
            assert type(asset[side]) is int and 1 <= asset[side] <= dimension_max
        assert type(asset["bytes"]) is int and asset["bytes"] >= (15 if fmt == "jpeg" else 33)
    for issue in value["issues"]:
        assert set(issue) == {"severity", "code", "path", "message"}
        assert issue["severity"] in ("error", "warning")
        assert all(type(issue[key]) is str for key in ("code", "path", "message"))
    assert [a["path"] for a in value["assets"]] == sorted(a["path"] for a in value["assets"])
    return value


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()

        def report(name, code, *options, version=3):
            folder = base / name
            before = snapshot(folder)
            flags = ["scan", name, *options, "--json"]
            if version == 3:
                flags.append("--jpeg")
            raw, err = run(binary, base, flags, code)
            assert not err
            assert (raw, err) == run(binary, base, flags, code)
            assert snapshot(folder) == before
            return decode(raw, version)

        # Actual baseline/progressive/grayscale/CMYK images, including raw
        # encoded geometry that differs from EXIF display orientation.
        mixed = base / "mixed"
        files = {}
        for path, fixture, dimensions in [
            ("art/한글.JpG", "baseline-exif.jpg", (17, 29)),
            ("art/progressive.JPEG", "progressive.jpg", (41, 13)),
            ("gray.jpeg", "gray.jpg", (8, 19)),
            ("cmyk.jpg", "cmyk.jpg", (25, 7)),
            ("orientation-1.jpg", "orientation-1.jpg", (1200, 800)),
            ("orientation-6.jpeg", "orientation-6.jpg", (1200, 800)),
        ]:
            data = (FIXTURES / fixture).read_bytes()
            put(mixed, path, data)
            files[path] = ("jpeg", *dimensions, len(data))
        image = png(2, 3)
        put(mixed, "z.png", image)
        files["z.png"] = ("png", 2, 3, len(image))
        # No sniffing other extensions or skipped build trees.
        put(mixed, "ignore.jpg.txt", b"bad")
        put(mixed, "ignore.webp", (FIXTURES / "gray.jpg").read_bytes())
        put(mixed, "target/skip.jpg", b"bad")
        plain = report("mixed", 0, version=1)
        assert [a["path"] for a in plain["assets"]] == ["z.png"]
        value = report("mixed", 0)
        assert value["complete"] and not value["issues"]
        assert value["entries_seen"] == plain["entries_seen"]
        assert {a["path"]: (a["format"], a["width"], a["height"], a["bytes"]) for a in value["assets"]} == files

        # Custom limits affect both formats without changing schema or metadata.
        review = report("mixed", 1, "--max-edge-pixels", "800", "--max-file-bytes", "100", "--max-image-pixels", "960000")
        assert review["complete"] and review["assets"] == value["assets"]
        expected = []
        for a in value["assets"]:
            label = a["format"].upper()
            if max(a["width"], a["height"]) > 800:
                expected.append((a["path"], f"{label}_DIMENSION_LARGE"))
            if a["bytes"] > 100:
                expected.append((a["path"], f"{label}_FILE_LARGE"))
            if a["width"] * a["height"] > 960000:
                expected.append((a["path"], f"{label}_PIXEL_COUNT_LARGE"))
        assert [(i["path"], i["code"]) for i in review["issues"]] == sorted(expected)
        assert all(i["severity"] == "warning" for i in review["issues"])

        # Existing default budgets are strictly greater for either format.
        # Header-only specimens deliberately need not decode as complete images.
        limits = base / "budgets"
        exact = b"\xff\xd8" + frame(3, 4)
        assert len(exact) == 15
        put(limits, "equal.jpeg", b"\xff\xd8" + frame(4096, 4096))
        put(limits, "edge.jpg", b"\xff\xd8" + frame(4097, 2))
        put(limits, "height.jpg", b"\xff\xd8" + frame(2, 4097))
        put(limits, "big.jpg", b"\xff\xd8" + frame(65535, 65535))
        put(limits, "large.png", png(1, 4097))
        real = (FIXTURES / "gray.jpg").read_bytes()
        put(limits, "exact-bytes.jpg", real + bytes(8 * 1024 * 1024 - len(real)))
        put(limits, "large-bytes.jpeg", real + bytes(8 * 1024 * 1024 - len(real) + 1))
        value = report("budgets", 1)
        assert value["complete"]
        findings = {(x["path"], x["code"]) for x in value["issues"]}
        assert findings == {
            ("edge.jpg", "JPEG_DIMENSION_LARGE"),
            ("height.jpg", "JPEG_DIMENSION_LARGE"),
            ("big.jpg", "JPEG_DIMENSION_LARGE"),
            ("large.png", "PNG_DIMENSION_LARGE"),
            ("large-bytes.jpeg", "JPEG_FILE_LARGE"),
        }, findings

        invalid = base / "invalid"
        for name, payload in [
            ("wrong.jpg", png(2, 3)),
            ("wrong.png", exact),
            ("truncated.jpg", exact[:-1]),
            ("length.jpg", b"\xff\xd8\xff\xe1\0\x01"),
            ("unsupported.jpg", b"\xff\xd8\xff\xf7"),
            ("deferred.jpg", b"\xff\xd8" + frame(2, 0)),
            ("empty.jpg", b""),
        ]:
            put(invalid, name, payload)
        value = report("invalid", 1)
        assert value["complete"] and not value["assets"]
        findings = {x["path"]: x["code"] for x in value["issues"]}
        assert findings == {
            "wrong.jpg": "JPEG_HEADER_INVALID", "wrong.png": "PNG_HEADER_INVALID", "truncated.jpg": "JPEG_HEADER_INVALID",
            "length.jpg": "JPEG_HEADER_INVALID", "unsupported.jpg": "JPEG_HEADER_UNSUPPORTED",
            "deferred.jpg": "JPEG_HEADER_UNSUPPORTED", "empty.jpg": "JPEG_HEADER_INVALID",
        }

        caps = base / "caps"
        for name, payload in [
            ("offset-pass.jpg", capped_offset(0)),
            ("offset-fail.jpg", capped_offset(1)),
            ("markers-pass.jpeg", b"\xff\xd8" + b"\xff\xfe\0\x02" * 1023 + frame(1, 1)),
            ("markers-fail.jpeg", b"\xff\xd8" + b"\xff\xfe\0\x02" * 1024 + frame(1, 1)),
            ("fill-pass.jpg", b"\xff\xd8" + b"\xff" * 4096 + frame(1, 1)),
            ("fill-fail.jpg", b"\xff\xd8" + b"\xff" * 4097 + frame(1, 1)),
        ]:
            put(caps, name, payload)
        value = report("caps", 2)
        assert not value["complete"]
        assert [x["path"] for x in value["assets"]] == ["fill-pass.jpg", "markers-pass.jpeg", "offset-pass.jpg"]
        assert {(i["path"], i["code"], i["severity"]) for i in value["issues"]} == {
            (name, "JPEG_HEADER_LIMIT", "error") for name in ("fill-fail.jpg", "markers-fail.jpeg", "offset-fail.jpg")}
        # The directory/depth caps still constrain the mixed scan.
        value = report("mixed", 2, "--max-entries", "1")
        assert not value["complete"] and any(i["code"] == "SCAN_ENTRY_LIMIT" for i in value["issues"])
        value = report("mixed", 2, "--max-depth", "1", "--max-entries", "2")
        assert not value["complete"]
        (base / "empty").mkdir()
        assert report("empty", 0)["complete"]
        missing = report("missing", 2)
        assert not missing["complete"] and missing["entries_seen"] == 0
        assert not missing["assets"] and missing["issues"][0]["code"] == "SCAN_FAILED"
        incomplete = base / "partial"
        put(incomplete, "a.jpeg", exact)
        put(incomplete, "z-subfolder/b.jpg", exact)
        value = report("partial", 2, "--max-entries", "2")
        assert not value["complete"] and [a["path"] for a in value["assets"]] == ["a.jpeg"]

        # Invalid combinations reject before a missing-root JSON report. Literal
        # terminator still selects a folder called --jpeg instead of an option.
        for flags in [
            ["--jpeg", "--duplicates"], ["--duplicates", "--jpeg"],
            ["--jpeg", "--jpeg"], ["--jpeg", "--html", "--json"],
        ]:
            stdout, stderr = run(binary, base, ["scan", "missing", *flags, "--json"], 2)
            assert not stdout and stderr and b"requested project" not in stderr
        literal = base / "--jpeg"
        put(literal, "a.jpg", exact)
        raw, err = run(binary, base, ["scan", "--json", "--", "--jpeg"], 0)
        assert not err and not decode(raw, 1)["assets"]

        # Case collisions only if the actual filesystem can hold both names.
        case = base / "case"
        put(case, "UI/Portrait.jpg", exact)
        put(case, "ui/portrait.JPG", exact)
        colliding = len(list(case.rglob("*.*"))) == 2
        value = report("case", 1 if colliding else 0)
        assert len(value["assets"]) == (2 if colliding else 1)
        if colliding:
            assert all(i["code"] == "JPEG_PATH_CASE_COLLISION" for i in value["issues"])
            assert len(value["issues"]) == 2

        if os.name != "nt":
            paths = base / "paths"
            put(paths, "CON.jpg", exact)
            put(paths, "name.jpeg ", b"invalid but not a literal extension")
            put(paths, "name.jpg.", b"invalid but not a literal extension")
            put(paths, "other.txt ", b"ignored")
            put(paths, "bad:/ok.jpg", exact)
            value = report("paths", 0, version=1)
            assert value["assets"] == [] and value["issues"] == []
            value = report("paths", 1)
            assert [a["path"] for a in value["assets"]] == ["CON.jpg", "bad:/ok.jpg"]
            assert {i["path"] for i in value["issues"]} == {"CON.jpg", "bad:/ok.jpg", "name.jpeg ", "name.jpg."}
            assert all(i["code"] == "JPEG_PATH_WINDOWS_INCOMPATIBLE" for i in value["issues"])

            special = base / "special"
            special.mkdir()
            os.mkfifo(special / "stream.jpg")
            (special / "link.jpeg").symlink_to(mixed / "gray.jpeg")
            value = report("special", 1)
            assert value["assets"] == []
            assert {(i["path"], i["code"]) for i in value["issues"]} == {
                ("link.jpeg", "SYMLINK_SKIPPED"), ("stream.jpg", "NON_REGULAR_SKIPPED")}

    print("PASS: JPEG schema3, six real fixtures, default budgets, invalid/unsupported, exact limits, incompatible flags, literal paths, no writes")


if __name__ == "__main__":
    main()
