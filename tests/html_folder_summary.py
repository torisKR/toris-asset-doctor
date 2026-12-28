"""Actual offline top-level folder totals, checked against CLI JSON.

After a release build, use the pinned browser harness or run:
    python tests/html_folder_summary.py --chromium-executable /path/to/chromium
Optional --baseline checks exact old text/JSON/summary and HTML after
removing only the new section and its conditional style.
"""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_appearance import CONTRAST_JS, assert_focus, assert_palette
from html_report import assert_rankings, display_path, png, put, snapshot
from html_policy_settings import DEFAULTS, assert_settings
from html_format_summary import assert_totals
from webp_contract import JPEG, STATIC_BYTES


def fixtures(base):
    (base / "empty").mkdir()
    for name, count, groups in (
        ("nineteen", 19, (None, "textures")),
        ("single", 20, ("textures",)),
        ("twenty", 20, (None, "textures")),
        ("unicode", 20, (None, "Files at scan root", "Other 1 group",
                         " fo\u200blder ", "long-" + "sprite-set-" * 16 + "<&'")),
    ):
        for i in range(count):
            group = groups[i % len(groups)]
            name_part = f"tile-{i:03}.png" if group is None else f"{group}/sub/tile-{i:03}.png"
            put(base / name, name_part, png(2, 3))
    put(base / "remainder", "small-root.png", png(1, 1))
    for i in range(20):
        put(base / "remainder", f"folder-{i % 5}/tile-{i:02}.png", png(2, 3))
    for i in range(12):
        put(base / "partial", f"root-{i:02}.png", png(2, 3))
    for i in range(8):
        put(base / "partial", f"textures/tile-{i:02}.png", png(3, 2))
    put(base / "partial", "textures/sub/deeper.png", png(9, 9))

    # Actual synthetic 1,000-record mixed catalog with 13 top-level groups
    # (root and 12 folders). No production data or mocked report.
    for i in range(1000):
        group = i % 13
        prefix = "" if group == 0 else f"folder-{group:02}/sub/"
        if i % 3 == 0:
            payload = png(i % 11 + 1, i % 7 + 1) + bytes(group * 13)
            ext = "png"
        elif i % 3 == 1:
            payload = JPEG
            ext = "jpg"
        else:
            payload = list(STATIC_BYTES.values())[i % len(STATIC_BYTES)]
            ext = "webp"
        put(base / "catalog", f"{prefix}asset-{i:04}.{ext}", payload)
    put(base / "catalog", "invalid.png", b"not a PNG")
    put(base / "catalog", "build/pruned.png", png(3, 3))
    put(base / "catalog", "notes.txt", b"not an image")

    # Current product interaction: actual literal folder spellings, root
    # excluded from the naming policy, selected mixed metadata and partial
    # coverage. The distinct filenames also work on case-insensitive hosts.
    for name in ("UPPER ROOT", "UPPER PARTIAL"):
        for group, count in ((None, 8), ("UI", 8), ("ui", 8),
                             ("sprites", 4), ("textures", 4), ("fonts", 2)):
            for i in range(count):
                prefix = "" if group is None else group + "/"
                stem = "upper" if group == "UI" else "lower" if group == "ui" else "tile"
                put(base / name, f"{prefix}{stem}-{i:02}.png", png(2, 3))
        put(base / name, "UI/Hero.JPG", JPEG)
        put(base / name, "ui/Atlas.webp", list(STATIC_BYTES.values())[0])
        put(base / name, "invalid.png", b"not a PNG")
        put(base / name, "build/PRUNED.PNG", png(3, 3))
        if name == "UPPER PARTIAL":
            put(base / name, "zz-child/deeper/hidden.PNG", png(3, 3))
    combined = ["--power-of-two", "--lowercase-paths", "--min-assets", "1",
                "--max-assets", "20", "--max-total-file-bytes", "1",
                "--max-total-image-pixels", "1"]
    return [
        ("empty", [], 0), ("missing", [], 2),
        ("nineteen", [], 0), ("single", [], 0), ("twenty", [], 0),
        ("unicode", [], 1), ("remainder", [], 0),
        ("partial", ["--max-depth", "1"], 2),
        ("catalog", [], 1), ("catalog", ["--jpeg"], 1),
        ("catalog", ["--webp"], 1), ("catalog", ["--jpeg", "--webp"], 1),
        # New policy settings must coexist with the folder overview and
        # original rankings; threshold equality, completed root findings
        # and incomplete suppression are tested separately.
        ("twenty", ["--power-of-two", "--min-assets", "20"], 1),
        ("partial", ["--max-depth", "1", "--power-of-two", "--min-assets", "21",
                     "--max-total-file-bytes", "1", "--max-total-image-pixels", "1"], 2),
        ("catalog", ["--jpeg", "--webp", "--power-of-two", "--min-assets", "1001",
                     "--max-total-file-bytes", "1", "--max-total-image-pixels", "1"], 1),
        ("UPPER ROOT", combined, 1),
        ("UPPER ROOT", ["--jpeg", "--webp", *combined], 1),
        ("UPPER PARTIAL", ["--jpeg", "--webp", "--max-depth", "1", *combined], 2),
        ("twenty", ["--jpeg", "--power-of-two", "--min-assets", "20",
                    "--max-assets", "20", "--require-format", "jpeg"], 1),
        ("partial", ["--jpeg", "--max-depth", "1", "--power-of-two",
                      "--min-assets", "21", "--max-assets", "21", "--require-format", "jpeg"], 2),
        ("UPPER ROOT", ["--jpeg", "--webp", *combined, "--require-format", "webp"], 1),
        ("UPPER PARTIAL", ["--jpeg", "--webp", "--max-depth", "1", *combined,
                           "--require-format", "webp"], 2),
    ]


def expected_groups(report):
    totals = defaultdict(lambda: [0, 0])
    for asset in report["assets"]:
        path = asset["path"]
        name = path.split("/", 1)[0] if "/" in path else None
        totals[name][0] += 1
        totals[name][1] += asset["bytes"]
    if len(report["assets"]) < 20 or len(totals) < 2:
        return [], 0
    ranked = sorted(totals.items(), key=lambda pair: (
        -pair[1][1], (pair[0] is not None, pair[0] or "")))
    rows = [(name, count, size, False) for name, (count, size) in ranked[:5]]
    if len(ranked) > 5:
        rest = ranked[5:]
        rows.append((len(rest), sum(v[0] for _, v in rest),
                     sum(v[1] for _, v in rest), True))
    return rows, len(totals)


def invoke(binary, base, args, code):
    result = subprocess.run([str(binary), *args], cwd=base, capture_output=True, timeout=30)
    assert result.returncode == code, (args, result.returncode, result.stderr)
    return result.stdout, result.stderr


def remove_overview(html):
    # Only conditional style and the single rendered section; no other CSS,
    # inventory rows, rank entries, controls or finding data are removed.
    marker = b'<section class="folder-summary"'
    style = b".folder-summary{"
    assert html.count(marker) == html.count(style) <= 1
    if marker not in html:
        return html
    start = html.index(style)
    end = html.index(b"</style>", start)
    html = html[:start] + html[end:]
    start = html.index(marker)
    end = html.index(b"</dl></section>\n", start) + len(b"</dl></section>\n")
    return html[:start] + html[end:]


def assert_folder_rows(page, report):
    expected, number_of_groups = expected_groups(report)
    region = page.get_by_role("region", name="Observed metadata by top-level folder")
    expect(region).to_have_count(int(bool(expected)))
    if not expected:
        return 0, None
    expect(region).to_be_visible()
    assert report["assets"] and number_of_groups >= 2
    hint = region.locator("#folder-summary-hint").text_content()
    assert "first relative folder" in hint and "files directly at the scan root" in hint
    assert "root first, then literal folder name order" in hint
    assert "not physical disk use, installed size or decoded memory" in hint
    assert ("Observed subset only" in hint) == (not report["complete"])
    expect(region).to_have_accessible_description(" ".join(hint.split()))
    rows = region.locator(".folder-row")
    expect(rows).to_have_count(len(expected))
    for row, (name, count, size, is_other) in zip(rows.all(), expected):
        if is_other:
            expect(row.locator(".folder-other")).to_have_text(
                f"Other {name} {'group' if name == 1 else 'groups'}")
            expect(row.locator("code.path,.folder-root")).to_have_count(0)
        elif name is None:
            expect(row.locator(".folder-root")).to_have_text("Files at scan root")
            expect(row.locator("code.path,.folder-other")).to_have_count(0)
        else:
            expect(row.locator(".folder-root,.folder-other")).to_have_count(0)
            code = row.locator("dt code.path")
            assert code.text_content() == display_path(name)
            assert code.get_attribute("dir") == "ltr"
            assert row.locator("dt").text_content().startswith("Folder: ")
            if name == " fo\u200blder ":
                expect(row.locator(".path-note")).to_have_text(
                    "Path note: component 1: 1 leading ASCII space (U+0020), 1 trailing ASCII space (U+0020), "
                    "1 zero-width space (U+200B) at 1-based scalar position 4")
            else:
                expect(row.locator(".path-note")).to_have_count(0)
        assert row.locator(".folder-count").text_content() == str(count)
        assert row.locator(".folder-bytes").text_content() == str(size)
        assert row.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert sum(int(el.text_content()) for el in region.locator(".folder-count").all()) == len(report["assets"])
    assert sum(int(el.text_content()) for el in region.locator(".folder-bytes").all()) == sum(a["bytes"] for a in report["assets"])
    expect(region.locator("a,button,input,summary,[tabindex]")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    ratios = page.evaluate(CONTRAST_JS, ".folder-summary h3,.folder-summary .hint, .folder-row dt, "
                           ".folder-row dt code,.folder-row dd,.folder-count,.folder-bytes")
    assert ratios and all(ratio >= 4.5 for _, ratio in ratios), ratios
    return len(expected), min(ratio for _, ratio in ratios)


def combined_policy_settings(flags, report):
    if "--power-of-two" not in flags:
        return None
    minimum = int(flags[flags.index("--min-assets") + 1])
    expected_pot = sorted(
        (a["path"], a.get("format", "png").upper() + "_DIMENSION_NOT_POWER_OF_TWO")
        for a in report["assets"]
        if any(side & (side - 1) for side in (a["width"], a["height"]))
    )
    actual_pot = sorted((i["path"], i["code"]) for i in report["issues"]
                        if i["code"].endswith("_DIMENSION_NOT_POWER_OF_TWO"))
    assert actual_pot == expected_pot and expected_pot
    minimum_issues = [i for i in report["issues"] if i["code"] == "ASSET_INVENTORY_SMALL"]
    assert len(minimum_issues) == int(report["complete"] and len(report["assets"]) < minimum)
    assert all(i["path"] == "" and i["severity"] == "warning" for i in minimum_issues)
    settings = dict(DEFAULTS)
    if "--max-depth" in flags:
        settings["--max-depth"] = flags[flags.index("--max-depth") + 1]
    for flag, code, observed in (
        ("--max-total-file-bytes", "ASSET_TOTAL_FILE_BYTES_LARGE",
         sum(a["bytes"] for a in report["assets"])),
        ("--max-total-image-pixels", "ASSET_TOTAL_IMAGE_PIXELS_LARGE",
         sum(a["width"] * a["height"] for a in report["assets"])),
    ):
        if flag in flags:
            value = flags[flags.index(flag) + 1]
            settings[flag] = value
            issues = [i for i in report["issues"] if i["code"] == code]
            assert len(issues) == int(report["complete"] and observed > int(value))
            assert all(i["path"] == "" and i["severity"] == "warning" for i in issues)
    settings["--power-of-two"] = "Enabled"
    if "--lowercase-paths" in flags:
        expected = sorted((a["path"], a.get("format", "png").upper() + "_PATH_ASCII_UPPERCASE")
                          for a in report["assets"]
                          if any("A" <= c <= "Z" for c in a["path"]))
        actual = sorted((i["path"], i["code"]) for i in report["issues"]
                        if i["code"].endswith("_PATH_ASCII_UPPERCASE"))
        assert actual == expected
        settings["--lowercase-paths"] = "Enabled"
    settings["--min-assets"] = str(minimum)
    if "--max-assets" in flags:
        maximum = flags[flags.index("--max-assets") + 1]
        settings["--max-assets"] = maximum
        issues = [i for i in report["issues"] if i["code"] == "ASSET_INVENTORY_LARGE"]
        assert len(issues) == int(report["complete"] and len(report["assets"]) > int(maximum))
        assert all(i["path"] == "" and i["severity"] == "warning" for i in issues)
    if "--require-format" in flags:
        required = flags[flags.index("--require-format") + 1]
        settings["--require-format"] = required
        issues = [i for i in report["issues"] if i["code"] == "ASSET_REQUIRED_FORMAT_MISSING"]
        present = any(a.get("format", "png") == required for a in report["assets"])
        assert len(issues) == int(report["complete"] and not present)
        assert all(i["path"] == "" and i["severity"] == "warning" for i in issues)
    return list(settings.items())


def assert_combined_settings(page, settings, report):
    if settings is None:
        return 0
    _, count = assert_settings(page, settings, report)
    hint = page.locator("#policy-settings-hint").text_content()
    assert ("The minimum inventory count also requires a completed scan." in hint) == (not report["complete"])
    if dict(settings).get("--max-assets"):
        assert ("The maximum inventory count also requires a completed scan." in hint) == (not report["complete"])
    if dict(settings).get("--require-format"):
        assert ("The selected-format requirement also requires a completed scan." in hint) == (not report["complete"])
    if dict(settings).get("--max-total-image-pixels"):
        summary = page.locator("#total-image-pixels-summary")
        expect(summary.locator(".observed-total-image-pixels")).to_have_text(
            str(sum(a["width"] * a["height"] for a in report["assets"])))
        assert ("no final total-budget result" in summary.text_content()) == (not report["complete"])
    return count


def assert_inventory(page, report):
    # Verify every original inventory path, encoded dimensions and bytes;
    # the presentation never duplicates/reorders actual metadata rows.
    actual = page.locator("#inventory .inventory-content tbody tr").evaluate_all(
        """rows => rows.map(row => ['.path','.dimensions','.byte-size'].map(
            selector => row.querySelector(selector).textContent))""")
    expected = [[display_path(a["path"]), f'{a["width"]} × {a["height"]} px',
                 f'{a["bytes"]} bytes'] for a in report["assets"]]
    assert actual == expected


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    default = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=default)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--chromium-executable", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    options = {"executable_path": str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views = print_views = rendered = comparisons = tab_steps = policy_rows = 0
    lowest = {"light": 100.0, "dark": 100.0, "print": 100.0}
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        cases = fixtures(base)
        browser = pw.chromium.launch(**options)
        for index, (name, flags, status) in enumerate(cases):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            raw, err = invoke(binary, base, command + ["--json"], status)
            assert not err
            report = json.loads(raw)
            settings = combined_policy_settings(flags, report)
            html, err = invoke(binary, base, command + ["--html"], status)
            assert not err
            assert (html, err) == invoke(binary, base, command + ["--html"], status)
            expected, count = expected_groups(report)
            assert html.count(b'.folder-summary{') == int(bool(expected))
            if "--lowercase-paths" in flags:
                prior_command = [part for part in command if part != "--lowercase-paths"]
                prior_json, prior_err = invoke(binary, base, prior_command + ["--json"], status)
                assert not prior_err
                prior_report = json.loads(prior_json)
                assert prior_report["assets"] == report["assets"]
                assert prior_report["complete"] == report["complete"]
                assert prior_report["issues"] == [i for i in report["issues"]
                    if not i["code"].endswith("_PATH_ASCII_UPPERCASE")]
                assert expected_groups(prior_report) == (expected, count)
                prior_html, prior_err = invoke(binary, base, prior_command + ["--html"], status)
                assert not prior_err
                for marker in (b'<section class="folder-summary"', b'<section class="format-summary"'):
                    def section(payload):
                        start = payload.index(marker)
                        end = payload.index(b"</section>", start) + len(b"</section>")
                        return payload[start:end]
                    assert section(prior_html) == section(html)
                # If both literal spellings exist on this filesystem, neither
                # the naming rule nor the overview may case-fold them.
                observed = {a["path"].split("/", 1)[0] for a in report["assets"] if "/" in a["path"]}
                literal_folders = {p.name for p in (base / name).iterdir() if p.is_dir()}
                if {"UI", "ui"} <= literal_folders:
                    assert {"UI", "ui"} <= observed
                    assert {"UI", "ui"} <= {row[0] for row in expected if not row[3]}
                assert all("UPPER ROOT" not in a["path"] and "UPPER PARTIAL" not in a["path"]
                           for a in report["assets"])
            if "--require-format" in flags:
                prior_command = list(command)
                start = prior_command.index("--require-format")
                del prior_command[start:start + 2]
                prior_json, prior_err = invoke(binary, base, prior_command + ["--json"], status)
                assert not prior_err
                prior_report = json.loads(prior_json)
                assert prior_report["assets"] == report["assets"]
                assert prior_report["complete"] == report["complete"]
                assert prior_report["issues"] == [i for i in report["issues"]
                    if i["code"] != "ASSET_REQUIRED_FORMAT_MISSING"]
                assert expected_groups(prior_report) == (expected, count)
                prior_html, prior_err = invoke(binary, base, prior_command + ["--html"], status)
                assert not prior_err
                for marker in (b'<section class="folder-summary"', b'<section class="format-summary"'):
                    def section(payload):
                        start = payload.index(marker)
                        end = payload.index(b"</section>", start) + len(b"</section>")
                        return payload[start:end]
                    assert section(prior_html) == section(html)
            if baseline:
                for mode in ([], ["--json"], ["--summary"], ["--dimensions"]):
                    assert invoke(binary, base, command + mode, status) == invoke(
                        baseline, base, command + mode, status)
                    comparisons += 1
                prior, err = invoke(baseline, base, command + ["--html"], status)
                assert not err and remove_overview(html) == prior
                comparisons += 1
            if name == "catalog" and "--jpeg" in flags and "--webp" in flags:
                assert len(report["assets"]) == 1000 and count == 13 and len(expected) == 6
            if name == "partial":
                assert len(report["assets"]) == 20 and not report["complete"] and count == 2
            if name == "remainder":
                assert len(expected) == 6 and expected[-1] == (1, 1, len(png(1, 1)), True)
                assert all(row[0] is not None for row in expected[:-1])
            if name in ("nineteen", "single"):
                assert not expected
            if name == "twenty":
                assert len(report["assets"]) == 20 and count == 2 and len(expected) == 2
            output = base / f"folder-report-{index}.html"
            output.write_bytes(html)
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    page = browser.new_page(viewport={"width": width, "height": 850},
                                            color_scheme=appearance, device_scale_factor=1)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    assert_palette(page, appearance)
                    policy_rows += assert_combined_settings(page, settings, report)
                    rows, ratio = assert_folder_rows(page, report)
                    assert_totals(page, report)
                    assert_inventory(page, report)
                    assert_rankings(page, report)
                    if ratio is not None:
                        lowest[appearance] = min(lowest[appearance], ratio)
                        rendered += rows
                        columns = page.locator(".folder-row").first.evaluate(
                            "el => getComputedStyle(el).gridTemplateColumns.split(' ').length")
                        assert columns == (1 if width == 320 else 2)
                        # Existing keyboard sequence from the warnings group
                        # through the ranking disclosure to the inventory.
                        warning = page.locator("#warning-findings summary")
                        warning.focus()
                        page.keyboard.press("Tab")
                        warning_return = page.locator("#warning-findings .section-return a")
                        if warning_return.count():
                            assert_focus(warning_return, appearance)
                            page.keyboard.press("Tab")
                            tab_steps += 1
                        rank = page.locator(".rank-details > summary")
                        assert_focus(rank, appearance)
                        page.keyboard.press("Tab")
                        assert_focus(page.locator(".inventory-details > summary"), appearance)
                        tab_steps += 2
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_combined_settings(page, settings, report)
                    rows_print, ratio_print = assert_folder_rows(page, report)
                    assert_totals(page, report)
                    assert rows_print == rows
                    if ratio_print is not None:
                        lowest["print"] = min(lowest["print"], ratio_print)
                    print_views += 1
                    assert_inventory(page, report)
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_palette(page, appearance)
                    expect(page.locator("script,img,svg,iframe,object,embed,link,[onload],[onerror]")).to_have_count(0)
                    assert requests == [url] and not errors, (requests, errors)
                    assert snapshot(tree) == before
                    views += 1
                    page.close()
        print(f"PASS Chromium {browser.version}: {len(cases)} states, {views} screen/{print_views} print, "
              f"{rendered} exact summary rows; 1,000 selected assets -> 6 grouped rows, "
              f"{tab_steps} existing keyboard steps, {policy_rows} exact combined policy rows, "
              f"contrast {lowest}, {comparisons} baseline comparisons; no requests or source changes")
        browser.close()


if __name__ == "__main__":
    main()
