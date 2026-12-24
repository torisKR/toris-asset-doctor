"""Regression of actual standalone CLI output in Chromium, not a mock report.

After cargo build --release and installing Playwright Chromium:
    python tests/html_report.py [PATH_TO_CLI] [--screenshots DIR]
An installed alternative Chromium can be supplied with --chromium-executable.
No network access or production artwork at test time.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

from playwright.sync_api import expect, sync_playwright

from jpeg_contract import FIXTURES as JPEG_FIXTURES, frame as jpeg_frame


def png(width, height, header_only=False):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    head = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",
            struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)))
    if header_only:
        return head
    raw = (b"\0" + b"\x20\x40\x60\xff" * width) * height
    return head + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def put(root, rel, payload):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): (
            p.stat().st_mtime_ns,
            p.stat().st_mode,
            p.stat().st_size,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None,
        ) for p in root.rglob("*")
    }


def run(binary, cwd, args, exit_code):
    result = subprocess.run([str(binary), *args], cwd=cwd, capture_output=True, timeout=30)
    assert result.returncode == exit_code, (args, result.returncode, result.stdout, result.stderr)
    assert not result.stderr, result.stderr
    return result.stdout


def fixtures(base):
    empty = base / "empty"
    empty.mkdir()
    clean = base / "clean"
    put(clean, "sprites/한글 hero.png", png(12, 8))
    put(clean, "ui/portrait.png", png(4, 2))
    # The scanner can inventory a BOM in an otherwise valid filename, but
    # the human-readable HTML must not hide that character.
    put(clean, "ui/b\ufeffom.png", png(2, 3))
    problems = base / "problems"
    put(problems, "assets/a.png", png(1, 1))
    put(problems, "not-an-image.png", b"not a PNG")
    hostile = "bad <svg onload=\"alert(1)\">&'.png" if os.name != "nt" else "bad & name.png"
    put(problems, hostile, png(4097, 1))
    # Header-only large dimensions: this is a metadata/header checker, not a decoder.
    long_name = "sprites/" + "very-long-sprite-name-" * 7 + "끝.png"
    put(problems, long_name, png(2147483647, 1234567890, header_only=True))
    if os.name != "nt":
        put(problems, "UI/Banner.png", png(2, 2))
        put(problems, "ui/banner.PNG", png(2, 2))
    partial = base / "partial"
    put(partial, "a-known.png", png(4097, 1))
    put(partial, "z-subfolder/b.png", png(2, 2))
    # Enumerate two root entries then hit the cap in the child directory,
    # leaving a real observed PNG and warning alongside the incomplete error.
    mixed = base / "mixed"
    put(mixed, "art/one.jpg", (JPEG_FIXTURES / "orientation-1.jpg").read_bytes())
    put(mixed, "art/six.JPEG", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    put(mixed, "tile.png", png(2, 3))
    put(mixed, "b\ufeffom.jpg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    mixed_problems = base / "mixed-problems"
    put(mixed_problems, "a.png", png(3, 4))
    jpeg_hostile = "bad <svg onload=\"alert(1)\">&'.jpg" if os.name != "nt" else "bad & name.jpg"
    put(mixed_problems, jpeg_hostile, b"\xff\xd8" + jpeg_frame(4097, 1))
    put(mixed_problems, "truncated.jpg", b"\xff\xd8")
    put(mixed_problems, "unsupported.JPG", b"\xff\xd8\xff\xf7")
    mixed_partial = base / "mixed-partial"
    put(mixed_partial, "a-known.jpg", (JPEG_FIXTURES / "gray.jpg").read_bytes())
    put(mixed_partial, "z-child/b.png", png(2, 2))
    jpeg_capped = base / "jpeg-capped"
    put(jpeg_capped, "a-known.png", png(1, 1))
    put(jpeg_capped, "capped.jpg", b"\xff\xd8" + b"\xff" * 4097 + jpeg_frame(1, 1))
    return [
        ("empty", [], 0, "COMPLETE · no PNG metadata records (exit 0)"),
        ("clean", [], 0, "PASS · no findings (exit 0)"),
        ("problems", [], 1, "FINDINGS · review required (exit 1)"),
        ("partial", ["--max-entries", "2"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("missing", [], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("empty", ["--jpeg"], 0, "COMPLETE · no PNG/JPEG metadata records (exit 0)"),
        ("mixed", ["--jpeg"], 0, "PASS · no findings (exit 0)"),
        ("mixed-problems", ["--jpeg"], 1, "FINDINGS · review required (exit 1)"),
        ("mixed-partial", ["--jpeg", "--max-entries", "2"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("missing", ["--jpeg"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("jpeg-capped", ["--jpeg"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
    ]


def display_path(path):
    return path.replace("\ufeff", r"\u{feff}")


def assert_dom(page, report, status):
    mixed = report["schema_version"] == 3
    scope = "PNG/JPEG" if mixed else "PNG"
    expect(page.locator("#scan-status")).to_have_text(status)
    expect(page.locator("#inventory-title")).to_have_text(f"{scope} metadata inventory")
    assert f"LOCAL {scope} PREFLIGHT" in page.locator(".eyebrow").text_content()
    if mixed:
        assert "EXIF orientation is not applied" in page.locator("#inventory-hint").text_content()
        assert "no complete pixel decoding" in page.locator(".notes").text_content()
    errors = [x for x in report["issues"] if x["severity"] == "error"]
    warnings = [x for x in report["issues"] if x["severity"] == "warning"]
    assert page.locator(".metric dt").all_text_contents() == [
        "Directory entries checked", f"{scope} metadata records", "Errors", "Warnings"]
    assert page.locator(".metric dd").all_text_contents() == [
        str(report["entries_seen"]), str(len(report["assets"])), str(len(errors)), str(len(warnings))]
    for severity, issues in (("error", errors), ("warning", warnings)):
        group = page.locator(f"#{severity}-findings")
        expect(group.locator("summary")).to_have_text(
            f"{'Errors' if severity == 'error' else 'Warnings'} ({len(issues)})")
        rows = group.locator(".entry")
        expect(rows).to_have_count(len(issues))
        for row, item in zip(rows.all(), issues):
            assert row.locator(".badge").text_content() == severity
            assert row.locator(".issue-code").text_content() == item["code"]
            assert row.locator(".path").text_content() == display_path(item["path"] or "(scan root)")
            assert row.locator(".message").text_content() == item["message"]
    rows = page.locator("#inventory table tbody tr")
    expect(rows).to_have_count(len(report["assets"]))
    if report["assets"]:
        assert page.locator("#inventory th").all_text_contents() == [
            "Format / relative path" if mixed else "Relative path",
            "Encoded width × height / bytes" if mixed else "Width × height / bytes"]
        for row, item in zip(rows.all(), report["assets"]):
            assert row.locator(".path").text_content() == display_path(item["path"])
            if mixed:
                assert row.locator(".badge.format").text_content() == item["format"].upper()
            else:
                assert row.locator(".badge.format").count() == 0
            assert row.locator(".dimensions").text_content() == f'{item["width"]} × {item["height"]} px'
            assert row.locator(".byte-size").text_content() == f'{item["bytes"]} bytes'
    else:
        expect(page.locator("#inventory .empty-note")).to_have_text(f"No {scope} metadata records in this report.")
    if not report["complete"]:
        assert "Observed subset only" in page.locator("#inventory-hint").text_content()
        assert "observed subset" in page.locator(".scope").text_content()
    # All dynamic values must have remained text, even the hostile filename.
    expect(page.locator("script, img, svg, iframe, object, embed, link, [onload], [onerror]")).to_have_count(0)
    assert page.locator("style").count() == 1
    assert [a.get_attribute("href") for a in page.locator("a[href]").all()] == [
        "#error-findings", "#warning-findings", "#inventory"]
    assert page.locator('meta[name="referrer"]').get_attribute("content") == "no-referrer"
    assert "\ufeff" not in page.locator("main").text_content()
    assert page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content") == (
        "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal page overflow"


def keyboard_check(page, page_url, has_assets, mixed):
    first = page.get_by_role("link", name="Errors", exact=False)
    page.keyboard.press("Tab")
    expect(first).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(page_url + "#error-findings")
    summary = page.locator("#error-findings summary")
    summary.focus()
    expect(summary).to_be_focused()
    page.keyboard.press("Space")
    assert not page.locator("#error-findings").evaluate("node => node.open")
    expect(summary).to_be_focused()
    page.keyboard.press("Enter")
    assert page.locator("#error-findings").evaluate("node => node.open")
    inventory = page.get_by_role("link", name="PNG/JPEG inventory" if mixed else "PNG inventory", exact=False)
    inventory.focus()
    expect(inventory).to_be_focused()
    page.keyboard.press("Enter")
    expect(page).to_have_url(page_url + "#inventory")
    if has_assets:
        inventory_summary = page.locator("#inventory summary")
        inventory_summary.focus()
        page.keyboard.press("Space")
        assert not page.locator("#inventory details").evaluate("node => node.open")
        expect(inventory_summary).to_be_focused()
        page.keyboard.press("Enter")
        assert page.locator("#inventory details").evaluate("node => node.open")


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    browser_options = ({"executable_path": str(args.chromium_executable.resolve())}
                       if args.chromium_executable else {})
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        cases = fixtures(base)
        browser = pw.chromium.launch(**browser_options)
        for name, flags, code, status in cases:
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            json_bytes = run(binary, base, command + ["--json"], code)
            report = json.loads(json_bytes)
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            assert str(base).encode() not in html
            assert b"alert(1)" not in html or b"&lt;svg onload=&quot;alert(1)&quot;" in html
            output = base / f"{name}.html"
            output.write_bytes(html)
            assert snapshot(tree) == before, "source tree was changed"
            for width in (320, 1280):
                page = browser.new_page(viewport={"width": width, "height": 850}, device_scale_factor=1)
                requests, errors, dialogs = [], [], []
                page.on("request", lambda request: requests.append(request.url))
                page.on("pageerror", lambda error: errors.append(str(error)))
                def on_dialog(dialog):
                    dialogs.append(dialog.message)
                    dialog.dismiss()
                page.on("dialog", on_dialog)
                url = output.as_uri()
                page.goto(url)
                assert_dom(page, report, status)
                if args.screenshots and name in ("problems", "mixed-problems"):
                    page.screenshot(path=args.screenshots / f"{name}-report-{width}.png")
                keyboard_check(page, url, bool(report["assets"]), report["schema_version"] == 3)
                assert_dom(page, report, status)
                if args.screenshots and name in ("problems", "mixed-problems"):
                    page.screenshot(path=args.screenshots / f"{name}-inventory-{width}.png")
                assert all(request == url for request in requests), requests
                assert not errors and not dialogs, (errors, dialogs)
                page.close()
        print(f"PASS: actual Chromium {browser.version} file:// HTML; {len(cases)} PNG/mixed states × 320/1280, JSON parity, keyboard, escaped names, no requests or changes")
        browser.close()


if __name__ == "__main__":
    main()
