"""Actual offline HTML, exact filename groups and opt-in scan-settings context."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import assert_palette, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS, assert_settings
from html_report import assert_rankings, png, put, run, snapshot

FLAG = "--require-unique-filenames"
CODE = "ASSET_FILENAME_COLLISION"


def cases(base):
    fixtures = Path(__file__).resolve().parent / "fixtures"
    for folder in ("a", "b"):
        put(base, f"mixed/{folder}/tile.png", png(32, 16))
        put(base, f"mixed/{folder}/photo.jpg", (fixtures / "jpeg/orientation-6.jpg").read_bytes())
        put(base, f"mixed/{folder}/atlas.webp", (fixtures / "webp/aligned.webp").read_bytes())
    put(base, "mixed/c/Tile.png", png(16, 16))
    put(base, "mixed/z/deep/late.png", png(16, 16))
    put(base, "unique/a/tile.png", png(32, 16))
    put(base, "unique/b/Tile.png", png(16, 16))
    put(base, "broken/a/tile.png", png(32, 16))
    put(base, "broken/b/tile.png", b"invalid")
    for i in range(12):
        put(base, f"rank/folder-{i}/hero.png", png(32 + i, 16))
    (base / "empty").mkdir()
    return [
        ("mixed", ["--jpeg", "--webp"], 0, None),
        ("unique", [FLAG], 0, {FLAG: "Enabled"}),
        ("mixed", [FLAG], 1, {FLAG: "Enabled"}),
        ("mixed", ["--jpeg", "--webp", FLAG], 1, {FLAG: "Enabled"}),
        ("mixed", ["--jpeg", "--webp", "--max-depth", "1", FLAG], 2, {"--max-depth": "1", FLAG: "Enabled"}),
        ("mixed", ["--webp", "--require-format", "webp", FLAG], 1, {FLAG: "Enabled", "--require-format": "webp"}),
        ("broken", [FLAG], 1, {FLAG: "Enabled"}),
        ("empty", [FLAG], 0, {FLAG: "Enabled"}),
        ("missing", [FLAG], 2, {FLAG: "Enabled"}),
        ("rank", [FLAG], 1, {FLAG: "Enabled"}),
    ]


def main():
    source = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", source / "target"))
    binary = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=binary)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else binary
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views = findings = jumps = exact = 0
    with tempfile.TemporaryDirectory(prefix="asset-filename-html-") as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        selected = cases(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, code, changed) in enumerate(selected):
            tree = base / name
            before = snapshot(tree)
            report = json.loads(run(binary, base, ["scan", name, *flags, "--json"], code))
            groups = Counter(a["path"].rsplit("/", 1)[-1] for a in report["assets"])
            expected = sorted(a["path"] for a in report["assets"]
                              if FLAG in flags and report["complete"] and groups[a["path"].rsplit("/", 1)[-1]] > 1)
            actual = [i for i in report["issues"] if i["code"] == CODE]
            assert [i["path"] for i in actual] == expected
            assert all(i["severity"] == "warning" and f"{groups[i['path'].rsplit('/', 1)[-1]]} successfully inventoried paths" in i["message"] for i in actual)
            previous = [f for f in flags if f != FLAG]
            prior_code = 2 if not report["complete"] else int(any(i["code"] != CODE for i in report["issues"]))
            prior_json = json.loads(run(baseline, base, ["scan", name, *previous, "--json"], prior_code))
            assert {**report, "issues": [i for i in report["issues"] if i["code"] != CODE]} == prior_json
            html = run(binary, base, ["scan", name, *flags, "--html"], code)
            assert html == run(binary, base, ["scan", name, *flags, "--html"], code)
            prior_html = run(baseline, base, ["scan", name, *previous, "--html"], prior_code)
            if FLAG not in flags:
                assert html == prior_html
            for marker in (b'<section class="format-summary"', b'<details class="rank-details">'):
                if marker in html:
                    assert marker in prior_html
                    end = b"</details>" if marker.startswith(b"<details") else b"</section>"
                    assert html.split(marker, 1)[1].split(end, 1)[0] == prior_html.split(marker, 1)[1].split(end, 1)[0]
            exact += 1
            settings = list({**DEFAULTS, **changed}.items()) if changed is not None else None
            output = base / f"filename-report-{index}.html"
            output.write_bytes(html)
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850},
                                            color_scheme=appearance, device_scale_factor=1, has_touch=width == 320)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    assert_palette(page, appearance)
                    assert_settings(page, settings, report)
                    hint = " ".join(page.locator("#policy-settings-hint").all_text_contents())
                    qualifier = "The exact filename collision check also requires a completed scan."
                    assert (qualifier in hint) == (FLAG in flags and not report["complete"])
                    assert_detail_rows(page, report)
                    assert_totals(page, report)
                    assert_rankings(page, report)
                    assert_breakdown(page, report)
                    keyboard_and_hover(page, url, appearance)
                    jumps += assert_code_navigation(page, report, url, appearance)
                    assert_details_visible(page, report)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_settings(page, settings, report)
                    assert_details_visible(page, report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests) and not errors
                    assert snapshot(tree) == before
                    findings += len(actual)
                    views += 1
                    page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} states, {views} screen+print, "
              f"{findings} exact rendered filename findings, {jumps} native navigation jumps, {exact} old region matches, no requests/writes")
        browser.close()


if __name__ == "__main__":
    main()
