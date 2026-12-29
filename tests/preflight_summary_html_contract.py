"""Stdlib contract for the actual optional project preflight HTML report."""
import copy
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
from preflight_verify import SOURCE, invoke, png, preflight, snapshot, wire
from summarize_preflight import inventory, issue, model, write_project

FORMAT_LABELS = {"png": "PNG", "jpeg": "JPEG", "webp": "WebP"}
STATUS = {0: "Complete: no findings (exit 0)", 1: "Complete: findings (exit 1)",
          2: "Incomplete: observed subset only (exit 2)"}


def put(root, path, raw):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(raw)


def helpers_copy(base):
    directory = base / "helpers"
    directory.mkdir()
    for file in ("compare_inventory.py", "compare_preflight.py", "verify_inventory.py",
                 "verify_preflight.py", "freeze_requirements.py", "verify_overlay.py",
                 "summarize_preflight.py"):
        shutil.copyfile(SOURCE / "examples/ci" / file, directory / file)
    return directory / "summarize_preflight.py"


def cases(base):
    """Actual scanner reports plus explicit synthetic metadata boundary cases."""
    art, empty = base / "PRIVATE_ROOT_LABEL", base / "optional"
    art.mkdir()
    empty.mkdir()
    put(art, "PRIVATE_ASSET_LABEL.png", png(16, 16, 33))
    put(art, "z/deep/PRIVATE_LATE.png", png(32, 16, 44))
    put(art, "photo.jpg", (SOURCE / "tests/fixtures/jpeg/orientation-6.jpg").read_bytes())
    put(art, "atlas.webp", (SOURCE / "tests/fixtures/webp/aligned.webp").read_bytes())
    jobs = [{"id": name, "root": str(art), "options": flags}
            for name, flags in (("App", []), ("JPEG", ["--jpeg"]), ("WebP", ["--webp"]),
                                ("Mixed", ["--jpeg", "--webp"]))]
    jobs.append({"id": "Optional", "root": str(empty), "require_assets": False,
                 "options": ["--jpeg", "--webp"]})
    dirty = [{**j, "options": [*j["options"], "--max-file-bytes", "1"]}
             if j["id"] == "Mixed" else j for j in jobs]
    partial = [{**j, "options": [*j["options"], "--max-depth", "1", "--max-file-bytes", "1"]}
               if j["id"] == "App" else j for j in dirty]
    zero = [{**jobs[0], "options": ["--max-entries", "1"]}]
    accepted = []
    stamp = snapshot(art)
    for label, rows, code in (("clean", jobs, 0), ("findings", dirty, 1),
                              ("partial", partial, 2), ("zero", zero, 2)):
        path = base / label
        preflight(base, rows, base/f"manifest-{label}.json", path, code)
        accepted.append((label, path, code))
    rejected = []
    for label, rows, code in (("fatal", [jobs[0], {"id":"Fatal", "root":str(base/"missing")}], 2),
                              ("nonjson", [jobs[0], {**jobs[1], "report_format":"summary"}], 0)):
        path = base / label
        preflight(base, rows, base/f"manifest-{label}.json", path, code)
        rejected.append(path)
    assert snapshot(art) == stamp
    fatal = json.loads((rejected[0]/"root-Fatal.json").read_bytes())
    assert fatal["issues"][0]["code"] == "SCAN_FAILED"
    # No source artwork is needed once the trusted reports exist.
    shutil.rmtree(art)
    shutil.rmtree(empty)

    # Widened exact metadata only: not actual giant image content.
    edge = (1 << 31)-1
    records = [{"path":f"PRIVATE_WIDE_{i}.png", "width":edge, "height":edge,
                "bytes":(1<<64)-1} for i in range(5)]
    wide = base / "wide"
    write_project(wide, [("Wide", inventory(assets=records)),
                         ("Observed", inventory(False, records, [issue("SCAN_DEPTH_LIMIT", "error")]))])
    assert model(wide)["observed"]["encoded_pixels"] > (1<<64)
    accepted.append(("wide", wide, 2))

    many = base / "many"
    long_code = "A" + "LONG_CODE_" * 6 + "XYZ"
    assert len(long_code) == 64
    write_project(many, [(f"Root_{i:02d}-" + "R"*56,
                          inventory(issues=[issue(long_code),
                                            issue(f"CODE_{i:02d}")]))
                         for i in range(64)])
    accepted.append(("many", many, 1))

    malformed = base/"bad-index"
    shutil.copytree(accepted[0][1], malformed)
    index = malformed/"results.json"
    data = json.loads(index.read_bytes())
    data["roots"][-1]["json_matches_status"] = False
    index.write_bytes(wire(data))
    rejected.append(malformed)
    return accepted, rejected


class Node:
    def __init__(self, tag="", attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def all(self, tag=None, cls=None):
        result = []
        for child in self.children:
            if isinstance(child, Node):
                if ((tag is None or child.tag==tag)
                        and (cls is None or cls in child.attrs.get("class", "").split())):
                    result.append(child)
                result.extend(child.all(tag, cls))
        return result

    def text(self):
        return "".join(c.text() if isinstance(c, Node) else c for c in self.children)


class Document(HTMLParser):
    VOID = {"meta", "col", "br", "hr", "img", "input", "link"}

    def __init__(self, raw):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]
        self.feed(raw.decode("utf-8", "strict"))
        self.close()
        assert self.stack == [self.root]

    def handle_starttag(self, tag, attrs):
        child = Node(tag, attrs)
        self.stack[-1].children.append(child)
        if tag not in self.VOID:
            self.stack.append(child)

    def handle_endtag(self, tag):
        assert self.stack[-1].tag == tag, (tag, self.stack[-1].tag)
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def one(rows):
    assert len(rows) == 1, len(rows)
    return rows[0]


def by_id(tree, name):
    return one([n for n in tree.all() if n.attrs.get("id") == name])


def metrics(node):
    return {n.attrs["data-metric"]: one(n.all("dd")).text()
            for n in node.all("div") if "data-metric" in n.attrs}


def expected_metrics(row, extra):
    return {key:str(value) for key,value in {**row["observed"], **extra}.items()}


def table_rows(table):
    body = one(table.all("tbody"))
    return [[cell.text() for cell in row.children if isinstance(cell, Node)]
            for row in body.all("tr")]


def assert_breakdown(tree, prefix, row):
    formats = one([table for table in tree.all("table")
                   if table.attrs.get("aria-labelledby") == prefix+"-formats-title"])
    assert table_rows(formats) == [[FORMAT_LABELS[f["format"]], str(f["asset_count"]),
                                    str(f["file_bytes"]), str(f["encoded_pixels"])]
                                   for f in row["observed_formats"]]
    groups = row["finding_counts"]["by_code"]
    tables = [t for t in tree.all("table") if t.attrs.get("aria-labelledby")==prefix+"-findings-title"]
    if groups:
        assert table_rows(one(tables)) == [[g["severity"], g["code"], str(g["count"])] for g in groups]
    else:
        assert not tables


def assert_html(raw, expected):
    assert raw.startswith(b"<!doctype html>") and raw.endswith(b"</html>\n")
    assert b"PRIVATE_" not in raw and b"synthetic size control" not in raw
    document = Document(raw).root
    nodes = document.all()
    forbidden = {"script","iframe","img","video","audio","svg","object","embed","link","form","input"}
    assert not any(n.tag in forbidden for n in nodes)
    assert not any(key.startswith("on") or key in ("src","srcset","action") for n in nodes for key in n.attrs)
    ids = [n.attrs["id"] for n in nodes if "id" in n.attrs]
    assert len(ids) == len(set(ids))
    for ref in document.all("a"):
        assert ref.attrs["href"].startswith("#") and ref.attrs["href"][1:] in ids
    assert "default-src 'none'" in one([n for n in document.all("meta")
            if n.attrs.get("http-equiv")=="Content-Security-Policy"]).attrs["content"]
    assert not any("@import" in n.text() or "url(" in n.text() for n in document.all("style"))
    assert one(document.all("h1")).text()=="Project asset preflight"
    assert by_id(document,"overall-details-title").attrs["tabindex"]=="-1"
    assert one([a for a in document.all("a") if a.attrs["href"]=="#overall-details-title"]).text()==(
        "See overall format and finding breakdown")
    assert by_id(document, "preflight-status").text() == STATUS[expected["preflight_exit_code"]]
    assert ("observed subset only" in by_id(document, "observation-scope").text()) == (not expected["complete"])
    counts=expected["finding_counts"]
    assert metrics(by_id(document,"overall-metrics"))==expected_metrics(expected,{
        "error_count":counts["error_count"],"warning_count":counts["warning_count"],
        "complete_root_count":expected["complete_root_count"],"root_count":expected["root_count"],
    })
    assert_breakdown(document,"overall",expected)
    cards=document.all("a","root-card")
    panels=document.all("section","root-panel")
    assert len(cards)==len(panels)==len(expected["roots"])
    for i,(card,panel,row) in enumerate(zip(cards,panels,expected["roots"]),1):
        prefix=f"root-{i}"
        assert card.attrs["href"]=="#"+prefix+"-title"
        assert one(card.all(cls="root-label")).text()==row["id"]
        assert one(card.all(cls="status")).text()==STATUS[row["scanner_exit_code"]]
        head=by_id(panel,prefix+"-title")
        assert head.text()==row["id"] and head.attrs["tabindex"]=="-1"
        assert one(panel.all(cls="status")).text()==STATUS[row["scanner_exit_code"]]
        assert one(panel.all(cls="root-meta")).text()==(
            f'Source schema {row["source_schema_version"]} · Selected: '
            +", ".join(FORMAT_LABELS[f] for f in row["selected_formats"]))
        counts=row["finding_counts"]
        assert metrics(one(panel.all("dl","metric-grid")))==expected_metrics(row,{
            "entries_seen":row["entries_seen"],"error_count":counts["error_count"],
            "warning_count":counts["warning_count"],
        })
        assert_breakdown(panel,prefix,row)
        assert ("Observed subset only." in panel.text()) == (not row["complete"])
        assert one(panel.all("a")).attrs["href"]=="#root-overview-title"
    return len(panels)


def result(base, helper, reports, code, valid=True, mode=True, first=False):
    args = [sys.executable, helper]
    args += (["--html",reports] if first else [reports,"--html"]) if mode else [reports]
    before=snapshot(base)
    status,raw,err=invoke(args,base)
    assert status==code,(status,code,err)
    assert snapshot(base)==before
    if valid:
        assert raw and not err
    else:
        assert not raw and err.startswith(b"Cannot summarize preflight:"),err
    return raw,err


def reorder(path):
    idx=path/"results.json"
    data=json.loads(idx.read_bytes())
    data["roots"].reverse()
    for row in data["roots"]:
        leaf=path/row["report"]
        report=json.loads(leaf.read_bytes())
        report["assets"].reverse()
        report["issues"].reverse()
        leaf.write_bytes(wire(report))
        row["report_bytes"]=leaf.stat().st_size
        row["root"]="PRIVATE_ARCHIVED_ROOT_LABEL"
    idx.write_bytes(wire(data))


def main():
    with tempfile.TemporaryDirectory(prefix="asset-summary-html-contract-") as name:
        base=Path(name).resolve()
        helper=helpers_copy(base)
        accepted,rejected=cases(base)
        root_count=0
        for label,reports,code in accepted:
            expected=model(reports)
            raw,_=result(base,helper,reports,code)
            root_count+=assert_html(raw,expected)
            assert result(base,helper,reports,code,first=True)[0]==raw
            assert result(base,helper,reports,code,mode=False)[0]==wire(expected)
            reorder(reports)
            assert result(base,helper,reports,code)[0]==raw
            assert result(base,helper,reports,code,mode=False)[0]==wire(expected)
        for reports in rejected:
            html=result(base,helper,reports,2,False)
            assert html==result(base,helper,reports,2,False,mode=False)
        # Large source code groups, not actual artwork. Prove the optional
        # HTML's own 8 MiB output-size limit rejects atomically.
        oversized=base/"large-output"
        codes=[issue(f"Z{i:04d}"+"X"*59) for i in range(1500)]
        write_project(oversized,[(f"Root{i:02d}",inventory(issues=codes)) for i in range(64)])
        _,err=result(base,helper,oversized,2,False)
        assert b"preflight summary exceeds 8 MiB" in err
        assert not list(base.rglob("__pycache__"))
        print(f"PASS: {len(accepted)} HTML states, {root_count} exact root panels; real 0/1/2 and zero-observed, "
              "widened numbers, 64 roots/long codes, JSON parity, archived/reordered byte equality, "
              f"{len(rejected)} exact atomic input refusals and HTML output cap; no private labels/resources/writes")


if __name__=="__main__":
    main()
