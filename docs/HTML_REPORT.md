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

Each expanded findings group or metadata inventory with at least 20 rows
has a **Back to report summary** link after its last row. It returns to the
report title and focus; press Tab to reach the section links again. Short
sections do not add return links. This is navigation only: no findings or
records are hidden, reordered or limited. Return links are omitted in print.

A **Path note** identifies leading or trailing ASCII spaces (U+0020) in
individual path components, or zero-width spaces (U+200B). Component numbers
are 1-based, counting from the scan root; U+200B positions count raw Unicode
scalar values within that component, starting at 1. Consecutive positions are
shown as a range. A note is a display aid, not a new scan finding, and is
separate from the path text. Select only the path code to copy it; use the
JSON report for exact machine-readable names (HTML still shows its existing
escapes for control characters). Ordinary interior spaces and other Unicode
spacing or shaping characters are not annotated.
The same notes apply to [opt-in JPEG reports](JPEG.md).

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
