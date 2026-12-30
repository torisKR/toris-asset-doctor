#!/usr/bin/env python3
"""Actual CLI coverage for explicit atlas pairs; all input artwork is synthetic."""

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples/ci/verify_atlas_pair.py"
FIXTURE = ROOT / "examples/atlas-pair"
DOCTOR = ROOT / "target/release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_FRAME_COUNT = 10000
MAX_EDGE = 2147483647
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
calls = 0


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def png(width, height):
    # Original two-color-stripe artwork; no external asset.
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            if x < width // 2:
                color = (21, 72, 84, 255) if (x + y) % 8 < 4 else (57, 153, 127, 255)
            else:
                color = (235, 179, 86, 255) if x % 8 < 4 else (34, 55, 74, 255)
            row.extend(color)
        rows.append(bytes(row))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def frame(x, y=0, w=32, h=32):
    return {"frame": {"x": x, "y": y, "w": w, "h": h}, "rotated": False, "trimmed": False,
            "spriteSourceSize": {"x": 0, "y": 0, "w": w, "h": h}, "sourceSize": {"w": w, "h": h}}


def descriptor(w=64, h=32, image="atlas.png"):
    return {"frames": {"left-cell.png": frame(0), "right-cell.png": frame(32)},
            "meta": {"app": "synthetic atlas QA", "version": "1.0", "image": image,
                     "format": "RGBA8888", "size": {"w": w, "h": h}, "scale": "1"}}


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args, cwd):
    global calls
    calls += 1
    return subprocess.run(args, cwd=cwd, capture_output=True, timeout=30)


class AtlasPair(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="atlas pair 한글 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.image = self.root / "atlas.png"
        self.config = self.root / "atlas.json"
        self.image.write_bytes(png(64, 32))
        self.config.write_bytes(encode(descriptor()))

    def invoke(self, image=None, config=None, *extra):
        return run([sys.executable, "-B", str(SCRIPT),
                    str(image or self.image), str(config or self.config), *extra], self.root)

    def check(self, expected, image=None, config=None):
        p = self.invoke(image, config)
        self.assertEqual(p.returncode, expected, (p.returncode, p.stdout, p.stderr))
        self.assertEqual(p.stderr, b"")
        result = json.loads(p.stdout)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["finding_count"], len(result["findings"]))
        self.assertEqual(result["status"], "findings" if expected else "clean")
        return result, p.stdout

    def failure(self, image=None, config=None, secret=None):
        p = self.invoke(image, config)
        self.assertEqual(p.returncode, 2, (p.returncode, p.stdout, p.stderr))
        self.assertEqual(p.stdout, b"")
        self.assertTrue(p.stderr)
        if secret:
            self.assertNotIn(secret.encode("utf-8"), p.stderr + p.stdout)
        return p.stderr

    def case(self, data, expected):
        self.config.write_bytes(encode(data))
        return self.check(expected)[0] if expected != 2 else self.failure()

    def test_original_fixtures_and_gap(self):
        # Verify the committed PNG is the original deterministic synthetic
        # image and only one byte in the JSON descriptor changes.
        fixed = FIXTURE / "atlas.png"
        self.assertEqual(digest(fixed),
                         "72a027fceada0bf41b7ef1f8631a0f08a5a09a620f8709bb3a6c44d6cf2ec0c3")
        good = FIXTURE / "valid.json"
        bad = FIXTURE / "out-of-bounds.json"
        a, b = good.read_bytes(), bad.read_bytes()
        self.assertEqual(len(a), len(b))
        self.assertEqual(sum(x != y for x, y in zip(a, b)), 1)
        source = {p: digest(p) for p in (fixed, good, bad)}
        clean, _ = self.check(0, fixed, good)
        self.assertEqual(clean["png"], {"width": 64, "height": 32})
        self.assertEqual(clean["frame_count"], 2)
        fail, _ = self.check(1, fixed, bad)
        self.assertEqual(fail["findings"], [
            {"code": "ATLAS_FRAME_OUT_OF_BOUNDS", "frame_ordinal": 2, "right": 65, "bottom": 32}])
        # Actual existing Rust metadata scan + reviewed named verifier
        # intentionally cannot see the descriptor-only one-byte change.
        inventories = []
        for name, descriptor_path in (("good", good), ("bad", bad)):
            d = self.root / name
            d.mkdir()
            shutil.copyfile(fixed, d / "atlas.png")
            shutil.copyfile(descriptor_path, d / "atlas.json")
            args = [str(DOCTOR), "scan", str(d), "--require-assets", "--max-assets", "1",
                    "--power-of-two", "--dimension-multiple", "32x32", "--max-grid-cells", "2",
                    "--lowercase-paths", "--require-unique-filenames", "--json"]
            p = run(args, self.root)
            self.assertEqual((p.returncode, p.stderr), (0, b""))
            report = json.loads(p.stdout)
            self.assertTrue(report["complete"])
            self.assertEqual(report["issues"], [])
            self.assertEqual(len(report["assets"]), 1)
            report_path = self.root / (name + ".json")
            report_path.write_bytes(p.stdout)
            inventories.append(report_path)
        self.assertEqual(inventories[0].read_bytes(), inventories[1].read_bytes())
        freeze = run([sys.executable, "-B", str(ROOT / "examples/ci/freeze_requirements.py"),
                      "inventory", str(inventories[0])], self.root)
        self.assertEqual(freeze.returncode, 0, freeze.stderr)
        required = self.root / "required.json"
        required.write_bytes(freeze.stdout)
        verify = run([sys.executable, "-B", str(ROOT / "examples/ci/verify_inventory.py"),
                      str(inventories[1]), str(required)], self.root)
        self.assertEqual(verify.returncode, 0, verify.stderr)
        self.assertEqual(json.loads(verify.stdout)["matched_count"], 1)
        self.assertEqual({p: digest(p) for p in source}, source)

    def test_meta_size_name_and_physical_bounds(self):
        self.image.write_bytes(png(32, 32))
        stale, _ = self.check(1)
        self.assertEqual(stale["findings"], [
            {"code": "ATLAS_SIZE_MISMATCH"},
            {"code": "ATLAS_FRAME_OUT_OF_BOUNDS", "frame_ordinal": 2, "right": 64, "bottom": 32}])
        self.image.write_bytes(png(64, 32))
        bad = descriptor(image="Private-Name.PNG")
        bad["meta"]["size"] = {"w": 32, "h": 64}
        bad["frames"]["left-cell.png"]["frame"]["y"] = 1
        findings = self.case(bad, 1)["findings"]
        self.assertEqual(findings, [
            {"code": "ATLAS_IMAGE_NAME_MISMATCH"}, {"code": "ATLAS_SIZE_MISMATCH"},
            {"code": "ATLAS_FRAME_OUT_OF_BOUNDS", "frame_ordinal": 1, "right": 32, "bottom": 33}])
        self.assertNotIn(b"Private-Name", self.invoke().stdout)

    def test_edge_alias_trim_shape_and_unit_integer(self):
        obj = descriptor()
        obj["meta"]["scale"] = 1
        # Same physical rectangle is legitimate for TexturePacker aliases.
        obj["frames"]["alias"] = copy.deepcopy(obj["frames"]["right-cell.png"])
        # Validate trim field types and rectangles only, not trim semantics.
        obj["frames"]["alias"]["trimmed"] = True
        obj["frames"]["alias"]["spriteSourceSize"] = {"x": 2, "y": 3, "w": 32, "h": 32}
        obj["frames"]["alias"]["sourceSize"] = {"w": 48, "h": 48}
        self.assertEqual(self.case(obj, 0)["frame_count"], 3)
        # Widening by one or moving down a pixel is an explicit physical finding.
        obj["frames"]["alias"]["frame"]["w"] = 33
        self.assertEqual(self.case(obj, 1)["findings"][0]["right"], 65)
        obj["frames"]["alias"]["frame"]["w"] = 32
        obj["frames"]["alias"]["frame"]["y"] = 1
        self.assertEqual(self.case(obj, 1)["findings"][0]["bottom"], 33)

    def test_atomic_unsupported_or_malformed_shapes(self):
        changes = [
            lambda d: d.update({"textures": []}),
            lambda d: d.update({"animations": {"x": ["left-cell.png"]}}),
            lambda d: d.update({"frames": [frame(0)]}),
            lambda d: d.update({"frames": {}}),
            lambda d: d.pop("meta"),
            lambda d: d["meta"].update({"related_multi_packs": []}),
            lambda d: d["meta"].pop("size"),
            lambda d: d["meta"].update({"scale": "0.5"}),
            lambda d: d["meta"].update({"scale": 0.5}),
            lambda d: d["meta"].update({"scale": 1.0}),
            lambda d: d["meta"].update({"scale": True}),
            lambda d: d["meta"].update({"image": "assets/atlas.png"}),
            lambda d: d["meta"].update({"image": "../atlas.png"}),
            lambda d: d["meta"].update({"image": "https://private.example/atlas.png"}),
            lambda d: d["meta"].update({"image": "atlas.png?secret=yes"}),
            lambda d: d["meta"].update({"image": "CON.png"}),
            lambda d: d["meta"].update({"image": "COM¹.png"}),
            lambda d: d["meta"].update({"image": "atlas.png "}),
            lambda d: d["meta"].update({"app": ["not-text"]}),
            lambda d: d["meta"].update({"smartupdate": "X" * 1025}),
            lambda d: d["meta"]["size"].update({"w": True}),
            lambda d: d["meta"]["size"].update({"h": 0}),
            lambda d: d["meta"]["size"].update({"h": MAX_EDGE + 1}),
            lambda d: d["frames"]["left-cell.png"].update({"rotated": True}),
            lambda d: d["frames"]["left-cell.png"].update({"rotated": 0}),
            lambda d: d["frames"]["left-cell.png"].update({"trimmed": 1}),
            lambda d: d["frames"]["left-cell.png"].update({"pivot": {"x": 0, "y": 0}}),
            lambda d: d["frames"]["left-cell.png"].pop("sourceSize"),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"x": -1}),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"x": True}),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"w": 0}),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"w": 32.0}),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"x": MAX_EDGE + 1}),
            lambda d: d["frames"]["left-cell.png"]["frame"].update({"z": 0}),
            lambda d: d["frames"]["left-cell.png"]["frame"].pop("h"),
            lambda d: d["frames"]["left-cell.png"]["sourceSize"].update({"w": 0}),
            lambda d: d["frames"]["left-cell.png"]["spriteSourceSize"].update({"y": -1}),
            lambda d: d["frames"].update({"": frame(0)}),
            lambda d: d["frames"].update({"a" * 257: frame(0)}),
            lambda d: d["frames"].update({"\x00": frame(0)}),
            lambda d: d["frames"].update({"\ud800": frame(0)}),
        ]
        for idx, change in enumerate(changes):
            with self.subTest(case=idx):
                data = descriptor()
                change(data)
                self.case(data, 2)
        # A valid outside-bounds finding in the first frame must not leak a
        # partial report if any later frame is unsupported or malformed.
        bad = descriptor()
        bad["frames"]["left-cell.png"]["frame"]["w"] = 65
        bad["frames"]["right-cell.png"]["rotated"] = True
        self.case(bad, 2)

    def test_duplicate_and_invalid_json(self):
        text = encode(descriptor())
        malformed = [
            b'{"frames": {},"frames":{},"meta":{}}',
            text.replace(b'"left-cell.png":', b'"left-cell.png":{},"left-cell.png":', 1),
            text.replace(b'"x":0', b'"x":0,"x":0', 1),
            text.replace(b'"scale":"1"', b'"scale":"1","scale":"1"', 1),
            text.replace(b'"w":32', b'"w":NaN', 1),
            text.replace(b'"w":32', b'"w":Infinity', 1),
            text.replace(b'"x":0', b'"x":-0', 1),
            b'\xef\xbb\xbf' + text, b'\xff', b'{', b'[]',
            b'[' * 2000 + b']' * 2000,
        ]
        for i, data in enumerate(malformed):
            with self.subTest(case=i):
                self.config.write_bytes(data)
                self.failure()

    def test_bounded_inputs_and_output(self):
        # Fixed byte cap equality accepted; +1 rejected before parsing.
        raw = encode(descriptor())
        self.config.write_bytes(raw + b" " * (MAX_JSON_BYTES - len(raw)))
        self.check(0)
        self.config.write_bytes(raw + b" " * (MAX_JSON_BYTES + 1 - len(raw)))
        self.failure()
        # At the max frame count, even a finding for every frame fits in
        # the bounded report. Aliased rectangles intentionally remain legal.
        obj = descriptor()
        obj["frames"] = {"f" + str(i): frame(33) for i in range(MAX_FRAME_COUNT)}
        self.config.write_bytes(encode(obj))
        result, payload = self.check(1)
        self.assertEqual(result["frame_count"], MAX_FRAME_COUNT)
        self.assertEqual(result["finding_count"], MAX_FRAME_COUNT)
        self.assertLessEqual(len(payload), MAX_OUTPUT_BYTES)
        obj["frames"]["extra"] = frame(0)
        self.case(obj, 2)
        # Max length in UTF-8 bytes, not code points.
        obj = descriptor()
        obj["frames"]["가" * 85 + "a"] = frame(0)
        self.case(obj, 0)
        obj["frames"]["가" * 86] = frame(0)
        self.case(obj, 2)
        obj = descriptor()
        obj["meta"]["version"] = "v" * 1024
        self.case(obj, 0)

    def test_png_header_contract(self):
        source = self.image.read_bytes()
        bad_inputs = [
            source[:32],
            b"BAD!" + source[4:],
            source[:8] + b"\x00\x00\x00\x0c" + source[12:],
            source[:12] + b"BAD!" + source[16:],
            source[:16] + struct.pack(">I", 0) + source[20:],
            source[:16] + struct.pack(">I", MAX_EDGE + 1) + source[20:],
            source[:24] + b"\x03" + source[25:],
            source[:25] + b"\x01" + source[26:],
            source[:26] + b"\x01" + source[27:],
            source[:27] + b"\x01" + source[28:],
            source[:28] + b"\x02" + source[29:],
        ]
        for i, raw in enumerate(bad_inputs):
            with self.subTest(case=i):
                self.image.write_bytes(raw)
                self.failure()
        # Explicitly only a syntactically valid first 33-byte header is in
        # scope. No image decode, CRC, pixel or completeness guarantee.
        self.image.write_bytes(source[:33])
        self.check(0)
        wide = source[:16] + struct.pack(">II", MAX_EDGE, MAX_EDGE) + source[24:33]
        self.image.write_bytes(wide)
        obj = descriptor(MAX_EDGE, MAX_EDGE)
        obj["frames"] = {"edge": frame(MAX_EDGE - 1, MAX_EDGE - 1, 1, 1)}
        self.case(obj, 0)
        obj["frames"]["edge"]["frame"]["w"] = MAX_EDGE
        fail = self.case(obj, 1)
        self.assertEqual(fail["findings"][0]["right"], MAX_EDGE * 2 - 1)

    def test_safe_explicit_files_and_privacy(self):
        secret = "PRIVATE_USER_DO_NOT_ECHO"
        named = self.root / (secret + ".PNG")
        named.write_bytes(self.image.read_bytes())
        obj = descriptor(image=named.name)
        obj["frames"][secret + "_frame"] = frame(33)
        obj["meta"]["app"] = secret + "_metadata"
        self.config.write_bytes(encode(obj))
        result, raw = self.check(1, named, self.config)
        self.assertEqual(result["findings"][0]["frame_ordinal"], 3)
        self.assertNotIn(secret.encode("ascii"), raw)
        self.assertNotIn(str(self.root).encode("utf-8"), raw)
        obj["meta"]["image"] = "https://" + secret + "/atlas.png"
        self.config.write_bytes(encode(obj))
        self.failure(named, self.config, secret)
        self.failure(self.root / (secret + ".png"), self.config, secret)
        bad_path = self.root / "ordinary-dir.png"
        bad_path.mkdir()
        self.failure(bad_path, self.config)
        bad_config = self.root / "ordinary-dir.json"
        bad_config.mkdir()
        self.failure(named, bad_config)
        wrong_extension = self.root / (secret + ".txt")
        wrong_extension.write_bytes(self.image.read_bytes())
        self.failure(wrong_extension, self.config, secret)
        # The same basename case mismatch is valid metadata, not an OS
        # lookup (even on case-insensitive filesystems).
        obj = descriptor(image=named.name.lower())
        self.config.write_bytes(encode(obj))
        result, _ = self.check(1, named, self.config)
        self.assertEqual(result["findings"], [{"code": "ATLAS_IMAGE_NAME_MISMATCH"}])
        self.assertEqual(digest(named), digest(self.image))
        # No raw argv values in failure/help output.
        p = self.invoke(named, self.config, "--" + secret)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, b"")
        self.assertNotIn(secret.encode("ascii"), p.stderr)

    def test_symlink_and_special_leaves_where_supported(self):
        image_link = self.root / "link.png"
        config_link = self.root / "link.json"
        try:
            image_link.symlink_to(self.image)
            config_link.symlink_to(self.config)
        except (OSError, NotImplementedError):
            image_link.unlink(missing_ok=True)
            config_link.unlink(missing_ok=True)
        else:
            self.failure(image_link, self.config)
            self.failure(self.image, config_link)
            dangling = self.root / "dangling.png"
            dangling.symlink_to(self.root / "does-not-exist.png")
            self.failure(dangling, self.config)
        if hasattr(os, "mkfifo"):
            fifo = self.root / "pipe.png"
            os.mkfifo(fifo)
            self.failure(fifo, self.config)
            other = self.root / "pipe.json"
            os.mkfifo(other)
            self.failure(self.image, other)

    def test_stdout_failure_and_snapshot_unchanged(self):
        global calls
        calls += 1
        # No reader exists before spawning, so the OS rejects writes.
        r, w = os.pipe()
        os.close(r)
        try:
            p = subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.image), str(self.config)],
                               cwd=self.root, stdout=w, stderr=subprocess.PIPE, timeout=30)
        finally:
            os.close(w)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn(b"Could not write the atlas report.", p.stderr)
        original = {self.image: (digest(self.image), self.image.stat().st_mtime_ns),
                    self.config: (digest(self.config), self.config.stat().st_mtime_ns)}
        a, first = self.check(0)
        b, second = self.check(0)
        self.assertEqual((a, first), (b, second))
        self.assertEqual({p: (digest(p), p.stat().st_mtime_ns) for p in original}, original)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AtlasPair)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"Atlas pair contract: {calls} actual CLI/helper subprocesses.")
    sys.exit(not result.wasSuccessful())
