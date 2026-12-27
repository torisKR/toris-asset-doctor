"""Actual offline HTML appearance regression in pinned Chromium.

After cargo build --release:
    python tests/html_appearance.py --chromium-executable /path/to/chromium
An optional --baseline executable verifies exact pre-feature HTML after
removing the dark-screen CSS rule, text/JSON parity, and light/print pixels.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from html_report import JPEG_FIXTURES, fixtures, png, put, run, snapshot

PALETTES = {
    "light": dict(
        bg="#edf3f4", surface="#ffffff", ink="#142b37", muted="#465d67",
        line="#cbd9df", teal="#096b65", warn="#794409", bad="#9c2635",
        pass_ink="#135a44", pass_bg="#e0f5ed", neutral="#e6eef1",
        warn_bg="#fff0d5", bad_bg="#fbe7e9", link_hover="#e6f2f1",
        summary_hover="#edf5f5", focus="#1f5bbb",
    ),
    "dark": dict(
        bg="#101b22", surface="#182a34", ink="#e8f2f4", muted="#adc2ce",
        line="#697f8d", teal="#6cd7ca", warn="#ffd08a", bad="#ffabb5",
        pass_ink="#8ce0b5", pass_bg="#183d33", neutral="#24404a",
        warn_bg="#462f16", bad_bg="#4a232a", link_hover="#203b40",
        summary_hover="#203b40", focus="#8fbeff",
    ),
}


def rgb(value):
    return "rgb(" + ", ".join(str(int(value[i:i + 2], 16)) for i in (1, 3, 5)) + ")"


def assert_palette(page, appearance):
    p = PALETTES[appearance]
    assert page.locator("html").evaluate("el => getComputedStyle(el).colorScheme") == appearance
    # Exact computed colors, not a check that a CSS string exists. Badge
    # entries may be absent depending on which real CLI scan was performed.
    specs = (
        ("body", "backgroundColor", p["bg"]),
        ("body", "color", p["ink"]),
        (".hero, .panel, .notes", "backgroundColor", p["surface"]),
        (".panel, .notes", "borderTopColor", p["line"]),
        (".hero", "borderTopColor", p["teal"]),
        (".eyebrow, .jump a, .section-return a", "color", p["teal"]),
        (".lead, .scope, .hint, .metric dt, th, .byte-size", "color", p["muted"]),
        (".status.pass", "color", p["pass_ink"]),
        (".status.pass", "backgroundColor", p["pass_bg"]),
        (".status.empty, .badge.format", "backgroundColor", p["neutral"]),
        (".status.empty, .badge.format", "color", p["ink"]),
        (".status.warning, .badge.warning", "color", p["warn"]),
        (".status.warning, .badge.warning", "backgroundColor", p["warn_bg"]),
        (".status.error, .badge.error", "color", p["bad"]),
        (".status.error, .badge.error", "backgroundColor", p["bad_bg"]),
        (".metric.warning dd, .group.warning:not(.empty-group) summary", "color", p["warn"]),
        (".metric.error dd, .group.error:not(.empty-group) summary", "color", p["bad"]),
        (".group.empty-group summary", "color", p["muted"]),
    )
    computed = page.evaluate(
        """specs => specs.map(([selector, property]) =>
            [...document.querySelectorAll(selector)].map(el => getComputedStyle(el)[property]))""",
        [[selector, property] for selector, property, _ in specs],
    )
    for spec, actual in zip(specs, computed):
        expected = rgb(spec[2])
        assert all(value == expected for value in actual), (appearance, spec, actual)
    for selector in ("body", ".hero", "#scan-status", ".jump a", ".group summary"):
        assert page.locator(selector).count() > 0, selector


# Independent contrast calculation over *rendered*, visible text, with
# effective background inherited from the nearest opaque painted surface.
# No WCAG-compliance claim; this checks the targeted readable text treatments.
CONTRAST_JS = """selector => {
    const rgb = value => {
        const v = value.match(/[\\d.]+/g).map(Number);
        if (v.length === 3) v.push(1);
        if (v.length !== 4) throw Error(value);
        return v;
    };
    const lum = v => {
        const [r,g,b] = v.slice(0,3).map(x => {
            const s = x / 255;
            return s <= .04045 ? s / 12.92 : ((s+.055)/1.055)**2.4;
        });
        return .2126*r + .7152*g + .0722*b;
    };
    const ratio = (a,b) => {
        const l = [lum(a),lum(b)].sort((a,b)=>b-a);
        return (l[0]+.05)/(l[1]+.05);
    };
    const background = el => {
        for (let node=el; node; node=node.parentElement) {
            const bg = rgb(getComputedStyle(node).backgroundColor);
            if (bg[3] === 1) return bg;
            if (bg[3] !== 0) throw Error('Unexpected partial opacity: '+bg);
        }
        throw Error('No opaque backdrop');
    };
    return [...document.querySelectorAll(selector)]
        .filter(el => el.getClientRects().length > 0 && el.textContent.trim())
        .map(el => [el.className || el.tagName,
            ratio(rgb(getComputedStyle(el).color),background(el))]);
}"""


def contrast_between(a, b):
    def luminance(value):
        values = [int(x) / 255 for x in value[4:-1].split(", ")]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
        return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + .05) / (low + .05)


def assert_text_contrast(page):
    ratios = page.evaluate(
        CONTRAST_JS,
        "h1, h2, h3, .eyebrow, .lead, #scan-status, .scope, "
        ".metric dt, .metric dd, .jump a, .section-return a, .group summary, "
        "details summary, .badge, .issue-code, .path, .message, .hint, "
        ".empty-note, .rank-value, table th, .dimensions, .byte-size, .notes p",
    )
    assert len(ratios) >= 12, ratios
    weakest = min(ratio for _, ratio in ratios)
    assert all(ratio >= 4.5 for _, ratio in ratios), ratios
    return weakest


def computed_style(locator, property):
    return locator.evaluate("(el,p) => getComputedStyle(el)[p]", property)


def assert_focus(locator, appearance):
    expect(locator).to_be_focused()
    assert computed_style(locator, "outlineStyle") == "solid"
    assert computed_style(locator, "outlineWidth") == "3px"
    color = computed_style(locator, "outlineColor")
    assert color == rgb(PALETTES[appearance]["focus"]), color
    assert contrast_between(color, rgb(PALETTES[appearance]["surface"])) >= 3


def keyboard_and_hover(page, url, appearance):
    p = PALETTES[appearance]
    first = page.locator(".jump a").first
    first.hover()
    assert computed_style(first, "backgroundColor") == rgb(p["link_hover"])
    assert contrast_between(computed_style(first, "color"),
                            computed_style(first, "backgroundColor")) >= 4.5
    if appearance == "dark":
        assert contrast_between(computed_style(first, "borderTopColor"), rgb(p["surface"])) >= 3
    page.mouse.move(0, 0)
    page.keyboard.press("Tab")
    assert_focus(first, appearance)
    page.keyboard.press("Enter")
    expect(page).to_have_url(url + "#error-findings")
    group = page.locator("#error-findings")
    summary = group.locator("summary")
    summary.hover()
    assert computed_style(summary, "backgroundColor") == rgb(p["summary_hover"])
    summary.focus()
    page.keyboard.press("Space")
    assert not group.evaluate("el => el.open")
    assert_focus(summary, appearance)
    page.keyboard.press("Enter")
    assert group.evaluate("el => el.open")
    # If later inventory ranking or return navigation features are present,
    # exercise their real controls too. This maintains the appearance gate
    # across the integration sequence, without adding any report controls.
    rank = page.locator("#inventory .rank-details")
    if rank.count():
        rank_summary = rank.locator("summary")
        rank_summary.focus()
        page.keyboard.press("Space")
        assert rank.evaluate("el => el.open")
        assert_focus(rank_summary, appearance)
        assert_text_contrast(page)
        # The added secondary values are readable when the existing rank
        # disclosure is opened, in both screen themes and in light print.
        contexts = rank.locator(".rank-context")
        expect(contexts).to_have_count(10)

        def check_contexts(scheme):
            assert_palette(page, scheme)
            assert contexts.evaluate_all("""nodes => nodes.every(el =>
                el.getClientRects().length && el.scrollWidth <= el.clientWidth + 1)""")
            ratios = page.evaluate(CONTRAST_JS, ".rank-context, .rank-context .number")
            assert len(ratios) == 20 and all(ratio >= 4.5 for _, ratio in ratios), ratios
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        check_contexts(appearance)
        page.emulate_media(media="print", color_scheme="dark")
        check_contexts("light")
        page.emulate_media(media="screen", color_scheme=appearance)
        assert_focus(rank_summary, appearance)
        page.keyboard.press("Space")
        assert not rank.evaluate("el => el.open")
        expect(contexts.first).to_be_hidden()
    links = page.locator("#inventory .section-return a")
    if links.count():
        link = links.last
        link.hover()
        assert computed_style(link, "backgroundColor") == rgb(p["link_hover"])
        page.locator("#inventory .inventory-details > summary").focus()
        page.keyboard.press("Tab")
        assert_focus(link, appearance)
        page.keyboard.press("Enter")
        title = page.locator("#report-title")
        expect(page).to_have_url(url + "#report-title")
        assert_focus(title, appearance)
    page.mouse.move(0, 0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def assert_required_inventory(page, report, flags, appearance, *, keyboard=False):
    if "--require-assets" not in flags:
        return
    expected = report["complete"] and not report["assets"]
    empty_findings = [x for x in report["issues"] if x["code"] == "ASSET_INVENTORY_EMPTY"]
    assert len(empty_findings) == int(expected), report
    root_warning = page.locator("#warning-findings .entry").filter(
        has=page.get_by_text("ASSET_INVENTORY_EMPTY", exact=True))
    expect(root_warning).to_have_count(int(expected))
    if not expected:
        return
    finding = empty_findings[0]
    assert finding["path"] == "" and finding["severity"] == "warning", finding
    scope = "PNG/JPEG" if "--jpeg" in flags else "PNG"
    assert finding["message"].startswith(f"No {scope} metadata records were read successfully.")
    expect(root_warning.locator(".badge")).to_have_text("warning")
    expect(root_warning.locator(".path")).to_have_text("(scan root)")
    expect(root_warning.locator(".message")).to_have_text(finding["message"])
    expect(root_warning).to_be_visible()
    if keyboard:
        detail = page.locator("#warning-findings")
        summary = detail.locator("summary")
        summary.focus()
        page.keyboard.press("Space")
        assert not detail.evaluate("el => el.open")
        assert_focus(summary, appearance)
        expect(root_warning).to_be_hidden()
        page.keyboard.press("Enter")
        assert detail.evaluate("el => el.open")
        expect(root_warning).to_be_visible()
        assert_text_contrast(page)


def appearance_cases(base):
    # Reuse validated actual CLI fixtures, covering all four status types
    # plus a mixed report's format badge and a long inventory's controls.
    cases = [c for c in fixtures(base)
             if c[0] in ("clean", "problems", "partial", "mixed-problems")
             or c[0] == "empty" and not c[1]]
    root = base / "appearance-long"
    for i in range(22):
        put(root, f"map/texture-{i:02}.png", png(3, 5))
    put(root, "ui/he\u200bro.png", png(8, 4))
    put(root, "photo.jpg", (JPEG_FIXTURES / "orientation-6.jpg").read_bytes())
    cases.append(("appearance-long", ["--jpeg"], 0, "PASS · no findings (exit 0)"))
    # The #12 completed-empty root warning is advisory (exit 1), while an
    # incomplete scan with zero observed records is not evidence of emptiness.
    broken = base / "required-broken"
    put(broken, "bad.png", b"not a PNG")
    put(broken, "bad.jpg", b"not a JPEG")
    cutoff = base / "required-cutoff"
    put(cutoff, "a.txt", b"one")
    put(cutoff, "b.txt", b"two")
    cases.extend([
        ("empty", ["--require-assets"], 1, "FINDINGS · review required (exit 1)"),
        ("required-broken", ["--jpeg", "--require-assets"], 1, "FINDINGS · review required (exit 1)"),
        ("required-cutoff", ["--jpeg", "--max-entries", "1", "--require-assets"], 2,
         "INCOMPLETE · scan could not finish (exit 2)"),
        ("partial", ["--max-entries", "2", "--require-assets"], 2, "INCOMPLETE · scan could not finish (exit 2)"),
        ("appearance-long", ["--jpeg", "--require-assets", "--max-image-pixels", "1048576"], 0,
         "PASS · no findings (exit 0)"),
    ])
    assert len(cases) == 11, cases
    return cases


def main():
    root = Path(__file__).resolve().parents[1]
    target = Path(os.environ.get("CARGO_TARGET_DIR", root / "target"))
    cli = target / "release" / ("toris-asset-doctor.exe" if os.name == "nt" else "toris-asset-doctor")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", nargs="?", type=Path, default=cli)
    parser.add_argument("--chromium-executable", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    browser_options = ({"executable_path": str(args.chromium_executable.resolve())}
                       if args.chromium_executable else {})
    comparisons = 0
    lowest = 100
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        browser = pw.chromium.launch(**browser_options)
        cases = appearance_cases(base)
        for index, (name, flags, code, status) in enumerate(cases):
            tree = base / name
            before = snapshot(tree)
            command = ["scan", name, *flags]
            json_bytes = run(binary, base, command + ["--json"], code)
            report = json.loads(json_bytes)
            if name == "required-broken":
                assert {x["code"] for x in report["issues"]} == {
                    "ASSET_INVENTORY_EMPTY", "PNG_HEADER_INVALID", "JPEG_HEADER_INVALID"}
            if name == "required-cutoff":
                assert not report["complete"] and not report["assets"]
            if name == "partial" and "--require-assets" in flags:
                assert not report["complete"] and report["assets"]
            html = run(binary, base, command + ["--html"], code)
            assert html == run(binary, base, command + ["--html"], code)
            start = html.index(b"@media screen and (prefers-color-scheme:dark){")
            end = html.index(b"</style>", start)
            assert html[end - 2:end] == b"}\n"
            if baseline:
                assert html[:start] + html[end:] == run(baseline, base, command + ["--html"], code)
                assert json_bytes == run(baseline, base, command + ["--json"], code)
                assert run(binary, base, command, code) == run(baseline, base, command, code)
            output = base / f"appearance-{index}.html"
            output.write_bytes(html)
            legacy = base / f"appearance-{index}-old.html"
            if baseline:
                legacy.write_bytes(run(baseline, base, command + ["--html"], code))
            url = output.as_uri()
            for width in (320, 1280):
                for appearance in ("light", "dark"):
                    viewport = {"width": width, "height": 850}
                    page = browser.new_page(viewport=viewport, device_scale_factor=1,
                                            color_scheme=appearance)
                    requests, errors = [], []
                    page.on("request", lambda req: requests.append(req.url))
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    page.goto(url)
                    expect(page.locator("#scan-status")).to_have_text(status)
                    expect(page.locator("#inventory tbody tr")).to_have_count(len(report["assets"]))
                    assert_palette(page, appearance)
                    assert_required_inventory(page, report, flags, appearance)
                    weakest = assert_text_contrast(page)
                    if appearance == "dark":
                        lowest = min(lowest, weakest)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    if baseline and appearance == "light":
                        old_page = browser.new_page(viewport=viewport, device_scale_factor=1,
                                                    color_scheme="light")
                        old_page.goto(legacy.as_uri())
                        assert page.screenshot() == old_page.screenshot(), (name, width, "light")
                        comparisons += 1
                        page.emulate_media(media="print", color_scheme="dark")
                        old_page.emulate_media(media="print", color_scheme="dark")
                        assert page.screenshot() == old_page.screenshot(), (name, width, "print")
                        comparisons += 1
                        page.emulate_media(media="screen", color_scheme="light")
                        old_page.close()
                    keyboard_and_hover(page, url, appearance)
                    assert_required_inventory(page, report, flags, appearance, keyboard=True)
                    # A live preference switch needs no navigation, network or
                    # rescan; print never inherits the dark screen palette.
                    opposite = "dark" if appearance == "light" else "light"
                    page.emulate_media(media="screen", color_scheme=opposite)
                    assert_palette(page, opposite)
                    assert_text_contrast(page)
                    page.emulate_media(media="print", color_scheme="dark")
                    assert_palette(page, "light")
                    assert_required_inventory(page, report, flags, "light")
                    page.emulate_media(media="screen", color_scheme=appearance)
                    assert_palette(page, appearance)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(req == url for req in requests), requests
                    assert not errors, errors
                    assert snapshot(tree) == before, "source tree changed"
                    page.close()
        print(f"PASS: Chromium {browser.version} {len(cases)} actual reports × 2 viewports × "
              f"2 appearances; dark minimum text ratio {lowest:.2f}:1, keyboard/hover, "
              f"preference switch, light print, no requests/writes; {comparisons} baseline pixel comparisons")
        browser.close()


if __name__ == "__main__":
    main()
