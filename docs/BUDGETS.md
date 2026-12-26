# Choose per-image project budgets

Games and apps have different artwork, download and package-size budgets.
The default scan keeps its existing advisory checks:

- An encoded side greater than 4096 pixels.
- An on-disk file larger than 8 MiB (8388608 bytes).
- No pixel-count limit.

Override either default or opt into a third independent threshold. For
example, review each image over a 2048-pixel side, 2 MiB on disk, or 1048576
encoded pixels, in a mixed PNG/JPEG asset folder:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --max-edge-pixels 2048 --max-file-bytes 2097152 --max-image-pixels 1048576 --json
```

| Option | Accepted value (inclusive) | What triggers a warning |
| --- | --- | --- |
| `--max-edge-pixels N` | 1–4294967295 | Width **or** height greater than N. |
| `--max-file-bytes N` | 1–18446744073709551615 | On-disk bytes greater than N. |
| `--max-image-pixels N` | 1–18446744073709551615 | Width × height in encoded pixels greater than N. |

Pass positive decimal integers without signs, separators, suffixes or
fractions. Equality is allowed; an image may exceed more than one budget.
Omit each option independently to keep its default. These options apply to
all successfully inventoried formats (PNG by default, plus JPEG with
`--jpeg`). They do not add format support, change which directories are
scanned, or alter the entry/depth caps.

The existing PNG/JPEG `*_DIMENSION_LARGE` and `*_FILE_LARGE` warning
codes are reused with the selected threshold in the message.
`--max-image-pixels` adds `PNG_PIXEL_COUNT_LARGE` or
`JPEG_PIXEL_COUNT_LARGE` only when selected and exceeded. JSON keeps its
existing structure (schema 1 for PNG only, schema 3 for mixed scans);
text and offline HTML include the same findings. Keep the command's
chosen flags with exported reports if you need to reproduce or audit a
scan: the report does not contain a separate budget configuration field.

These are **review thresholds**, not engine limits, platform certification,
decoded-pixel or GPU-memory estimates. JPEG dimensions are encoded, not
EXIF-oriented. File bytes are metadata from disk, not installed size;
width × height describes the encoded pixel count, not decompression,
texture format, mipmaps, or actual runtime memory usage.

Exit codes are unchanged: 0 = completed without findings (possibly an empty
inventory), 1 = completed with findings, 2 = invalid or incomplete scan.
A higher threshold never turns an incomplete scan into success. Invalid
or repeated budget options fail with exit 2 before scanning, even with
`--json`. See the [build input guide](BUILD_INPUTS.md) for a CI workflow.
