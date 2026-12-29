"""Actual multi-root metadata/finding summaries, including validated partial runs."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from collections import Counter
from preflight_verify import SOURCE, invoke, png, preflight, snapshot, wire

FORMATS = ("png", "jpeg", "webp")
METRICS = ("asset_count", "file_bytes", "encoded_pixels")


def put(root, name, payload):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def check(base, helper, reports, status, valid, diagnostic=None):
    before = snapshot(base)
    code, raw, err = invoke([sys.executable, helper, reports], base / "caller")
    assert code == status, (reports.name, code, err)
    assert snapshot(base) == before, "summary modified source data or adjacent helpers"
    if valid:
        assert raw and not err and raw.endswith(b"\n") and b"\r" not in raw
        assert len(raw) <= 8*1024*1024
    else:
        assert not raw and err.startswith(b"Cannot summarize preflight:"), err
        if diagnostic is not None:
            assert diagnostic in err, err
    return raw


def formats(data):
    return ["png"] if data["schema_version"] == 1 else (
        ["png", "jpeg"] if data["schema_version"] == 3 else data["selected_formats"])


def metrics(records):
    return {"asset_count": len(records), "file_bytes": sum(a["bytes"] for a in records),
            "encoded_pixels": sum(a["width"]*a["height"] for a in records)}


def group_issues(issues):
    count = Counter((row["severity"], row["code"]) for row in issues)
    return {"error_count": sum(row["severity"] == "error" for row in issues),
            "warning_count": sum(row["severity"] == "warning" for row in issues),
            "by_code": [{"severity": severity, "code": code, "count": n}
                        for (severity, code), n in sorted(count.items())]}


def selected_totals(records, scope):
    return [{"format": name, **metrics([record for record in records
                                       if record.get("format", "png") == name])}
            for name in FORMATS if name in scope]


def model(reports):
    # Independent tally from actual scanner JSON: no helper import, read
    # the canonical fixture leaves and use list/Counter arithmetic.
    index = json.loads((reports / "results.json").read_bytes())
    rows, records, issues = [], [], []
    selected, incomplete = set(), []
    for row in sorted(index["roots"], key=lambda row: row["id"]):
        name = row["id"]
        data = json.loads((reports / f"root-{name}.json").read_bytes())
        scope = formats(data)
        selected.update(scope)
        records.extend(data["assets"])
        issues.extend(data["issues"])
        if not data["complete"]:
            incomplete.append(name)
        status = 2 if not data["complete"] else int(bool(data["issues"]))
        assert row["exit_code"] == row["scanner_exit_code"] == status and row["json_matches_status"]
        rows.append({"id": name, "scanner_exit_code": status, "complete": data["complete"],
                     "source_schema_version": data["schema_version"], "selected_formats": scope,
                     "entries_seen": data["entries_seen"], "observed": metrics(data["assets"]),
                     "observed_formats": selected_totals(data["assets"], scope),
                     "finding_counts": group_issues(data["issues"])})
    return {"preflight_summary_schema_version": 1, "preflight_exit_code": index["exit_code"],
            "complete": not incomplete, "root_count": len(rows),
            "complete_root_count": len(rows)-len(incomplete), "incomplete_root_ids": incomplete,
            "observed": metrics(records), "observed_formats": selected_totals(records, selected),
            "finding_counts": group_issues(issues), "roots": rows}


def old_refusals(base, helpers, clean, partial):
    req = base / "requirements.json"
    draft = invoke([sys.executable, helpers / "freeze_requirements.py", "preflight", clean], base / "caller")
    # Clean fixture contains an optional empty root; generate valid named
    # requirements for one specific root from its actual report instead.
    assert draft[0] == 2 and not draft[1]
    required = invoke([sys.executable, helpers / "freeze_requirements.py", "inventory",
                       clean / "root-App.json"], base / "caller")
    assert required[0] == 0 and required[1]
    req.write_bytes(required[1])
    payload = json.loads(required[1])
    project = base / "project-req.json"
    project.write_bytes(wire({"schema_version": 1, "roots": [
        {"id": "App", "selected_formats": payload["selected_formats"],
         "required_assets": payload["required_assets"]}]}))
    calls = [
        ("compare_inventory.py", clean / "root-App.json", partial / "root-App.json"),
        ("verify_inventory.py", partial / "root-App.json", req),
        ("compare_preflight.py", clean, partial),
        ("verify_preflight.py", partial, project),
        ("verify_overlay.py", partial, "--root", "Mixed", "--root", "WebP"),
        ("freeze_requirements.py", "inventory", partial / "root-App.json"),
        ("freeze_requirements.py", "preflight", partial),
    ]
    for file, *args in calls:
        before = snapshot(base)
        status, out, err = invoke([sys.executable, helpers / file, *args], base / "caller")
        assert status == 2 and not out and err and b"complete" in err, (file, err)
        assert snapshot(base) == before
    return len(calls)


def actual(base, helpers):
    helper = helpers / "summarize_preflight.py"
    project = base / "PRIVATE_ROOT_LABEL"
    art = project / "Artwork"
    optional = project / "Optional"
    art.mkdir(parents=True)
    optional.mkdir()
    put(art, "PRIVATE_ASSET_LABEL.png", png(16,16,33))
    put(art, "z/deep/PRIVATE_LATE_ASSET.png", png(32,16,51))
    put(art, "a-title.jpg", (SOURCE / "tests/fixtures/jpeg/orientation-6.jpg").read_bytes())
    put(art, "b-atlas.webp", (SOURCE / "tests/fixtures/webp/aligned.webp").read_bytes())
    scope = [("App", []), ("JPEG", ["--jpeg"]), ("WebP", ["--webp"]),
             ("Mixed", ["--jpeg", "--webp"])]
    jobs = [{"id": name, "root": str(art), "options": opts} for name, opts in scope]
    jobs.append({"id": "Optional", "root": str(optional), "require_assets": False,
                 "options": ["--jpeg", "--webp"]})
    clean, dirty, partial = [base / name for name in ("clean", "findings", "partial")]
    dirty_jobs = [{**job, "options": [*job["options"], "--max-file-bytes", "1"]}
                  if job["id"] == "Mixed" else job for job in jobs]
    partial_jobs = [{**job, "options": [*job["options"], "--max-depth", "1", "--max-file-bytes", "1"]}
                    if job["id"] in ("App", "JPEG") else job for job in dirty_jobs]
    stamp = snapshot(project)
    preflight(base, jobs, base / "clean-manifest.json", clean, 0)
    preflight(base, dirty_jobs, base / "findings-manifest.json", dirty, 1)
    preflight(base, partial_jobs, base / "partial-manifest.json", partial, 2)
    assert snapshot(project) == stamp
    saved = []
    for reports, code in ((clean,0), (dirty,1), (partial,2)):
        want = model(reports)
        raw = check(base, helper, reports, code, True)
        assert raw == wire(want)
        assert b"PRIVATE_ROOT_LABEL" not in raw and b"PRIVATE_ASSET_LABEL" not in raw
        assert b"PRIVATE_LATE_ASSET" not in raw and b'"path"' not in raw and b'"message"' not in raw
        saved.append((reports,code,raw))
        assert want["root_count"] == 5
        assert want["complete"] == (code != 2)
        assert next(r for r in want["roots"] if r["id"] == "Optional")["observed_formats"] == [
            {"format": fmt, "asset_count": 0, "file_bytes": 0, "encoded_pixels": 0} for fmt in FORMATS]
    mixed = json.loads(saved[2][2])
    assert mixed["incomplete_root_ids"] == ["App", "JPEG"]
    assert mixed["complete_root_count"] == 3 and mixed["finding_counts"]["warning_count"] > 0
    assert any(i["code"]=="SCAN_DEPTH_LIMIT" for i in mixed["finding_counts"]["by_code"])
    for name in mixed["incomplete_root_ids"]:
        row = next(r for r in mixed["roots"] if r["id"] == name)
        assert row["scanner_exit_code"] == 2 and row["observed"]["asset_count"] > 0

    # A genuine capped directory can produce zero observed records, yet
    # the scanner's explicit SCAN_ENTRY_LIMIT error makes the subset valid.
    zero=base/"zero-observed"
    preflight(base,[{**jobs[0], "options":["--max-entries","1"]}],
              base/"zero-manifest.json",zero,2)
    zero_raw=check(base,helper,zero,2,True)
    assert zero_raw==wire(model(zero))
    zero_doc=json.loads(zero_raw)
    assert not zero_doc["complete"] and zero_doc["observed"]["asset_count"]==0
    assert zero_doc["finding_counts"]["by_code"]==[{"severity":"error","code":"SCAN_ENTRY_LIMIT","count":1}]
    saved.append((zero,2,zero_raw))

    legacy = old_refusals(base, helpers, clean, partial)
    # Actual malformed/absent JSON output and non-JSON format must not be
    # presented as a valid observed summary, even though preflight returned 2.
    fatal = base / "fatal"
    preflight(base, [jobs[0], {"id": "Fatal", "root": str(base/"missing-root")}],
              base/"fatal-manifest.json", fatal, 2)
    fatal_report=json.loads((fatal/"root-Fatal.json").read_bytes())
    fatal_index=json.loads((fatal/"results.json").read_bytes())
    assert fatal_report["issues"][0]["code"]=="SCAN_FAILED" and not fatal_report["complete"]
    assert next(r for r in fatal_index["roots"] if r["id"]=="Fatal")["json_matches_status"] is True
    check(base, helper, fatal, 2, False, b"fatal scanner report")
    nonjson = base / "nonjson"
    preflight(base, [jobs[0], {**jobs[1], "report_format": "html"}],
              base/"nonjson-manifest.json", nonjson, 0)
    check(base, helper, nonjson, 2, False)
    # Reorder actual report records and index entries, and replace root
    # labels with nonexistent strings. Exact report leaf byte sizes updated.
    for reports, code, raw in saved:
        idx = reports/"results.json"
        data = json.loads(idx.read_bytes())
        data["roots"].reverse()
        for row in data["roots"]:
            f=reports/f"root-{row['id']}.json"
            doc=json.loads(f.read_bytes())
            doc["assets"].reverse()
            doc["issues"].reverse()
            f.write_bytes(wire(doc))
            row["report_bytes"]=f.stat().st_size
            row["root"]="PRIVATE_ARCHIVED_ROOT_LABEL"
        idx.write_bytes(wire(data))
        (reports/"unlisted.json").write_bytes(b"not a report")
        assert check(base,helper,reports,code,True)==raw
    shutil.rmtree(project)
    for reports, code, raw in saved:
        assert check(base,helper,reports,code,True)==raw
    return clean, legacy


def write_project(path, inventories):
    path.mkdir()
    rows = []
    for name, doc in inventories:
        leaf=f"root-{name}.json"
        raw=wire(doc)
        (path/leaf).write_bytes(raw)
        code=2 if doc["complete"] is False else int(bool(doc["issues"]))
        rows.append({"id":name,"root":"PRIVATE_ROOT_LABEL","report_format":"json",
                     "exit_code":code,"scanner_exit_code":code,"report":leaf,
                     "report_bytes":len(raw),"json_matches_status":True})
    (path/"results.json").write_bytes(wire({"schema_version":1,"exit_code":max(row["exit_code"] for row in rows),
                                           "roots":rows}))


def inventory(complete=True, assets=None, issues=None):
    assets = [{"path":"PRIVATE_ASSET_LABEL.png","width":16,"height":16,"bytes":33}] if assets is None else assets
    return {"schema_version":1,"complete":complete,"entries_seen":len(assets),
            "assets":assets,"issues":[] if issues is None else issues}


def issue(code="TEST_WARNING", severity="warning"):
    return {"severity":severity,"code":code,"path":"PRIVATE_ASSET_LABEL","message":"PRIVATE_MESSAGE_LABEL"}


def controls(base, helper, clean):
    tests=base/"controls"
    tests.mkdir()
    index=json.loads((clean/"results.json").read_bytes())
    bad=(
        lambda x: x["roots"][0].update(report="../outside.json"),
        lambda x: x["roots"][0].update(json_matches_status=False),
        lambda x: x["roots"][0].update(report_bytes=x["roots"][0]["report_bytes"]+1),
        lambda x: x["roots"][0].update(scanner_exit_code=2),
        lambda x: x["roots"][0].update(exit_code=2,scanner_exit_code=2),
        lambda x: x["roots"].append(copy.deepcopy(x["roots"][0])),
        lambda x: x.update(exit_code=1),
        lambda x: x.update(exit_code=True),
        lambda x: x["roots"][0].update(id="bad/id"),
        lambda x: x["roots"][0].update(report_bytes=0),
        lambda x: x["roots"][0].update(report_format="html"),
    )
    for i,mutate in enumerate(bad):
        target=tests/f"index-{i}"
        shutil.copytree(clean,target)
        doc=copy.deepcopy(index)
        mutate(doc)
        (target/"results.json").write_bytes(wire(doc))
        check(base,helper,target,2,False)
    late=sorted(index["roots"],key=lambda row:row["id"])[-1]
    # Valid index status 0 must not accept incomplete data or hidden
    # findings, and malformed raw metadata must fail even at late roots.
    invalid=[b"{",b"\xff",b'{"a":1,"a":2}',b'{"a":NaN}',
             wire(inventory(complete=False)),wire(inventory(complete="false")),
             wire(inventory(complete=1)),wire(inventory(issues=[issue()])),
             wire(inventory(assets=[{"path":"../outside.png","width":16,"height":16,"bytes":33}])),
             wire(inventory(assets=[{"path":"PRIVATE_ASSET_LABEL.png","width":True,"height":16,"bytes":33}])),
             wire(inventory(assets=[{"path":"bad\ud800.png","width":16,"height":16,"bytes":33}]))]
    for i,raw in enumerate(invalid):
        target=tests/f"late-{i}"
        shutil.copytree(clean,target)
        doc=copy.deepcopy(index)
        next(r for r in doc["roots"] if r["id"]==late["id"])["report_bytes"]=len(raw)
        (target/"results.json").write_bytes(wire(doc))
        (target/late["report"]).write_bytes(raw)
        check(base,helper,target,2,False)
    for i,label in enumerate(("unsafe-code","SECRET/PATH","x","A"*65,"A\nSECRET","A\u200b","")):
        target=tests/f"bad-code-{i}"
        write_project(target,[("A",inventory(issues=[issue(label)]))])
        check(base,helper,target,2,False)
    contradictions=[
        inventory(False,[],[]),
        inventory(False,[],[issue("TEST_ERROR","error")]),
        inventory(False,[],[issue("SCAN_DEPTH_LIMIT","warning")]),
        inventory(True,[],[issue("SCAN_ENTRY_LIMIT","error")]),
        inventory(False,[],[issue("SCAN_FAILED","error"),issue("SCAN_ENTRY_LIMIT","error")]),
        inventory(True,[],[issue("SCAN_FAILED","warning")]),
    ]
    for i,doc in enumerate(contradictions):
        target=tests/f"marker-{i}"
        write_project(target,[("A",doc)])
        check(base,helper,target,2,False)
    missing=tests/"missing"
    shutil.copytree(clean,missing)
    (missing/late["report"]).unlink()
    check(base,helper,missing,2,False)
    try:
        alias=tests/"alias"
        alias.symlink_to(clean,target_is_directory=True)
    except (OSError,NotImplementedError):
        links=0
    else:
        check(base,helper,alias,2,False)
        leaf=tests/"linked-leaf"
        shutil.copytree(clean,leaf)
        (leaf/late["report"]).unlink()
        (leaf/late["report"]).symlink_to(clean/late["report"])
        check(base,helper,leaf,2,False)
        idx=tests/"linked-index"
        shutil.copytree(clean,idx)
        (idx/"results.json").unlink()
        (idx/"results.json").symlink_to(clean/"results.json")
        check(base,helper,idx,2,False)
        links=3
    return len(bad)+len(invalid)+7+len(contradictions)+1+links


def limits(base,helper):
    tests=base/"bounds"
    tests.mkdir()
    # Synthetic widened metadata, not giant actual image content. Count
    # one record per relative key, including repeated keys across roots.
    edge=(1<<31)-1
    records=[{"path":f"asset-{i}.png","width":edge,"height":edge,"bytes":(1<<64)-1}
             for i in range(5)]
    wide=tests/"wide"
    write_project(wide,[("A",inventory(assets=records)),("B",inventory(False,records,[issue("SCAN_DEPTH_LIMIT","error")]))])
    out=check(base,helper,wide,2,True)
    data=json.loads(out)
    assert out==wire(model(wide))
    assert data["observed"]=={"asset_count":10,"file_bytes":10*((1<<64)-1),"encoded_pixels":10*edge*edge}
    assert data["observed"]["encoded_pixels"] > (1<<64)
    # Reconciled partial with zero observed records is valid and still
    # returns 2. A missing or contradictory marker is refused above.
    empty_partial=tests/"empty-partial"
    write_project(empty_partial,[("Empty",inventory(False,[],[issue("SCAN_ENTRY_LIMIT","error")]))])
    assert check(base,helper,empty_partial,2,True)==wire(model(empty_partial))
    for count in (64,65):
        target=tests/f"roots-{count}"
        write_project(target,[(f"Root{i:02}",inventory()) for i in range(count)])
        out=check(base,helper,target,0 if count==64 else 2,count==64)
        if out:
            assert json.loads(out)["root_count"]==64
    for count in (4096,4097):
        target=tests/f"codes-{count}"
        write_project(target,[("A",inventory(issues=[issue(f"CODE_{i:04}") for i in range(count)]))])
        out=check(base,helper,target,1 if count==4096 else 2,count==4096,
                  None if count==4096 else b"at most 4096 distinct severity/code groups")
        if out:
            assert len(json.loads(out)["finding_counts"]["by_code"])==4096
    # Many distinct per-root groups with bounded ASCII labels can exceed
    # the aggregate 8 MiB wire limit even with far fewer global code groups.
    target=tests/"large-result"
    codes=[issue(f"C{i:04}"+"X"*59) for i in range(1200)]
    write_project(target,[(f"Root{i:02}",inventory(issues=codes)) for i in range(64)])
    check(base,helper,target,2,False,b"preflight summary exceeds 8 MiB")
    shutil.rmtree(target)
    target=tests/"index-size"
    write_project(target,[("A",inventory())])
    idx=target/"results.json"
    raw=idx.read_bytes()
    idx.write_bytes(raw+b" "*(1024*1024-len(raw)))
    check(base,helper,target,0,True)
    with idx.open("ab") as out:
        out.write(b" ")
    check(base,helper,target,2,False)
    target=tests/"large-sources"
    write_project(target,[(n,inventory()) for n in ("A","B","C")])
    idx=target/"results.json"
    data=json.loads(idx.read_bytes())
    data["roots"][0]["report_bytes"]=32*1024*1024+1
    idx.write_bytes(wire(data))
    check(base,helper,target,2,False)
    for row in data["roots"]:
        row["report_bytes"]=32*1024*1024
    idx.write_bytes(wire(data))
    check(base,helper,target,2,False)
    if os.name=="posix" and Path("/dev/full").exists():
        with Path("/dev/full").open("wb") as out:
            proc=subprocess.run([sys.executable,helper,wide],stdout=out,stderr=subprocess.PIPE,
                                check=False,timeout=45)
        assert proc.returncode==2 and b"Could not write preflight summary" in proc.stderr


def main():
    with tempfile.TemporaryDirectory(prefix="asset-preflight-summary-") as name:
        base=Path(name).resolve()
        (base/"caller").mkdir()
        helpers=base/"helpers"
        helpers.mkdir()
        for file in ("compare_inventory.py","compare_preflight.py","verify_inventory.py","verify_preflight.py",
                     "freeze_requirements.py","verify_overlay.py","summarize_preflight.py"):
            shutil.copyfile(SOURCE/"examples/ci"/file,helpers/file)
        helper=helpers/"summarize_preflight.py"
        clean,legacy=actual(base,helpers)
        count=controls(base,helper,clean)
        limits(base,helper)
        assert not list(base.rglob("__pycache__"))
        print(f"PASS: 16 actual clean/findings/partial root reports incl zero observed, "
              f"4 exact reordered +4 archived summaries, 2 real fatal/non-JSON refusals, "
              f"{legacy} legacy complete-only refusals, {count} malformed/link controls; "
              "strict code groups, widened totals, 64/65 roots, source/output bounds, no writes or private labels")


if __name__=="__main__":
    main()
