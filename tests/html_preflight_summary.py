"""Actual offline Chromium overview: exact DOM, native jumps, themes and print."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

sys.dont_write_bytecode = True
from html_appearance import CONTRAST_JS, PALETTES, rgb
from preflight_summary_html_contract import (cases, helpers_copy, result, assert_html,
                                               STATUS, FORMAT_LABELS)
from preflight_verify import snapshot
from summarize_preflight import model


def exact_metrics(region, row, extra):
    expected = {**row["observed"], **extra}
    tiles = region.locator(".metric-grid > div")
    assert tiles.count() == len(expected)
    values = {tile.get_attribute("data-metric"):tile.locator("dd").text_content()
              for tile in tiles.all()}
    assert values == {k:str(v) for k,v in expected.items()}
    assert all(tile.locator("dt").is_visible() and tile.locator("dd").is_visible()
               for tile in tiles.all())


def exact_tables(page, prefix, row):
    formats = page.locator(f'table[aria-labelledby="{prefix}-formats-title"]')
    expect(formats).to_have_count(1)
    values = [r.locator("th,td").all_text_contents() for r in formats.locator("tbody tr").all()]
    expected = [[FORMAT_LABELS[f["format"]], str(f["asset_count"]), str(f["file_bytes"]),
                 str(f["encoded_pixels"])] for f in row["observed_formats"]]
    assert values==expected
    findings = page.locator(f'table[aria-labelledby="{prefix}-findings-title"]')
    groups = row["finding_counts"]["by_code"]
    expect(findings).to_have_count(int(bool(groups)))
    if groups:
        values = [r.locator("th,td").all_text_contents() for r in findings.locator("tbody tr").all()]
        assert values==[[g["severity"],g["code"],str(g["count"])] for g in groups]
    return len(expected), len(groups)


def colors(page, theme):
    palette=PALETTES[theme]
    assert page.locator("html").evaluate("el => getComputedStyle(el).colorScheme")==theme
    assert page.locator("body").evaluate("el => getComputedStyle(el).backgroundColor")==rgb(palette["bg"])
    assert page.locator(".hero").evaluate("el => getComputedStyle(el).backgroundColor")==rgb(palette["surface"])
    for css, ink, backdrop in (("pass","pass_ink","pass_bg"),("warning","warn","warn_bg"),
                               ("error","bad","bad_bg")):
        for badge in page.locator(".status."+css).all():
            assert badge.evaluate("el => getComputedStyle(el).color")==rgb(palette[ink])
            assert badge.evaluate("el => getComputedStyle(el).backgroundColor")==rgb(palette[backdrop])
    ratios=page.evaluate(CONTRAST_JS,
                         "h1,h2,h3,p,dt,dd,th,td,a,.status,.severity,.root-label,.card-detail,code")
    assert ratios and min(n for _,n in ratios)>=4.5, min(ratios,key=lambda x:x[1])
    return min(n for _,n in ratios),len(ratios)


def layout(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    overflow=page.evaluate("""() => [...document.querySelectorAll(
      'th,td,.metric-grid > div,.root-card,.root-label,.status,h2,h3,.root-meta')]
      .filter(el=>el.getClientRects().length && el.scrollWidth>el.clientWidth+1)
      .map(el=>[el.className,el.textContent.slice(0,80),el.scrollWidth,el.clientWidth])""")
    assert not overflow,overflow[:5]


def expected_dom(page, data, printed=False):
    expect(page.get_by_role("heading", name="Project asset preflight", level=1)).to_have_count(1)
    assert page.locator("#preflight-status").text_content()==STATUS[data["preflight_exit_code"]]
    assert ("observed subset only" in page.locator("#observation-scope").text_content())==(not data["complete"])
    counts=data["finding_counts"]
    exact_metrics(page.locator(".hero"),data,{"error_count":counts["error_count"],
                  "warning_count":counts["warning_count"],"complete_root_count":data["complete_root_count"],
                  "root_count":data["root_count"]})
    formats,findings=exact_tables(page,"overall",data)
    expect(page.locator('a[href="#overall-details-title"]')).to_have_count(1)
    assert page.locator('a[href="#overall-details-title"]').is_visible()!=printed
    nav=page.get_by_role("navigation",name="Root overview")
    expect(nav.get_by_role("link")).to_have_count(len(data["roots"]))
    panels=page.locator(".root-panel")
    expect(panels).to_have_count(len(data["roots"]))
    for i,(panel,row) in enumerate(zip(panels.all(),data["roots"]),1):
        prefix=f"root-{i}"
        heading=panel.locator(f"#{prefix}-title")
        expect(heading).to_have_text(row["id"])
        assert heading.is_visible()
        assert panel.locator(".status").text_content()==STATUS[row["scanner_exit_code"]]
        assert nav.locator(f'a[href="#{prefix}-title"] .root-label').text_content()==row["id"]
        counts=row["finding_counts"]
        exact_metrics(panel,row,{"entries_seen":row["entries_seen"],"error_count":counts["error_count"],
                                 "warning_count":counts["warning_count"]})
        f,g=exact_tables(page,prefix,row);formats+=f;findings+=g
        assert ("Observed subset only." in panel.text_content())==(not row["complete"])
        expect(panel.locator(".section-return a")).to_have_count(1)
        expect(panel.get_by_role("link", name="Back to root overview")).to_have_count(int(not printed))
        assert panel.locator(".section-return a").is_visible()!=printed
    expect(page.locator("script,img,iframe,svg,object,embed,link,form")).to_have_count(0)
    layout(page)
    return formats,findings


def keyboard_jumps(page,url,data):
    count=len(data["roots"])
    page.goto(url)
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.getAttribute('href')")=="#overall-details-title"
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id")=="overall-details-title"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.getAttribute('href')")=="#root-overview-title"
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id")=="root-overview-title"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.getAttribute('href')")=="#root-1-title"
    steps=2
    for index in sorted({0,count-1}):
        page.goto(url)
        for _ in range(index+2):
            page.keyboard.press("Tab")
        expected=f"#root-{index+1}-title"
        assert page.evaluate("document.activeElement.getAttribute('href')")==expected
        page.keyboard.press("Enter")
        assert page.evaluate("location.hash")==expected
        assert page.evaluate("document.activeElement.id")==expected[1:]
        assert page.evaluate("getComputedStyle(document.activeElement).outlineStyle")=="solid"
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.getAttribute('href')")=="#root-overview-title"
        page.keyboard.press("Enter")
        assert page.evaluate("location.hash")=="#root-overview-title"
        assert page.evaluate("document.activeElement.id")=="root-overview-title"
        page.keyboard.press("Tab")
        assert page.evaluate("document.activeElement.getAttribute('href')")=="#root-1-title"
        steps+=2
    return steps


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--chromium-executable",type=Path)
    p.add_argument("--artifacts-dir",type=Path,help="optional fresh local QA screenshot/PDF directory")
    args=p.parse_args()
    options={"executable_path":str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    artifacts=args.artifacts_dir.resolve() if args.artifacts_dir else None
    if artifacts:
        artifacts.mkdir()
    views=prints=jumps=format_rows=finding_rows=ratios=pdfs=0
    minimum=float("inf")
    with tempfile.TemporaryDirectory(prefix="asset-summary-html-browser-") as name,sync_playwright() as pw:
        base=Path(name).resolve()
        helper=helpers_copy(base)
        accepted,rejected=cases(base)
        browser=pw.chromium.launch(**options)
        for label,reports,code in accepted:
            data=model(reports)
            raw,_=result(base,helper,reports,code)
            assert_html(raw,data)
            file=base/f"summary-{label}.html";file.write_bytes(raw);url=file.as_uri()
            before=snapshot(base)
            for width in (320,1280):
                for theme in ("light","dark"):
                    page=browser.new_page(viewport={"width":width,"height":850},
                                          color_scheme=theme,device_scale_factor=1,
                                          has_touch=width==320)
                    requests=[];errors=[]
                    page.on("request",lambda r:requests.append(r.url))
                    page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(url)
                    a,b=expected_dom(page,data);format_rows+=a;finding_rows+=b
                    low,n=colors(page,theme);minimum=min(minimum,low);ratios+=n
                    if artifacts and label in ("clean","partial","wide") and (
                        (width,theme)==(1280,"light") or (width,theme)==(320,"dark")):
                        page.screenshot(path=str(artifacts/f"{label}-{width}-{theme}.png"))
                    jumps+=keyboard_jumps(page,url,data)
                    page.goto(url)
                    page.emulate_media(media="print",color_scheme="dark")
                    a,b=expected_dom(page,data,printed=True);format_rows+=a;finding_rows+=b
                    low,n=colors(page,"light");minimum=min(minimum,low);ratios+=n
                    if width==1280 and theme=="light" and label in ("clean","partial","wide"):
                        pdf=page.pdf(format="A4",print_background=True)
                        assert pdf.startswith(b"%PDF-") and b"%%EOF" in pdf[-40:] and len(pdf)>1000
                        pdfs+=1
                        if artifacts:
                            (artifacts/f"{label}.pdf").write_bytes(pdf)
                    assert all(r==url for r in requests) and not errors and snapshot(base)==before
                    views+=1;prints+=1;page.close()
        print(f"PASS: Chromium {browser.version}; {len(accepted)} states; {views} screens + {prints} print; "
              f"{jumps} native anchor operations, {format_rows} exact format rows, {finding_rows} exact finding rows, "
              f"{ratios} rendered contrast checks (min {minimum:.3f}), {pdfs} A4 PDFs, no requests/writes")
        browser.close()


if __name__=="__main__":
    main()
