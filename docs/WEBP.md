# Optional static WebP metadata

Run `toris-asset-doctor scan assets --webp` to add regular files with a
literal, ASCII case-insensitive `.webp` extension to the default PNG scan.
Add `--jpeg` separately if JPEG metadata is needed as well. There is no
format sniffing under other extensions. The default scan remains PNG-only.

## Supported subset and limits

The read-only metadata check supports normal static RIFF/WebP layouts:
simple files beginning with a lossy `VP8 ` or lossless `VP8L` chunk and
extended files beginning with `VP8X`. For extended static files, the
canvas dimensions must agree with the single encoded image header. VP8
dimensions use the encoded 14-bit values (scaling codes are not applied);
VP8L dimensions are 14-bit stored values plus one. The VP8X canvas
uses 24-bit stored values plus one and its area must fit in 32 bits.
Reserved VP8X bits and future extension fields are ignored as required
for readers. Unrecognized VP8 versions are unsupported; a nonzero VP8L
version is invalid under the lossless bitstream specification.

Animated WebP is **not inventoried**. An animation declaration or ANMF
frame yields an unsupported-layout warning, not a validated animation.
The check does not read nested frame data, timing, offsets, frame counts,
looping, animated dimensions, or animation playback.

The RIFF size must be even, within the documented maximum (whole file
no larger than 4 GiB minus 2 bytes), and agree with the observed file
envelope. A longer declared envelope is truncated. This strict
preflight declines trailing bytes as unsupported, not universally
invalid: the specification permits readers to ignore such data.
Inspect at most **128 top-level chunks per file**, with checked envelope
lengths and zero padding on odd chunks. Only fixed headers/padding are
read; compressed pixels and optional metadata payloads are skipped using
absolute, bounded seeks. The parser accepts the normal simple first
image chunk and extended first VP8X chunk layouts, not every possible
container layout. It checks dimension-relevant static chunk order and
does not validate consistency of optional metadata feature flags.

A successful metadata record does **not** establish that the file fully
decodes, that its alpha/ICC/EXIF/XMP data is valid, that EXIF orientation
was applied, that a texture importer supports it, or that it meets a
GPU/platform requirement. Encoded width and height and observed file
length are reported. Use your image decoder for complete validation.
Use a trusted, quiescent project tree; existing entry/depth, regular-file
and path restrictions apply.

## Findings and project budgets

| Code | Meaning |
| --- | --- |
| `WEBP_HEADER_INVALID` | Required RIFF, chunk or dimension fields are malformed or truncated. |
| `WEBP_HEADER_UNSUPPORTED` | Static layout outside the supported subset, animated declaration/frame, trailing data or an unsupported VP8 version. |
| `WEBP_HEADER_LIMIT` | The per-file chunk cap was reached. The scan is incomplete, exit 2. |
| `WEBP_DIMENSION_LARGE` | Encoded axis exceeds the selected side budget. |
| `WEBP_DIMENSION_SMALL` | Encoded axis is below the optional minimum side budget. |
| `WEBP_DIMENSION_MISMATCH` | Encoded width or height differs from the optional exact size. |
| `WEBP_FILE_LARGE` | Observed on-disk file length exceeds the selected file-byte budget. |
| `WEBP_PIXEL_COUNT_LARGE` | Encoded width × height exceeds an optional pixel-count budget. |
| `WEBP_DIMENSION_MISALIGNED` | Encoded dimensions have a remainder against the optional rectangular alignment rule. |
| `WEBP_ASPECT_RATIO_MISMATCH` | Encoded dimensions do not match the optional exact width-to-height ratio. |
| `WEBP_PATH_CASE_COLLISION` | Distinct observed WebP relative paths match after ASCII case folding. |
| `WEBP_PATH_WINDOWS_INCOMPATIBLE` | Literal relative WebP name is incompatible with ordinary Windows naming, or extension would become WebP only after trailing dot/space trimming. |

Existing skipped-link/non-regular/path/I/O findings still apply. Invalid or
unsupported headers are warnings (exit 1 when otherwise complete); they
do not create a metadata record. I/O and resource failures remain
incomplete (exit 2). Opt-in [budgets](BUDGETS.md), alignment and aggregate
file-byte checks use only selected successfully inventoried metadata.
A completed empty inventory can exit 0 unless `--require-assets` is
used. It requires at least one successfully inventoried record of any
selected format, not necessarily WebP. Whole-inventory presence and
aggregate findings do not turn incomplete results into success.

```sh
toris-asset-doctor scan "My Game/Assets" --webp --json
toris-asset-doctor scan "My Game/Assets" --webp --jpeg --require-assets --html > image-preflight.html
```

Redirect reports outside the scanned folder. The `--webp` flag selects
[JSON schema 4](../schemas/webp-report.schema.json), including when
`--jpeg` is combined with it. It adds `selected_formats` in fixed order
(`["png","webp"]` or `["png","jpeg","webp"]`) and a `format` field on
every asset. Selection is explicit even when a scan is empty, missing
or incomplete. Default PNG-only JSON remains schema 1, and `--jpeg`
without `--webp` still uses schema 3. No duplicate-content inspection is
added. The text and [offline HTML reports](HTML_REPORT.md) identify the
selected scope, and HTML includes only selected format cards with exact
counts and file-byte sums, even for zero-record formats or partial scans.

## Primary specifications

- [Google WebP Container Specification](https://developers.google.com/speed/webp/docs/riff_container):
  file/chunk envelopes, simple and extended forms, VP8X and animation.
- [Google WebP Lossless Bitstream Specification](https://developers.google.com/speed/webp/docs/webp_lossless_bitstream_specification):
  section 3, RIFF and image header.
- [VP8 Data Format and Decoding Guide (RFC 6386)](https://datatracker.ietf.org/doc/html/rfc6386#section-19.1):
  uncompressed keyframe header, linked by Google's container specification.

The tests use tiny original synthetic WebP fixtures and metadata-only
envelopes, not production artwork. The optional fixture generator uses
Pillow with WebP support; the CLI itself has no third-party Rust
dependency.
