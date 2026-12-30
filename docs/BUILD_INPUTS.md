# Scan the actual asset inputs to an app or game build

A build may use more than one asset directory: for example, the app's main
assets and shared game art. Read the build or engine configuration to identify
the PNG source directories actually selected for the target, including any
target-specific or generated input directories that are intentionally shipped.
Do not assume that scanning the repository root or its smallest asset folder
covers them all. Asset Doctor skips certain common build and cache directory
names when encountered during recursion; see the
[scan scope and safety notes](../README.md#scan-scope-and-safety).

## Gate each input root

For GitHub Actions, the [source-based preflight action](GITHUB_ACTION.md)
provides a reusable one-root gate with optional JSON or HTML report output.
Invoke it separately for each actual build input directory.

Install Asset Doctor from source as described in the [quick start](../README.md).
For a build input folder that must contain PNG metadata, the CLI alone can
enforce a nonempty inventory:

```sh
toris-asset-doctor scan "app/assets" --require-assets --json
```

The option adds an `ASSET_INVENTORY_EMPTY` finding at the scan root and
returns exit 1 when the scan is complete but no selected metadata records
were read successfully. This covers empty, wrong-format and invalid-only
folders without replacing existing file-level findings; it does not imply
that no matching filenames exist. Incomplete scans still exit 2, with no
new empty-inventory finding. By default, the empty-inventory rule is off.
With `--jpeg` or `--webp`, one successfully inventoried record of any
selected format satisfies it; use a PNG-only scan when a PNG is
specifically required. This is a metadata
presence check, not complete image validation.

## Run a multi-root gate from one project manifest

The optional [preflight runner](../examples/ci/preflight_inputs.py) uses only
Python 3's standard library. It invokes the installed or source-built scanner
once for each explicitly configured root, with independent format and budget
settings, and keeps a report for every attempted input. The Asset Doctor CLI
itself does not require Python.

Try the included [synthetic demo manifest](../examples/ci/preflight-demo.json)
from the Asset Doctor source checkout:

```sh
cargo build --release --locked --offline
python3 examples/ci/preflight_inputs.py --manifest examples/ci/preflight-demo.json --doctor target/release/toris-asset-doctor --reports-dir ../asset-demo-reports
```

On Windows, use `python` and `target/release/toris-asset-doctor.exe`. The demo
intentionally exits **1**: `tiles` is clean and `backgrounds` has an oversized
PNG. Its fresh output directory contains `root-tiles.json`,
`root-backgrounds.html` and the aggregate `results.json` index.

For your own project, copy the script and adapt the JSON manifest to the actual
build inputs, for example:

```json
{
  "schema_version": 1,
  "roots": [
    {
      "id": "app-assets",
      "root": "app/assets",
      "options": ["--jpeg", "--webp", "--max-edge-pixels", "2048"]
    },
    {
      "id": "shared-art",
      "root": "shared/art",
      "report_format": "summary",
      "require_assets": false,
      "options": ["--min-assets", "12", "--max-assets", "12", "--power-of-two"]
    }
  ]
}
```

Run the script from the caller project's checkout. `root` is relative to that
working directory, **not** the manifest's location, or can be a native local
absolute path. Use a trusted local manifest and a trusted Asset Doctor binary
(`--doctor` defaults to `toris-asset-doctor` on `PATH`; a Windows binary must
be an `.exe`). The script validates the manifest before creating outputs.

| Root field | Meaning |
| --- | --- |
| `id` | Required ASCII label, 1–64 letters/digits/underscores/dashes, starting with a letter/digit; unique ignoring ASCII case. |
| `root` | Required ordinary local directory path, passed literally to the scanner. |
| `report_format` | `json` (default), `html` or `summary`. |
| `require_assets` | `true` by default, or `false` for an intentionally empty input or when using `--min-assets`. |
| `options` | Array of literal scan arguments (default `[]`). Each flag and its value is a separate string. |

Options accept the documented format selectors `--jpeg`, `--webp` and the
scan, budget, alignment and selected-format options from this source revision.
The example rejects unknown or repeated flags, malformed option values, extra
roots, `--`, help/version, output selectors and `--require-assets`; use the
manifest fields instead. The scanner still validates ranges and policy
interactions.
`--power-of-two` and `--lowercase-paths` are valueless flags. The latter reviews
uppercase ASCII letters in successfully inventoried relative asset paths,
without renaming them or checking the scan root name. For a minimum count greater than or
equal to one, choose `--min-assets N` with explicit `"require_assets": false`.
Omitting that field or leaving it true combines incompatible presence flags;
the scanner rejects that root with exit 2, without silently disabling either
policy. `--max-assets N` is an optional upper count bound and can coexist
with the default `"require_assets": true`. To express an inclusive range,
set `"require_assets": false` and provide both `--min-assets` and
`--max-assets`, as in the shared-art example. Equal bounds require an exact
count of successfully inventoried selected paths. Both must be within the
effective `--max-entries`; reversed bounds are invalid usage (exit 2).
A complete inventory below the minimum or above the maximum produces a
finding, while an incomplete scan remains exit 2 without a final count-limit
finding.
To require an expected format, use an options array such as
`["--webp", "--require-format", "webp"]`. The requirement accepts one lowercase
value (`png`, `jpeg`, `webp`), and JPEG/WebP require explicit selection. It can
coexist with the default overall presence check; an incomplete scan does not
produce a final selected-format finding.
To budget just one selected format, an options array can be
`["--max-format-total-file-bytes", "webp:10485760", "--webp"]`. It accepts one
typed value with an explicit selected format and positive decimal byte limit;
the scanner checks the u64 range and format opt-in. A zero subtotal passes,
and incomplete scans make no final selected-format byte-budget finding.
The JSON status check reconciles the optional rule with the reported byte
sum and root finding. Whole-inventory and presence rules remain independent.
For basename-keyed build inputs, include the valueless
`--require-unique-filenames` flag to review exact case-sensitive filenames
(including extensions) in the completed selected inventory. The JSON status
check reconciles the exact conflicting path set; partial scans suppress
this rule. Full-relative-path case checks remain independent.
For regular-grid sprite sheets, an options array can include
`["--dimension-multiple", "16x8", "--max-grid-cells", "64"]`. The limit requires
explicit cell dimensions, checks only aligned observed selected records
and is a potential uniform-grid slot budget, not an animation frame count.
The JSON report check reconciles the exact grid-budget finding path set.

For a project-specific UTF-8 relative asset-key field, add
`["--max-relative-path-bytes", "96"]` to the root options. This checks
raw reported relative-key bytes including separators and extension, not
root or OS path-length limits. Observed partial paths can still warn; the
scan remains incomplete. The JSON report checker reconciles the exact
expected finding paths.
No shell is used to invoke the scanner. See the [budget guide](BUDGETS.md).

### Reports and exit status

`--reports-dir` must be a **new directory with an existing parent**, outside
all scan trees. Use a different report directory for each run. The script
checks canonical paths in both directions before creating output; it also
conservatively refuses possible case or normalization aliases. Do not use it
as a sandbox for directory trees being changed while a scan is in progress.

Once the manifest and output location are valid, every root is attempted even
when a previous scan has findings or fails. Each per-root report preserves the
scanner's stdout bytes (a failure may leave an empty or partial file). The
`results.json` index contains the aggregate `exit_code` and an ordered `roots`
array with each ID, input path, report format, effective `exit_code`, actual
`scanner_exit_code` (or `null` if unavailable), relative report filename (or
`null` if it could not be created), and `report_bytes` (or `null` if unknown).
`json_matches_status` is true if a nonempty JSON report passed the expected
schema/completeness/status checks (including configured minimum and maximum
inventory counts and selected-format presence for successful JSON scans),
false if checked but invalid, and `null`
if not checked (including HTML and summary reports). This is a consistency
check, not full image or JSON asset-schema validation.

- **0**: all roots completed without findings.
- **1**: all roots completed, but one or more had findings (including a
  required empty inventory).
- **2**: an incomplete scan, usage/setup error, or failed report check. An
  unexpected scanner exit, missing output after a success, or inconsistent
  JSON also fails with 2, which takes precedence over 1 and 0.

Both nonzero codes fail the CI gate. The final `results.json` is written only
after all roots are attempted. If it is absent or unreadable, treat the
wrapper result as invalid, not a successful scan; the individual reports may
still be useful for debugging. Keep the whole report directory as a CI
artifact if desired. No files are uploaded or assets modified by the script.

Paths in each report are relative to that root. The individual scans do not
detect collisions that arise only when combining roots; use the optional
[explicit same-namespace overlay check](#check-exact-relative-keys-across-overlay-roots)
when your project expects shared relative asset keys. These scans do not
establish cross-root duplicate content. They do not prove which files the build will
package, verify pixel data, or test animations; keep your engine import,
packaging and build validation as separate checks.

## Summarize observed metadata across preflight roots

The single-root `--totals` and `--summary` modes are useful for individual
folders. For a CI artifact spanning multiple roots, the optional
[summarize_preflight.py](../examples/ci/summarize_preflight.py) helper reads
an existing **all-JSON** preflight directory and produces one compact,
deterministic JSON summary. It includes valid incomplete observations,
without turning the preflight into a successful gate.

Run the existing preflight command first and keep the original index,
reports and exit code. Then, even when a checked JSON scan had findings or a
genuine partial result, a separate command can summarize the observations:

```sh
python3 examples/ci/summarize_preflight.py ../asset-project-reports
# Only if desired, redirect to a fresh artifact outside the source trees:
python3 examples/ci/summarize_preflight.py ../asset-project-reports > ../preflight-observed-summary.json
# Or create a self-contained visual overview from the same checked reports:
python3 examples/ci/summarize_preflight.py ../asset-project-reports --html > ../preflight-observed-summary.html
```

For a reproducible example, run the included all-JSON demo from the source
checkout with a fresh report directory:

```sh
cargo build --release --locked --offline
python3 examples/ci/preflight_inputs.py --manifest examples/ci/preflight-named-demo.json --doctor target/release/toris-asset-doctor --reports-dir ../asset-summary-demo-reports
python3 examples/ci/summarize_preflight.py ../asset-summary-demo-reports
```

Run these commands separately. The demo produces two complete roots, three
observed records, one warning, and both the preflight and summarizer exit
**1**. On Windows use `python` and
`target/release/toris-asset-doctor.exe`.

The versioned result (`preflight_summary_schema_version: 1`) contains
overall and per-root observed metadata record counts, summed on-disk file
bytes, summed encoded width × height in pixels, and counts grouped by
finding severity and code. It includes selected format subtotals in PNG,
JPEG, WebP order, even zero-record selected formats, and exact root IDs,
source schema, entries seen, scanner exit codes and completeness markers.
The aggregate identifies incomplete root IDs. Finding counts count issue
records, not unique files. Asset paths, original root paths and free-form
messages are omitted; inspect the original reports when you need details.

JSON remains the default. Opt into `--html` for an offline overview with
the same exact observed totals and finding counts, explicit completion/exit
status, a navigable root overview, and per-root format and finding tables.
The layout adapts to narrow screens, follows the system light/dark theme and
prints with a light palette. Root links and return links are ordinary native
keyboard-operable anchors. No JavaScript, external fonts, network resources,
asset previews or original path/message text are embedded. Opening the report
does not scan anything or modify sources. The optional output mode does not
change the validation, exit code or default JSON.

An incomplete run contains only observed metadata. A zero-record partial
result is not proof of an empty folder. Summed quantities count each
observed record in each logical root, including repetitions if roots
overlap; they are not package contents, unique asset/content counts,
installed size, decoded memory or GPU-memory estimates. The helper does
not validate full image pixels, actual frames or engine/store rules.

The summary preserves the validated preflight status:
- Exit **0** with summary output: all roots complete, no findings.
- Exit **1** with summary output: complete with findings.
- Exit **2** with summary output: at least one valid partial report; only
  observed data is summarized. A partial report never becomes a clean gate.
- Exit **2** without summary output: invalid source or unreadable/inconsistent
  report/index, fatal scan, unsupported source format, or size/shape limit
  exceeded. An OS output failure also exits 2 and can interrupt a write;
  shell redirection is not atomic.

The helper requires every indexed result to be a nonempty, canonical JSON
report which passed the preflight runner's consistency check. It validates
schema, selected formats, metadata and original completion and exit status.
The current scanner uses the explicit `SCAN_FAILED` error for a fatal root
report; that report is refused even if it contains JSON. An incomplete
report must have at least one current scanner incomplete error marker:
`IO_ERROR`, `JPEG_HEADER_LIMIT`, `WEBP_HEADER_LIMIT`,
`SCAN_ENTRY_LIMIT`, `PATH_UNSUPPORTED` or `SCAN_DEPTH_LIMIT`.
A contradictory marker, even in a complete report, is refused. Other
well-formed finding codes can still be counted; code labels must be ASCII
upper-case/digits/underscore (1–64 characters, beginning with a letter).
This explicitly observed-only helper does not relax the existing
comparison, named, overlay or freeze checks: those remain complete-only.
Keep the original reports and gate status separate from the summary.

Use Python 3's standard library and keep the existing comparison,
verification and `freeze_requirements.py` helpers beside this script.
It reads the supplied trusted, quiescent local preflight directory's fixed
index and canonical JSON leaves, rejects directory/report symbolic links
and reparse points, never opens source assets or resolves original root/path
labels, and writes only to stdout. Limits are 64 indexed roots, 1 MiB
index, 32 MiB per report, 64 MiB total indexed reports, 4096 distinct
severity/code groups, and 8 MiB result in the chosen format (JSON or UTF-8
HTML). No output is emitted for input or output-size refusals. Keep the
original individual reports when you need path-level details.

## Check exact relative keys across overlay roots

Some app and game builds use a shared asset-key namespace for common artwork
and one or more platform-specific input roots. Each root might be clean on
its own, but `ui/icon.png` observed in both roots has the same key if those
paths are used without a root prefix. The optional
[overlay verifier](../examples/ci/verify_overlay.py) checks exactly that
project-declared convention from existing complete JSON preflight reports.

For example, use a multi-root manifest like the following for your actual
assets, saving reports outside the source directories:

```json
{
  "schema_version": 1,
  "roots": [
    {"id": "Common", "root": "art/common", "options": ["--jpeg", "--webp"]},
    {"id": "Android", "root": "art/android", "options": ["--jpeg", "--webp"]},
    {"id": "iOS", "root": "art/ios", "options": ["--jpeg", "--webp"]}
  ]
}
```

After running the existing preflight command with this manifest and a fresh
report directory, explicitly name the two or more roots that your project
places in the **same** relative-key namespace. Use separate checks for
different builds; do not combine intentionally independent roots:

```sh
python3 examples/ci/verify_overlay.py ../asset-project-reports --root Common --root Android
python3 examples/ci/verify_overlay.py ../asset-project-reports --root Common --root iOS
```

For a reproducible smoke test using the included
[all-JSON demo](../examples/ci/preflight-named-demo.json), from the source
checkout:

```sh
cargo build --release --locked --offline
python3 examples/ci/preflight_inputs.py --manifest examples/ci/preflight-named-demo.json --doctor target/release/toris-asset-doctor --reports-dir ../asset-overlay-demo-reports
python3 examples/ci/verify_overlay.py ../asset-overlay-demo-reports --root tiles --root backgrounds
```

Run separately: the demo preflight exits **1** on the oversized background,
while the overlay result exits **0** (three observed records, three distinct
keys, no collisions). The result preserves `preflight_exit_code: 1`; the
earlier scanner finding has not disappeared. On Windows use `python`
and the native `target/release/toris-asset-doctor.exe`.

The helper reports one collision group for each exact full relative path
present in at least two selected roots, with the exact root IDs in sorted
order. It reports the number of indexed/selected roots, selected records,
distinct relative keys, collision groups and records in those groups, the
selected formats and scanner status for each selected root, and the
unselected IDs. A group of three roots is one collision group with three
conflicting records, not three pairwise findings. The JSON result is
versioned as `overlay_verification_schema_version: 1` and deterministic
regardless of report/root order or selection order.

Different parent folders, different literal filenames (including extensions)
and different case or Unicode spelling are different keys. This is neither
a basename uniqueness check nor a case-folding/normalization check.
Only successfully inventoried records in each root's selected format scope
participate; choosing different scopes is allowed and explicitly disclosed.
Empty selected inventories contribute zero records. Any separate scanner
empty-inventory or other findings must remain separate gates.

- Exit **0**: no exact relative-key collisions among the specified observed
  records.
- Exit **1**: at least one exact relative-key collision group.
- Exit **2**: invalid selection, input/index/report mismatch, incomplete or
  non-JSON preflight, limit exceeded or output failure. Input refusals emit
  no verification JSON.

A collision is a review point, not proof of a packaging problem. The helper
cannot establish the actual build's input merging, prefixes, case rules,
overrides, engine behavior, image validity or duplicate contents. It cannot
resolve the conflict for you. A successful result is not proof of unique
packaged asset names.

Use Python 3's standard library, with the existing comparison, verification
and `freeze_requirements.py` helpers beside this script. It reads only the
fixed index and canonical indexed JSON report leaves, validating every
indexed root even if unselected. It does not scan assets, follow original
root or path labels, or modify inputs; it emits JSON to stdout. Sources must
be trusted, complete, quiescent local reports. Report and directory symbolic
links/reparse points are refused. Limits are 64 indexed roots, 2–64 exact
distinct selected root IDs, 20,000 observed selected records, 1 MiB index,
32 MiB per report, 64 MiB total indexed report bytes and 8 MiB output. An OS
output failure can interrupt a write; shell redirection is not atomic.

## Compare inventories before and after an asset change

The optional [inventory comparison example](../examples/ci/compare_inventory.py)
uses Python 3's standard library to compare two explicit, trusted, complete
`--json` reports. Capture both inventories from the same logical build input
root with the same selected formats; keep the files outside the scanned tree.
For example, collect a baseline before changing your app or game art:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --json > ../art-before.json
```

After changing the art, collect the second report and compare it (run Python
with the example's path in your Asset Doctor source checkout, or save a copy
in your project):

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --json > ../art-after.json
python3 examples/ci/compare_inventory.py ../art-before.json ../art-after.json
```

For a self-contained visual comparison, choose the optional HTML output and
open the redirected report locally in a browser:

```sh
python3 examples/ci/compare_inventory.py ../art-before.json ../art-after.json --html > ../art-comparison.html
```

The offline report shows exact before, after and signed metadata totals,
counts of added, removed, changed and unchanged records, and the complete
three path-ordered lists of changed records. The changed-record table
shows format, encoded dimensions and file bytes side by side on wide
screens and stacked on narrow screens. Section links are keyboard accessible;
printing keeps the rows and hides the navigation. There are no scripts,
external resources or links to assets. Visible **Path note** annotations
identify leading/trailing ASCII spaces and zero-width spaces; a BOM displays
as an explicit escape. Neither annotation nor display changes the exact
comparison keys. Use the JSON output (still the default) for raw path labels
and machine processing. The HTML report contains metadata and paths; share
it only with people who may see those details.

A scanner exit 1 may still produce a complete report with findings; that
report can be compared. Do not compare incomplete scans. The example checks
source schema versions 1 (PNG), 3 (PNG/JPEG), and 4 (PNG/WebP or
PNG/JPEG/WebP). Both inputs must use the same schema and selected scope, even
if one or both inventories are empty. Schema 4 carries the explicit
`selected_formats` list; the script does not infer scope from observed files.
It rejects malformed reports, repeated JSON keys or asset paths, invalid
metadata and incomplete scans before emitting a comparison.

The resulting JSON uses `comparison_schema_version: 1` with
`source_schema_version`, `selected_formats`, `before`, `after`, and signed
`delta` totals for `asset_count`,
`file_bytes`, and `encoded_pixels` (after minus before). Totals and deltas use
exact Python integers; use an integer-preserving JSON reader for very large
values. It lists `added` and
`removed` metadata rows, and `metadata_changed` rows with the same exact
relative path and its before/after format, encoded dimensions, and file bytes.
Each list is sorted by path; `unchanged_count` counts matching metadata. A
literal case or Unicode spelling difference stays a separate path.

By default, exit **0** means the comparison succeeded, even when metadata
changed. Exit **2** means the input or comparison failed. To opt into a CI
gate on net growth in reported file bytes, for example:

```sh
python3 examples/ci/compare_inventory.py ../art-before.json ../art-after.json --max-byte-growth 1048576
```

`--max-byte-growth N` allows after-minus-before `delta.file_bytes` up to and
including N bytes. Shrinking inventories always pass; `0` permits no net
growth. The threshold accepts 1–24 ASCII decimal digits including leading
zeros, at most `368934881474191032300000` (20,000 selected records ×
maximum u64 file bytes). Signs, separators, fractions, non-ASCII digits,
longer numbers, and repeated options are invalid. The gate adds only
`"byte_growth_gate": {"limit_bytes": N, "passed": true/false}` to the JSON
comparison. Exit **1** means that a valid comparison exceeded the chosen
limit; the complete selected output (JSON or HTML) remains on stdout.
Equality and smaller deltas pass (exit **0**); invalid arguments or reports
still fail with exit **2** and no comparison. Without the option, the JSON,
HTML and exit behavior are unchanged. Use the full option name.
This threshold uses net reported bytes across successful
selected-path records, including additions and removals; it is not a
limit on additions alone, package/installed size or decoded memory.

To keep a visual report of the same gate even when it fails (exit 1):

```sh
python3 examples/ci/compare_inventory.py ../art-before.json ../art-after.json --max-byte-growth 1048576 --html > ../art-comparison.html
```

The offline HTML adds the **Net file-byte growth gate** near the top with
the explicit Passed/Exceeded verdict, exact nonnegative threshold and
signed observed delta in bytes. It keeps the full comparison, works in
print and dark mode, and does not imply a general policy or store-size
verdict. CI should still honor the actual exit code.

The script compares successfully inspected inventory records, not physical
file creation/deletion,
changes to findings, full image content, decoded pixels, or GPU memory. An
asset that becomes unreadable or unsupported may disappear from the inventory;
same metadata does not mean same content. It does not infer renames or read
asset paths. It only reads the two supplied JSON files and emits JSON by
default (or HTML when explicitly selected) on stdout; redirect that output
yourself if you want to keep it. Reports do not
prove which root or budget arguments were originally used, so verify those
inputs separately.

## Compare two multi-root preflight runs

When a project uses a manifest with several input roots, capture the earlier
and later preflight runs into separate fresh report directories. Set
`report_format` to `json` for **every** root in both manifests, retaining the
same root IDs and selected image formats for each logical input. A root can
be intentionally empty in either run; use its explicit `require_assets`
policy as appropriate. Complete reports with findings (preflight exit 1) are
usable, but an incomplete or failed preflight (exit 2) is not.

Keep the optional [multi-root comparison script](../examples/ci/compare_preflight.py)
next to [the single-report comparator](../examples/ci/compare_inventory.py).
After both preflight runs finish, compare the two existing output directories:

```sh
python3 examples/ci/compare_preflight.py ../asset-reports-before ../asset-reports-after
```

The script reads each directory's fixed `results.json` index and only the
canonical `root-<id>.json` reports it names. It requires identical, unique
root IDs (manifest order can differ), complete JSON reports with matching
schema and selected formats per ID, and indexed byte lengths and exit codes
consistent with the actual reports. Missing, partial, non-JSON or mismatched
inputs fail as a whole before any comparison is emitted. Use trusted,
quiescent, real local output directories; linked or non-regular report leaves
are not accepted. Unlisted files and the index's original root path labels are
not followed. The script does not create files or modify the inputs.

The output is deterministic JSON with `preflight_comparison_schema_version: 1`,
`root_count`, and combined `before`, `after`, and signed `delta` totals for
`asset_count`, `file_bytes`, and `encoded_pixels`. The `roots` array is sorted
by exact ID; each item contains an `id` and the same full `comparison` object
as the single-report tool (added, removed, and metadata-changed relative paths
and per-root totals). Totals are exact Python integers; use an integer-preserving
JSON reader for very large values. Combined numbers sum the **per-root observed paths**:
an asset included by two input roots counts twice. They are not unique file
content, physical storage, package contents, or decoded/GPU memory estimates.
There is no rename, content or cross-root deduplication inference.

Exit **0** means the full comparison succeeded, even if inventories or
metadata changed. Exit **2** means the comparison could not be completed.
This comparison is report-only; continue to use your individual preflight
runs for policy gates and choose your own thresholds for changes. Redirect
the JSON yourself if desired, outside the scanned trees.

## Gate exact required asset paths and metadata

An unchanged inventory count does not guarantee that your required app icon,
splash screen or game atlas is still present. The optional
[inventory requirement verifier](../examples/ci/verify_inventory.py) checks
explicit named assets in one trusted, complete JSON report from the same
logical build input root. It uses Python 3's standard library and the adjacent
[report validator](../examples/ci/compare_inventory.py). Keep both scripts
together if copying the example into your project.

Save a trusted requirement manifest as `../required-assets.json`, outside the
scan tree. For example, an app/game input that selects all three formats might
require these paths:

```json
{
  "schema_version": 1,
  "selected_formats": ["png", "jpeg", "webp"],
  "required_assets": [
    {"path": "ui/icon.png", "format": "png", "width": 192, "height": 192},
    {"path": "ui/splash.jpg", "format": "jpeg"},
    {"path": "textures/atlas.webp", "width": 1024, "height": 1024}
  ]
}
```

Capture a report from that same root with the manifest's selected formats:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --json > ../art-inventory.json
python3 examples/ci/verify_inventory.py ../art-inventory.json ../required-assets.json
```

A complete scanner exit 1 may produce a usable inventory with findings, but
keep the scanner's exit status as a separate gate; a successful named-asset
check does not clear earlier findings. Stop on scanner exit 2. In CI, preserve
both gates' outcomes if you intentionally continue examining a report with
findings. Keep the report and manifest outside the scan tree.

The manifest must specify `schema_version: 1` and `selected_formats` in the
same canonical order as the actual report: `["png"]`, `["png", "jpeg"]`,
`["png", "webp"]` or `["png", "jpeg", "webp"]`. No format is inferred or
enabled by the manifest. It must contain 1–20,000 unique `required_assets`
entries. Every entry requires a nonempty, slash-separated relative `path`,
with exactly the same case and Unicode spelling as the report's inventory
key. Optional `format` must be a selected format (`png`, `jpeg` or `webp`);
optional `width` and `height` must be specified together as positive JSON
integers within the relevant native metadata bounds. They match exact encoded
dimensions, not a resized or orientation-adjusted display size. An entry with
only a path requires any successfully inventoried record at that exact path,
within the explicitly selected scope. Other inventory records remain allowed;
this is not an exhaustive allowlist.

Exit **0** means all requirements matched; exit **1** means a valid complete
inventory is missing a required record or has different required metadata.
Either valid case emits deterministic JSON on stdout with
`verification_schema_version: 1`, the source schema and selected formats,
`required_asset_count`, `matched_count`, and path-sorted `missing` and
`metadata_mismatches` lists. Missing rows retain the supplied expectations.
Mismatch rows identify the path, the requested metadata in `expected`, and
the observed format and encoded dimensions in `observed`.
Exit **2** means invalid input (including duplicate keys or paths, unknown
manifest fields, invalid metadata, a wrong scope or an incomplete report) or
an output error. Input validation failures produce a diagnostic on stderr
without a verification result.

A file with a matching name but unsuccessful metadata inspection is
**missing from the inventory**, even if it exists physically. Exact path
labels are not normalized, case-folded or opened as file paths. The example
only reads the two explicitly supplied data files and its adjacent Python
source, emits output to stdout and never reads asset files or modifies the
inputs. Like the comparison example, it cannot establish the original root,
budget options, actual packaged resources, file content integrity or full
image validity; use trusted report provenance and keep scanner, engine and
build validation as separate gates.

## Gate named requirements across a complete multi-root preflight

A game or app may scan platform-specific icons, shared sprite sheets and
backgrounds as different roots, even when their relative filenames overlap.
Instead of scripting a separate named check and aggregating its result for
each report, use the optional
[multi-root named verifier](../examples/ci/verify_preflight.py).
Keep it next to `compare_inventory.py`, `compare_preflight.py` and
`verify_inventory.py`. Like the individual named verifier, it requires only
Python 3's standard library and reads existing reports, not artwork.

Try the included [all-JSON demo](../examples/ci/preflight-named-demo.json)
and [named requirement manifest](../examples/ci/required-project-demo.json)
from this source checkout, with a fresh report directory:

```sh
cargo build --release --locked --offline
python3 examples/ci/preflight_inputs.py --manifest examples/ci/preflight-named-demo.json --doctor target/release/toris-asset-doctor --reports-dir ../asset-named-demo-reports
python3 examples/ci/verify_preflight.py ../asset-named-demo-reports examples/ci/required-project-demo.json
```

On Windows use `python` and `target/release/toris-asset-doctor.exe`. Run the
commands separately: the preflight intentionally exits **1** on the oversized
background image; all three named requirements still match (verifier exit
**0**). The output preserves `preflight_exit_code: 1`; the scanner's finding
has not disappeared.

Use the [multi-root preflight runner](#run-a-multi-root-gate-from-one-project-manifest)
with JSON reports for **all** roots, then create a separate trusted named
requirements manifest, for example:

```json
{
  "schema_version": 1,
  "roots": [
    {
      "id": "app-assets",
      "selected_formats": ["png", "jpeg", "webp"],
      "required_assets": [
        {"path": "ui/icon.png", "format": "png", "width": 192, "height": 192}
      ]
    },
    {
      "id": "shared-art",
      "selected_formats": ["png"],
      "required_assets": [
        {"path": "atlas.png", "format": "png", "width": 1024, "height": 1024}
      ]
    }
  ]
}
```

```sh
python3 examples/ci/verify_preflight.py ../asset-project-reports ../required-project-assets.json
```

Use the actual reports' root IDs, selected formats and required asset labels;
the example manifest does not describe the included demo's files. The
verifier accepts 1–64 requirement roots and at most 20,000 named requirements
in total from a regular UTF-8 JSON manifest of at most 8 MiB. It accepts at
most 64 indexed roots. IDs use the preflight runner's exact ASCII spelling
(case-folded duplicates are refused). Each listed root has the same nonempty
requirement list and scope rules as the individual named verifier above.
You can omit roots that intentionally have no named requirements, but every
indexed root must still be a valid, complete JSON report.

The verifier reads the fixed `results.json` plus each canonical
`root-<id>.json` file, using the same reviewed index and inventory validators
as the multi-root comparison. It verifies indexed sizes, actual report
findings and selected scopes for all listed requirements. It never follows
the index's original root path labels or opens any artwork. Unlisted files
are ignored; linked report leaves are refused. Use trusted, quiescent local
report data, not directories undergoing concurrent changes.

The deterministic stdout JSON has `preflight_verification_schema_version: 1`,
the preserved `preflight_exit_code`, root/checked-root counts, sorted
`unchecked_root_ids`, combined required/matched/missing/mismatch counts and
a root-ID-sorted array. Each root contains its scanner exit code and either
the original single-root verification object or explicit `null` for an
unchecked root. The same exact asset path in two logical roots counts twice;
these are named metadata expectations, not unique packaged files.

- Exit **0**: all explicitly supplied requirements matched.
- Exit **1**: one or more of those names or metadata expectations did not match.
- Exit **2**: invalid index, requirement or report, wrong root/scope,
  incomplete or non-JSON preflight, or an output failure. No verification
  JSON is emitted for input refusals.

A successful named check does not clear a scanner's findings: a complete
preflight exit 1 may produce a valid named result with exit 0. Keep the
preflight and named-verification gates as separate CI outcomes. Unchecked
roots were validated as reports but had no named requirement proof. Keep
the original data provenance, engine imports and actual builds as separate
checks; the verifier does not certify package contents or image integrity.

## Draft named requirements from a reviewed baseline

For a short two-step walkthrough that reproduces a missing sprite export using
only our bundled synthetic images, see the [sprite baseline recipe](SPRITE_BASELINE.md).

When an app's initial icons, background textures or sprite sheets are already
organized, manually typing every relative label and encoded dimension into
a named requirements manifest is error-prone. The optional
[freeze_requirements.py](../examples/ci/freeze_requirements.py) helper drafts
the existing named-verifier manifest directly from a **trusted clean,
complete, nonempty** inventory. It selects every observed asset in that
source, with its exact relative label, selected format and encoded width and
height. It does not include source file bytes, hashes, or original root
paths.

For example, run these commands against a known-good asset collection.
Keep reports and manifests outside the scanned project tree, and redirect
only to fresh, disposable draft filenames (shell redirection can truncate a
file even when a command fails):

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --require-assets --json > ../baseline-inventory.json
python3 examples/ci/freeze_requirements.py inventory ../baseline-inventory.json > ../required-assets-draft.json
```

Stop if either command returns nonzero. Inspect the draft before committing a
reviewed requirement manifest: remove assets that are intentionally optional
and set only the dimensions or formats the project genuinely requires. The
draft is a proposed baseline, not evidence that these assets were visually
reviewed or have correct contents. After making deliberate edits, the
existing named verifier accepts the same schema:

```sh
python3 examples/ci/verify_inventory.py ../baseline-inventory.json ../required-assets-draft.json
# On a later complete scan, use the reviewed saved manifest, not a fresh draft.
python3 examples/ci/verify_inventory.py ../current-inventory.json ../required-assets-draft.json
```

For distinct app/game roots, first run the existing preflight runner with
all JSON reports and ensure every indexed root has scanner exit 0. Then
generate the corresponding project requirements manifest from that report
directory:

```sh
python3 examples/ci/freeze_requirements.py preflight ../known-good-preflight > ../required-project-draft.json
python3 examples/ci/verify_preflight.py ../known-good-preflight ../required-project-draft.json
# On a later complete preflight, preserve the original reviewed manifest:
python3 examples/ci/verify_preflight.py ../current-preflight ../required-project-draft.json
```

The draft includes every indexed root sorted by its exact ID, then every
successful record sorted by its exact path. A root with no observed records
is refused, rather than silently omitted. The existing verifier intentionally
permits additional assets: this is not an exhaustive inventory allowlist.
Changing content or file bytes without changing the required metadata will
not fail the named checker. It still does not validate full image decoding,
actual frames, packaged resources, or store/engine requirements. A green
named check cannot replace the scanner's own gate.

The helper uses Python 3's standard library; keep it beside
`compare_inventory.py`, `compare_preflight.py`,
`verify_inventory.py` and `verify_preflight.py`. It reads the single explicitly
supplied report or the fixed index and canonical JSON report leaves of the
supplied preflight directory; it never opens an asset or follows an original
root/path label, scans a workspace, or writes an output file. It assumes
trusted, quiescent local report files, not a sandbox for concurrent path
replacement. Linked input leaves (and linked preflight directories) are
refused. Sources must be complete and have no findings. The limits are 64
indexed roots, 20,000 requirements total, 1 MiB for the preflight index,
32 MiB for each report, 64 MiB total indexed report bytes, and 8 MiB for
the resulting ASCII-escaped JSON (both modes). Over-limit or invalid input,
including a status/index mismatch, returns **2** without draft output.
Exit **0** writes the deterministic manifest to stdout. An OS output
failure also returns 2 and may interrupt a write. The helper introduces no
new verification schema or scanner setting.

## Reproduce a public two-root smoke test

The [Toris Sprite Studio checkout](https://github.com/torisKR/toris-sprite-studio/tree/8c5b3d92f07f1329d7ca3a41794dee44cee644d4)
contains original synthetic demo sprites and actual product documentation
screenshots, not native-game production artwork. From a folder with neither
of the two output names below, using the installed command:

```sh
(
    set -e
    git clone https://github.com/torisKR/toris-sprite-studio.git sprite-studio-smoke
    git -C sprite-studio-smoke checkout --detach 8c5b3d92f07f1329d7ca3a41794dee44cee644d4
    mkdir sprite-smoke-reports
    cd sprite-studio-smoke
    toris-asset-doctor scan examples/lantern-fox --json > ../sprite-smoke-reports/demo.json
    toris-asset-doctor scan docs/images --json > ../sprite-smoke-reports/screenshots.json
)
```

Recorded with Asset Doctor 0.1.0 at
[6d0c4c0](https://github.com/torisKR/toris-asset-doctor/tree/6d0c4c016d0a1118679492ac7a6fc616d2eb9e93):

| Public input root | PNG records | Metadata bytes | Complete | Exit |
| --- | ---: | ---: | --- | ---: |
| `examples/lantern-fox` | 2 | 11,539 | true | 0 |
| `docs/images` | 3 | 484,001 | true | 0 |

Both scans had zero findings and left the checked-out files unchanged.
These are PNG header/metadata and advisory-budget results only, not an APK,
native-game build, graphics or release validation.
