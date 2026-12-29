"""Actual offline HTML for optional aligned uniform-grid capacity, not frame detection."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import struct
import zlib
from playwright.sync_api import expect, sync_playwright
from html_appearance import assert_palette, keyboard_and_hover
from html_finding_codes import assert_breakdown, assert_code_navigation, assert_detail_rows, assert_details_visible
from html_format_summary import assert_totals
from html_policy_settings import DEFAULTS, assert_settings
from html_report import assert_rankings, put, run, snapshot

FLAG = "--max-grid-cells"
CODE = "ASSET_GRID_CELL_COUNT_LARGE"
CELL = "8x4"


def sprite_grid(w, h, cell_w=8, cell_h=4):
    # Original synthetic colored-cell PNG; every small sheet is genuinely
    # decodable, though scanner intentionally checks encoded metadata only.
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    data = bytearray()
    for y in range(h):
        data.append(0)
        for x in range(w):
            c = x // cell_w + 13 * (y // cell_h)
            data.extend(((c * 29) % 256, (c * 47) % 256, (c * 83) % 256, 255))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", w,h,8,6,0,0,0))
            + chunk(b"IDAT", zlib.compress(data)) + chunk(b"IEND", b""))


def cases(base):
    fixtures = Path(__file__).resolve().parent / "fixtures"
    put(base, "equal/sheet.png", sprite_grid(16,16))
    put(base, "over/sheet.png", sprite_grid(32,16))
    put(base, "mixed/a/sheet.png", sprite_grid(32,16))
    put(base, "mixed/b/sheet.png", sprite_grid(16,16))
    put(base, "mixed/c/photo.jpg", (fixtures / "jpeg/orientation-6.jpg").read_bytes())
    put(base, "mixed/d/atlas.webp", (fixtures / "webp/aligned.webp").read_bytes())
    put(base, "mixed/e/unaligned.jpg", (fixtures / "jpeg/baseline-exif.jpg").read_bytes())
    put(base, "misaligned/sheet.png", sprite_grid(17,16))
    put(base, "partial/a-over.png", sprite_grid(32,16))
    put(base, "partial/z/deep/late.png", sprite_grid(16,16))
    for i in range(10):
        put(base, f"rank/folder-{i}/sheet.png", sprite_grid(32+8*i,16))
    (base / "empty").mkdir()
    return [
        ("over", [], 0, None),
        ("over", ["--dimension-multiple",CELL],0,{"--dimension-multiple":CELL}),
        ("equal", ["--dimension-multiple",CELL,FLAG,"8"],0,{"--dimension-multiple":CELL,FLAG:"8"}),
        ("over", [FLAG,"8","--dimension-multiple",CELL],1,{"--dimension-multiple":CELL,FLAG:"8"}),
        ("mixed", ["--jpeg","--webp","--dimension-multiple",CELL,FLAG,"8","--require-unique-filenames"],1,
         {"--dimension-multiple":CELL,FLAG:"8","--require-unique-filenames":"Enabled"}),
        ("misaligned", ["--dimension-multiple",CELL,FLAG,"8"],1,{"--dimension-multiple":CELL,FLAG:"8"}),
        ("partial", ["--max-depth","1","--dimension-multiple",CELL,FLAG,"8"],2,{"--max-depth":"1","--dimension-multiple":CELL,FLAG:"8"}),
        ("empty", ["--dimension-multiple",CELL,FLAG,"1"],0,{"--dimension-multiple":CELL,FLAG:"1"}),
        ("missing", ["--dimension-multiple",CELL,FLAG,"8"],2,{"--dimension-multiple":CELL,FLAG:"8"}),
        ("equal", ["--dimension-multiple","1x1",FLAG,"18446744073709551615"],0,{"--dimension-multiple":"1x1",FLAG:"18446744073709551615"}),
        ("rank", ["--dimension-multiple",CELL,FLAG,"8"],1,{"--dimension-multiple":CELL,FLAG:"8"}),
        ("mixed", ["--jpeg","--webp","--dimension-multiple",CELL,FLAG,"8","--max-relative-path-bytes","8","--require-unique-filenames"],1,
         {"--dimension-multiple":CELL,FLAG:"8","--max-relative-path-bytes":"8","--require-unique-filenames":"Enabled"}),
        ("partial", ["--max-depth","1","--dimension-multiple",CELL,FLAG,"8","--max-relative-path-bytes","8"],2,
         {"--max-depth":"1","--dimension-multiple":CELL,FLAG:"8","--max-relative-path-bytes":"8"}),
    ]


def main():
    source=Path(__file__).resolve().parents[1]
    target=Path(os.environ.get("CARGO_TARGET_DIR",source/"target"))
    binary=target/"release"/("toris-asset-doctor.exe" if os.name=="nt" else "toris-asset-doctor")
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",nargs="?",type=Path,default=binary)
    parser.add_argument("--baseline",type=Path)
    parser.add_argument("--chromium-executable",type=Path)
    args=parser.parse_args()
    binary=args.binary.resolve();baseline=args.baseline.resolve() if args.baseline else binary
    options={"executable_path":str(args.chromium_executable.resolve())} if args.chromium_executable else {}
    views=findings=jumps=exact=0;contrast=float("inf")
    with tempfile.TemporaryDirectory(prefix="asset-grid-capacity-html-") as tmp,sync_playwright() as pw:
        base=Path(tmp).resolve();selected=cases(base);browser=pw.chromium.launch(**options)
        for index,(name,flags,code,changed) in enumerate(selected):
            tree=base/name;before=snapshot(tree)
            report=json.loads(run(binary,base,["scan",name,*flags,"--json"],code))
            enabled=FLAG in flags
            expected={}
            previous=flags.copy()
            if enabled:
                maximum=int(flags[flags.index(FLAG)+1])
                w,h=map(int,flags[flags.index("--dimension-multiple")+1].split("x"))
                for a in report["assets"]:
                    if a["width"]%w==0 and a["height"]%h==0:
                        slots=(a["width"]//w)*(a["height"]//h)
                        if slots>maximum:expected[a["path"]]=slots
                off=previous.index(FLAG);del previous[off:off+2]
            actual=[i for i in report["issues"] if i["code"]==CODE]
            assert [i["path"] for i in actual]==sorted(expected)
            for i in actual:
                assert i["severity"]=="warning" and f"{expected[i['path']]} potential grid slots" in i["message"]
            if "--max-relative-path-bytes" in flags:
                maximum_key=int(flags[flags.index("--max-relative-path-bytes")+1])
                keys=[i["path"] for i in report["issues"] if i["code"]=="ASSET_RELATIVE_PATH_BYTES_LARGE"]
                assert keys==sorted(a["path"] for a in report["assets"] if len(a["path"].encode("utf-8"))>maximum_key)
            prior_code=2 if not report["complete"] else int(any(i["code"]!=CODE for i in report["issues"]))
            prior_json=json.loads(run(baseline,base,["scan",name,*previous,"--json"],prior_code))
            assert {**report,"issues":[i for i in report["issues"] if i["code"]!=CODE]}==prior_json
            html=run(binary,base,["scan",name,*flags,"--html"],code)
            assert html==run(binary,base,["scan",name,*flags,"--html"],code)
            prior_html=run(baseline,base,["scan",name,*previous,"--html"],prior_code)
            if not enabled:assert html==prior_html
            for marker,end in ((b'<section class="format-summary"',b"</section>"),(b'<details class="rank-details">',b"</details>"),(b'<details class="inventory-details" open>',b"</details>")):
                if marker in html:
                    assert html.split(marker,1)[1].split(end,1)[0]==prior_html.split(marker,1)[1].split(end,1)[0]
            exact+=1
            settings=list({**DEFAULTS,**changed}.items()) if changed is not None else None
            output=base/f"grid-report-{index}.html";output.write_bytes(html);url=output.as_uri()
            for width in (320,1280):
                for theme in ("light","dark"):
                    page=browser.new_page(viewport={"width":width,"height":850},color_scheme=theme,device_scale_factor=1,has_touch=width==320)
                    requests=[];errors=[]
                    page.on("request",lambda r:requests.append(r.url));page.on("pageerror",lambda e:errors.append(str(e)))
                    page.goto(url);assert_palette(page,theme)
                    low,_=assert_settings(page,settings,report)
                    if low is not None:contrast=min(contrast,low)
                    hint=" ".join(page.locator("#policy-settings-hint").all_text_contents())
                    assert ("potential uniform-grid slots in aligned encoded images, not actual frames" in hint)==enabled
                    assert ("Only observed aligned records are reviewed" in hint)==(enabled and not report["complete"])
                    assert ("Relative asset-key bytes count raw UTF-8 relative paths" in hint)==("--max-relative-path-bytes" in flags)
                    assert ("Only observed paths are reviewed" in hint)==("--max-relative-path-bytes" in flags and not report["complete"])
                    assert_detail_rows(page,report);assert_totals(page,report);assert_rankings(page,report);assert_breakdown(page,report)
                    keyboard_and_hover(page,url,theme)
                    jumps+=assert_code_navigation(page,report,url,theme)
                    assert_details_visible(page,report)
                    page.emulate_media(media="print",color_scheme="dark");assert_palette(page,"light")
                    low,_=assert_settings(page,settings,report)
                    if low is not None:contrast=min(contrast,low)
                    assert_details_visible(page,report)
                    expect(page.locator("script, img, svg, iframe, object, embed, link")).to_have_count(0)
                    assert all(r==url for r in requests) and not errors and snapshot(tree)==before
                    findings+=len(actual);views+=1;page.close()
        print(f"PASS: Chromium {browser.version}; {len(selected)} states, {views} screen+print, {findings} exact grid findings, {jumps} native jumps, {exact} baseline region matches, min contrast {contrast:.3f}, no requests/writes")
        browser.close()


if __name__=="__main__":
    main()
