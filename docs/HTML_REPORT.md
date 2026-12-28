# Review a scan in a browser, offline

Asset Doctor can print an HTML view of a scan instead of terminal text.
It uses the same scan, metadata, findings and exit codes as the text and
JSON reports. The report is a single document with no script, asset
previews, external resources or network requests.

## Save a fresh report

After [installing from source](../README.md#install-from-source-then-scan-your-own-assets),
replace the example path with your actual asset directory. Quote paths with
spaces. Keep the report outside the scanned tree, and use a fresh output
directory so an old report cannot be mistaken for a new one.

This POSIX shell script or CI step keeps standard output (HTML) and standard
error (diagnostics) separate and exits with the scan's status. It does not
open a browser or upload anything.

```sh
output="asset-doctor-report"
mkdir "$output" || exit 2
status=0
toris-asset-doctor scan "My Game/Assets" --html > "$output/report.html" \
    2> "$output/diagnostics.txt" || status=$?
printf 'Asset Doctor exit: %s\n' "$status" >&2
exit "$status"
```

Do not redirect the report into the asset directory: the shell creates the
output file before Asset Doctor begins. The CLI itself does not write files.
A nonzero status should not be ignored just because an HTML file is present.

| Asset Doctor exit | What the report means |
| --- | --- |
| 0 | Complete, no findings. Check the PNG count as an empty inventory also exits 0. |
| 1 | Complete with one or more findings; review and resolve as appropriate. |
| 2 | Incomplete, invalid input, or report-output failure. A partial report is not a clean scan. |

Argument errors, a missing command, or a shell/output failure can leave
the HTML file empty or truncated; inspect the exit status and diagnostics
before opening it. Shell failures may have a nonzero status outside the
CLI's documented exit codes.

Open a successfully written `report.html` as a local file in your browser.
The summary, severity groups and metadata inventory use ordinary links and
expand/collapse controls that also work by keyboard. The entire scan result
is already in the file; the controls do not start another scan.

The report follows your browser or operating system's light or dark appearance
preference automatically when viewed on screen. There is no theme setting,
additional command flag, script, or dependency. Print uses the original light
palette, regardless of the screen appearance, so the report stays suitable for
paper. Appearance does not change the scan result, findings or exit status.

Under the summary links, **Observed metadata by format** shows the exact count,
summed file metadata lengths (bytes) and summed encoded pixel area (width ×
height per record) for PNG records and, only with `--jpeg`, JPEG records;
with `--webp`, successfully read static WebP records. Selected formats with no
metadata records show zero for all three values rather than disappearing.
Only successfully read headers are included, even when there are budget or
portability findings; malformed, skipped or unread headers are not counted.
An incomplete scan totals the observed subset only. File bytes are not the
size of all files in the directory, unique or allocated disk storage, or a
packaged build. Encoded pixels are not a decoded or GPU memory estimate.
The per-format pixel totals help compare image area with file size; they
sum to the observed whole-inventory pixel total shown when
`--max-total-image-pixels` is configured, without adding a rule or finding.

When effective policy or traversal settings differ from the defaults, or
`--require-assets` is enabled, the **Configured scan settings** panel lists
the actual parsed option values, including always-on edge/file and traversal
limits. Selected optional rules appear with their canonical CLI values;
unlisted optional rules are off. Formats remain in the report summary.
The panel does not include the root or raw command line, and an incomplete
scan shows these as settings, not proof that each check ran. Whole-inventory
byte, encoded-pixel, count and required-asset/selected-format findings still
require completion. With `--require-format`, the panel displays the single
effective lowercase format value; incomplete scans show the requirement
without asserting that it is absent.
When the total-file-byte rule is enabled, the settings panel also shows
the actual observed file-byte total beside its configured maximum, even
when this rule is not exceeded. It sums file lengths for each successfully
inventoried selected path, not unique disk storage or installed size.
Incomplete reports show an observed subtotal with no final total-budget
result, even if that subtotal already exceeds the maximum.
When the total-pixel rule is enabled, the settings panel also shows the
actual observed encoded-pixel total beside its configured maximum, even
when this rule is not exceeded. It sums each successfully inventoried
selected path, not decoded or GPU memory. Incomplete reports show an
observed subtotal with no final total-budget result; the finding requires
a completed scan. Default settings, explicitly equivalent defaults and
format-only selection do not add the settings panel. Text and JSON output
do not change.

When findings are present, **Observed findings by code** above the detail
groups counts each reported finding, separately for errors and warnings.
Within each severity, higher counts come first; ties use code order. This
helps prioritize recurring rule violations without scanning every path.
Counts are finding records, not unique files: one asset can have multiple
findings, and scan-root findings are included. Incomplete scans summarize
only the observed subset. No detail rows are hidden, reordered, or changed by
this summary; the original path-ordered groups remain below it.

The **Finding codes** summary link appears only in reports with findings.
It jumps directly to the code-summary heading, bypassing the metadata cards
and focusing that heading. Tab moves on to the first details control; Shift+Tab
returns to the link. The existing error, warning and inventory links retain
their order and behavior. The extra navigation link is omitted in print;
the code totals themselves remain visible.

Each expanded findings group or metadata inventory with at least 20 rows
has a **Back to report summary** link after its last row. It returns to the
report title and focus; press Tab to reach the section links again. Short
sections do not add return links. This is navigation only: no findings or
records are hidden, reordered or limited. Return links are omitted in print.

When at least 20 metadata records were read across two or more groups,
**Observed metadata by top-level folder** in the inventory shows up to five
groups by summed file lengths, largest first. Each record is attributed
only to its first relative directory or, if directly in the scan root, to
the separate root-files group. Group names are literal and case-sensitive;
ties sort root first, then by literal folder name. Any remaining groups
(including root if it is not in the top five) have their own combined
count and byte sum. This is a bounded overview of observed metadata, not
all directory entries, physical disk usage or a new finding. Incomplete
reports show only the observed subset. The complete path-ordered inventory
remains below it and is not regrouped.

When more than five metadata records were read, expand **Largest metadata
records** in the inventory for two lists: the five largest files by metadata
bytes and the five largest encoded pixel areas (width × height). Both lists
rank descending by their exact numeric values, with relative path order
breaking ties. Each file-byte-ranked row also shows the encoded dimensions
and pixel area; each pixel-area-ranked row also shows the file size in bytes.
The extra context helps compare stored size and encoded area without locating
the same asset in the full inventory. Neither list changes its ranking metric
or order. PNG, opt-in JPEG and opt-in static WebP records share the rankings;
incomplete reports rank the observed subset only. Malformed headers without
a metadata record do not appear in the lists. The original full inventory below stays
ordered by relative path. These rankings are a triage aid, not additional
warnings or an estimate of memory after decoding. The lists are optional and
initially collapsed, and can be opened with Enter or Space. Each ranked path
has a **View in inventory** link to its exact row in the full inventory,
including when the row appears in both rankings. The links use document-local
numeric row IDs, not file links or filename-derived IDs. In Chromium the
native fragment opens a collapsed inventory and focuses the matching row;
Shift+Tab returns to the inventory disclosure control. Only ranked records
receive row targets (at most ten), with no added sequential tab stops in the
inventory. Printing retains the ranked paths and values but omits the link
action labels, instructions and row-focus highlight.

A **Path note** identifies leading or trailing ASCII spaces (U+0020) in
individual path components, or zero-width spaces (U+200B). Component numbers
are 1-based, counting from the scan root; U+200B positions count raw Unicode
scalar values within that component, starting at 1. Consecutive positions are
shown as a range. A note is a display aid, not a new scan finding, and is
separate from the path text. When a ranked path has a note, the corresponding
link's accessible name also includes that existing visible explanation so
otherwise confusable paths can be distinguished without relying on invisible
characters being announced. Select only the path code to copy it; use the
JSON report for exact machine-readable names (HTML still shows its existing
escapes for control characters). Ordinary interior spaces and other Unicode
spacing or shaping characters are not annotated.
The same notes apply to [opt-in JPEG reports](JPEG.md) and [opt-in static WebP reports](WEBP.md).

## Scope and sharing

The report contains relative asset paths, PNG header dimensions and file sizes,
and findings. Even without image pixels or an absolute scan root, filenames
can disclose project details. Share the document only with people who may see
those details.

This is header and metadata review, not full PNG decoding, CRC validation,
GPU-memory estimation, engine import, packaging, or platform certification.
Asset Doctor does not modify the artwork. Use the existing entry and depth
limits when a folder is too broad; an incomplete report only shows the observed
subset.

Use `--json` instead when a CI job needs machine-readable output.
The `--html` and `--json` options cannot be combined.

## Regression checks for contributors

CI builds with the minimum supported Rust (1.85.0); a separate Ubuntu 24.04
job opens real generated local reports in Chromium. On Linux x86_64 with
Python 3.12 and the required browser system libraries already installed, run
the same browser harness after building the release executable:

```sh
cargo +1.85.0 build --release --locked --offline
bash .github/scripts/check-html-browser.sh
```

Setup downloads hash-locked Python wheels and a version- and SHA-256-pinned
Chrome for Testing headless shell into a temporary directory. The tests then
open synthetic file:// reports at narrow and wide viewports, checking findings,
metadata, keyboard use, literal paths and path notes, no page requests beyond
the local document, and an unchanged asset tree. No project artwork is used.
The hosted regression is separate from the native scanner checks.

For manual comparison against a release from before path notes were added,
`python tests/html_path_note.py --baseline OLD_CLI` also checks JSON/text and HTML
byte parity (with the new note paragraphs removed). This optional historical
comparison is not required by the ongoing CI gate.
