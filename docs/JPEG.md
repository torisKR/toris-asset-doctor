# Optional JPEG frame metadata

Run `toris-asset-doctor scan assets --jpeg` for an additive PNG and JPEG
header scan. The default scan remains PNG-only. Only regular files with a
literal ASCII case-insensitive `.jpg` or `.jpeg` extension are inspected as
JPEG; no format sniffing under other extensions.

## Read-only scope and limits

The JPEG header check reads the SOI and first supported non-hierarchical
frame header (ITU-T T.81, non-differential sequential, progressive and
lossless processes including arithmetic variants). It checks frame dimensions
and basic header structure. It skips ancillary metadata and table payloads
using bounded seeks, does not read or decode the entropy-coded scans, and does
not validate the entire image, tables, EXIF, color space or trailing data.
Dimensions are **encoded width and height**, not rotated for EXIF orientation.
For example, two JPEGs encoded at 1200 × 800 with EXIF orientation 1 and 6
both report 1200 × 800. An orientation-aware viewer may display the second
at 800 × 1200. The encoded side budget is unaffected.
PNG checks still inspect the signature/IHDR only, without CRC validation.
Frames needing DNL to supply height later, differential/hierarchical frames,
and unknown extension markers are unsupported. A reported frame header is
not proof that a JPEG decoder will accept the file or display the intended
image. Static WebP inspection is separately available with [`--webp`](WEBP.md); HEIC and other formats remain out of scope.

Inspection is capped **per file** at a 1 MiB maximum header offset, 1024
markers (including the frame marker), and 4096 extra fill bytes.
Directory-entry and depth limits still apply to the entire scan. Use a
trusted, quiescent project tree: the metadata checks are not a sandbox against
concurrent changes.

## Findings and CI

| Code | Meaning |
| --- | --- |
| `JPEG_HEADER_INVALID` | Invalid or truncated required signature/marker/frame fields. |
| `JPEG_HEADER_UNSUPPORTED` | A recognized but unsupported frame/marker or the height is deferred. |
| `JPEG_HEADER_LIMIT` | The bounded JPEG header inspection could not finish. This is an error, not a clean scan. |
| `JPEG_DIMENSION_LARGE` | Either encoded axis exceeds the 4096-pixel side budget. |
| `JPEG_DIMENSION_SMALL` | Either encoded axis is below the optional minimum side budget. |
| `JPEG_DIMENSION_MISMATCH` | Encoded width or height differs from the optional exact size. |
| `JPEG_FILE_LARGE` | Recognized JPEG file size exceeds the 8 MiB file budget. |
| `JPEG_PATH_CASE_COLLISION` | Observed paths match after ASCII case folding. |
| `JPEG_PATH_WINDOWS_INCOMPATIBLE` | Literal JPEG path is incompatible with ordinary Windows names, or its extension appears JPEG only after trailing dot/space trimming; those trimmed names are warned about, never inspected as JPEG. |

The existing non-regular entry, link, unsupported path, and I/O diagnostics
still apply. Both selected formats use the existing default thresholds:
4096 pixels on either encoded axis and 8 MiB per file (strictly greater,
equality allowed). These are advisory, not decoded-memory, importer, color,
GPU or platform limits. Both formats also support the [optional project budgets](BUDGETS.md).

Invalid or unsupported JPEG header findings yield exit **1** if the scan
otherwise completed. Header resource limits, I/O failures or incomplete
directory scans yield exit **2**, even when other assets were inventoried.
Exit **0** means complete and no findings, not necessarily a nonempty inventory.

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --json > image-preflight.json
toris-asset-doctor scan "My Game/Assets" --jpeg --html > image-preflight.html
```

Redirect reports outside the scanned folder. See the [offline HTML report guide](HTML_REPORT.md) for report privacy and preserving exit status. With `--jpeg --json` (without `--webp`), schema
version **3** adds `format` (`"png"` or `"jpeg"`) to each asset record,
including PNG records; dimensions are encoded and sizes are on-disk bytes.
The schema version remains 3 for empty/incomplete scans. Default PNG reports
still use schema 1. Explicit `--webp` selects schema 4 instead. See the [schema 3 contract](../schemas/jpeg-report.schema.json).
Text and offline HTML label the selected scope; HTML also labels each asset's
format. The mixed scan is metadata-only; no duplicate comparison is available
in this scope. Combining `--jpeg` with `--duplicates` is a usage error before
filesystem inspection.

The [build-input gate](BUILD_INPUTS.md) checks PNG-only by default. A nonempty
schema 3 inventory might contain only JPEGs. If adapting a PNG-presence
requirement to a mixed report, check explicitly for `format == "png"`.
Keep scan exit codes and diagnostics; write reports outside your source tree.
