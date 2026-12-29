# Choose per-image project budgets

Games and apps have different artwork, download and package-size budgets.
The default scan keeps its existing advisory checks:

- An encoded side greater than 4096 pixels.
- An on-disk file larger than 8 MiB (8388608 bytes).
- No minimum encoded side or pixel-count limit.

Override either default or opt into additional independent thresholds. For
example, review each image over a 2048-pixel side, 2 MiB on disk, or 1048576
encoded pixels, in a mixed PNG/JPEG asset folder:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --max-edge-pixels 2048 --max-file-bytes 2097152 --max-image-pixels 1048576 --json
```

| Option | Accepted value (inclusive) | What triggers a warning |
| --- | --- | --- |
| `--max-edge-pixels N` | 1–4294967295 | Width **or** height greater than N. |
| `--min-edge-pixels N` | 1–4294967295 | Width **or** height less than N (opt-in). |
| `--max-file-bytes N` | 1–18446744073709551615 | On-disk bytes greater than N. |
| `--max-image-pixels N` | 1–18446744073709551615 | Width × height in encoded pixels greater than N. |

Pass positive decimal integers without signs, separators, suffixes or
fractions. Equality is allowed; an image may exceed more than one budget.
Omit each option independently to keep its default. These options apply to
all successfully inventoried formats (PNG by default, plus JPEG with
`--jpeg` and static WebP with `--webp`). They do not add format support, change which directories are
scanned, or alter the entry/depth caps.

The existing PNG/JPEG `*_DIMENSION_LARGE` and `*_FILE_LARGE` warning
codes are reused with the selected threshold in the message.
`--max-image-pixels` adds `PNG_PIXEL_COUNT_LARGE` or
`JPEG_PIXEL_COUNT_LARGE` or `WEBP_PIXEL_COUNT_LARGE` only when selected and exceeded. WebP also uses corresponding dimension and file-size codes. JSON keeps the selected structure (schema 1 for PNG only, schema 3 with JPEG only opt-in, schema 4 when WebP is selected);
text and offline HTML include the same findings. Text and JSON reports
do not contain a separate budget configuration field: keep the chosen
command flags when you need to reproduce or audit a scan. HTML reports
with non-default effective settings (including traversal limits or
`--require-assets`) also list their configured option values. Default
or explicitly equivalent settings leave the HTML report unchanged.

## Optional minimum encoded side

For a folder with a project-specific minimum icon or texture size, use
`--min-edge-pixels N` to review images whose encoded width or height is
strictly less than N. This option is off by default. For example, a
128 × 256 image passes a minimum of 128, while 128 × 64 and 64 × 64
each receive one minimum-side warning:

```sh
toris-asset-doctor scan "My Game/Icons" --min-edge-pixels 128 --webp --require-assets --json
```

The selected minimum cannot exceed the effective maximum side budget,
including the default maximum of 4096. If needed, explicitly set a
larger `--max-edge-pixels`. A reversed range is invalid usage (exit 2
before scanning, regardless of flag order). Equality at either
threshold passes that rule. An image can have one side below a valid
minimum and the other above a valid maximum, in which case both
findings are kept. Minimum-side warnings use `PNG_DIMENSION_SMALL`,
`JPEG_DIMENSION_SMALL`, or `WEBP_DIMENSION_SMALL` and apply only to
successfully inventoried selected metadata.

This is an encoded-dimension review, not pixel-density or upscaling
quality, visual content, EXIF-oriented display size, icon certification,
GPU memory or importer compatibility. A partial scan can report small
observed images, but it remains incomplete (exit 2), and complete-only
inventory/aggregate rules remain unchanged. JSON schema is unchanged.

## Optional minimum inventory count

For a required input folder expected to contain at least a known number of
images, choose `--min-assets N` instead of `--require-assets`. This can catch
accidentally omitted export files before an app or game build, even when its
asset folder is not empty:

```sh
toris-asset-doctor scan "My Game/Sprites" --min-assets 12 --webp --json
```

N is a positive ASCII decimal integer from 1 to 20000 and cannot exceed the
effective `--max-entries` limit. The minimum counts successfully inventoried
metadata records from all selected image formats together (PNG by default,
plus JPEG and/or static WebP if opted in). Each selected successful path is
one record; identical contents at different paths still count separately.
Unselected formats, skipped entries and malformed headers without metadata
do not count. A completed scan with fewer than N records adds one
`ASSET_INVENTORY_SMALL` warning at the scan root, including the observed count,
selected scope and minimum. Equality passes this rule; other findings still
apply. This checks the count, not whether particular assets are present or
complete images decode successfully.

`--min-assets` and `--require-assets` cannot be combined, even when N is 1.
The earlier flag retains its `ASSET_INVENTORY_EMPTY` finding for empty
completed inventories. Both rules are off by default. A repeated option,
invalid threshold, impossible minimum above the entry cap, or combination
with `--require-assets` is invalid usage (exit 2 before scanning). A partial
scan cannot establish the total inventory size, so it stays exit 2 with no
minimum-count finding, regardless of its observed subtotal. HTML reports
list the configured minimum beside the usual observed metadata count;
JSON schema and default reports are unchanged.

## Optional maximum inventory count

For a folder expected to contain no more than a known number of exported
images, use `--max-assets N`. It can flag a completed inventory with unexpected
extra files, rather than assuming the export count is correct:

```sh
toris-asset-doctor scan "My Game/Sprites" --max-assets 12 --webp --json
toris-asset-doctor scan "My Game/Sprites" --min-assets 12 --max-assets 12 --webp --json
```

Like `--min-assets`, N is a positive ASCII decimal integer from 1 to 20000
and cannot exceed the effective `--max-entries` limit. The maximum counts
successfully inventoried metadata records from all selected image formats
combined, once for each successful path. Identical contents at different
paths count separately; this is a count policy, not duplicate detection.
Unselected formats, skipped entries and malformed headers without metadata
do not count. A completed inventory strictly above N adds one
`ASSET_INVENTORY_LARGE` warning at the scan root, including the observed count,
format scope and configured maximum. Equality or a lower count passes this
rule; an empty completed inventory passes the upper bound alone.

Both optional bounds may be used together for an inclusive range. The minimum
cannot exceed the maximum; equal bounds express an exact count without
asserting which individual assets are present. Alternatively, combine
`--max-assets` with `--require-assets` for a nonempty inventory capped at N;
`--min-assets` and `--require-assets` remain mutually exclusive. Invalid,
repeated or contradictory count limits fail before scanning (exit 2).
A partial scan still cannot establish the final inventory size, so it exits 2
and does not emit an upper- or lower-count finding even if its observed
subtotal already exceeds the maximum. HTML lists the configured upper bound
in the settings panel. JSON schema, defaults and other findings are unchanged.

## Optional selected-format requirement

A mixed-format folder can pass the ordinary nonempty/count checks even if
one expected format was never exported. To require at least one successful
metadata record of a particular selected format:

```sh
toris-asset-doctor scan "My Game/UI" --require-format png --json
toris-asset-doctor scan "My Game/Backgrounds" --jpeg --require-format jpeg --json
toris-asset-doctor scan "My Game/Textures" --webp --require-format webp --json
```

`--require-format F` accepts exactly one lowercase value: `png`, `jpeg`
(including both .jpg and .jpeg file extensions) or `webp` (static WebP only).
PNG is always selected; JPEG and WebP must be selected explicitly with
`--jpeg` and `--webp` respectively. The requirement never changes the scan
scope. Repeated, unsupported, missing or unselected values fail before
scanning (exit 2).

A completed inventory with zero successfully inventoried metadata records of
the required format adds one `ASSET_REQUIRED_FORMAT_MISSING` root warning
(exit 1), even if other selected formats have records. A matching successful
record satisfies this rule regardless of other warnings; malformed headers,
unsupported animation, skipped entries and unselected data do not count.
This checks format presence, not image decodability or the presence of a
specific filename.

The rule can coexist with `--require-assets`, `--min-assets`, `--max-assets`
and image budgets. For example, an empty inventory with `--require-assets`
and `--require-format png` reports both distinct requirement warnings.
The existing conflict between `--min-assets` and `--require-assets` still
applies. An incomplete scan does not establish absence and remains exit 2
without a final selected-format finding. HTML lists the effective requirement
in the settings panel. JSON schema, default output and other checks are
unchanged.

## Optional complete-inventory file-byte budget

For a project asset folder, review the sum of on-disk bytes of successfully
inventoried images. For example, check a 50 MiB (52428800 bytes) budget
across selected PNG and JPEG metadata:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --max-total-file-bytes 52428800 --require-assets --json
```

`--max-total-file-bytes N` accepts a positive decimal integer from
1 through 18446744073709551615. Equality passes. If the completed scan's
sum exceeds N, the report adds one `ASSET_TOTAL_FILE_BYTES_LARGE`
warning at the scan root (empty path in JSON). This option is off by
default and independent of the other per-image budgets. No new JSON
fields are needed.

The sum counts each successfully inventoried file path, including
duplicate content and separate hard-link paths if inventoried. It is
not a unique-content disk-usage measure. Invalid headers, excluded
formats, skipped directories and all other files do not contribute.
It describes only the selected root and file formats, not the entire
app package, archive, download, decoded image memory or installed size.
Existing findings still apply. An incomplete scan remains exit 2 and
does not receive an aggregate finding, even if its observed subset
already exceeds the budget. Use `--require-assets` separately if a
completed empty inventory should also be a finding.

## Optional selected-format file-byte budget

When an app's compressed background photos or game texture sheets share a root
with other art, cap one selected format without budgeting all the others:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --max-format-total-file-bytes webp:10485760 --json
```

`--max-format-total-file-bytes FORMAT:N` takes one lowercase `png`, `jpeg` or
`webp`, a colon, and a positive ASCII decimal u64 byte limit (1 through
18446744073709551615). Leading zeroes are accepted. Repeating this option is
invalid, even for another format. PNG is always selected; JPEG and WebP must
be explicitly selected with `--jpeg` or `--webp`, in either argument order.
The budget never enables a format. A completed inventory whose exact sum of
successful metadata file lengths for that format exceeds N adds one
`ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE` root warning (empty JSON path).
The calculation widens the total beyond u64 when needed.

Equality passes. A selected format with zero successful records totals zero
and passes this rule; use `--require-format` if presence also matters. The
whole-inventory `--max-total-file-bytes` and per-image byte threshold remain
independent. Copies and separate hard-link paths count once per inventoried
path; invalid or unsupported headers, excluded/pruned files, and nonmatching
formats do not contribute. This is not a measure of unique disk storage,
app package size, decoded image memory, installed size or GPU memory.

Incomplete scans remain exit 2 without a selected-format aggregate warning,
even if the observed subset already exceeds N. The optional HTML settings
panel shows the selected format and normalized limit, and its exact observed
total or incomplete subtotal with no final budget result. Defaults and JSON
schema are unchanged.

## Optional complete-inventory encoded pixel budget

Individually acceptable images can collectively exceed a project's
chosen image-area budget. For example, 100 images of 1024 × 1024 pixels
have a combined encoded area of 104857600 pixels, independent of their
file lengths. Check a selected texture folder with:

```sh
toris-asset-doctor scan "My Game/Textures" --webp --jpeg --max-total-image-pixels 104857600 --require-assets --json
```

`--max-total-image-pixels N` accepts a positive decimal integer from
1 through 18446744073709551615. Equality passes. A completed scan
whose sum of inventoried width × height exceeds N adds one
`ASSET_TOTAL_IMAGE_PIXELS_LARGE` warning at the scan root (empty JSON
path). The total is calculated exactly, even above the largest accepted
threshold. This rule is independent of per-image pixel counts and total
file bytes, and off by default.

The sum counts each successfully inventoried selected metadata path,
including copies or separate hard-link paths if inventoried. Excluded
formats, pruned directories, invalid or unsupported headers and all
other files are not counted. It is not a measure of unique images,
decoded pixels, EXIF-oriented display, texture format, mipmaps,
GPU memory or actual runtime/importer limits.

An incomplete scan remains exit 2 and does not get a total-pixel finding,
even when the observed subset already exceeds N. Empty completed
inventories total zero; use `--require-assets` separately if needed.
JSON schema is unchanged. The normalized configured value also appears
in opt-in HTML settings, with an incomplete-scan qualification when needed.

## Optional dimension alignment

For a folder of regular-grid sprite sheets, or artwork that follows a
project-specific dimension alignment rule, select the intended cell or block
size. For example, check whether each inventoried image's encoded width is a
multiple of 16 pixels and its encoded height is a multiple of 8 pixels:

```sh
toris-asset-doctor scan "My Game/Sprite Sheets" --dimension-multiple 16x8 --require-assets --html > sprite-grid-report.html
```

Use two positive decimal integers (1–4294967295 each) separated by lowercase
`x`; no sign, suffix, fraction, spaces or extra separator. A square or
rectangular size is allowed. An image exactly equal to the cell size or
containing an exact integer number of cells along both axes passes this
check. An image with a remainder on either axis receives one
`PNG_DIMENSION_MISALIGNED`, `JPEG_DIMENSION_MISALIGNED`, or `WEBP_DIMENSION_MISALIGNED` warning,
including both remainders. This rule is independent of the size thresholds
above and is off by default. In the example, `--require-assets` also reports
a completed empty inventory; omit that flag if an empty folder is expected.

Select only the folder of assets expected to follow this rule. Many valid
textures are non-power-of-two or not block-aligned; there is no universal
alignment requirement. This is a simple encoded-dimension divisibility
check for a grid without margins/gutters, not proof of correct sprite
positions, texture compression, engine import, animation or GPU support.

## Optional uniform-grid capacity

If a project's regular-grid tileset or sprite-sheet loader budgets a maximum
number of slots per sheet, combine the existing cell dimensions with a
positive decimal maximum:

```sh
toris-asset-doctor scan "My Game/Sprite Sheets" --dimension-multiple 16x8 --max-grid-cells 64 --json
```

`--max-grid-cells N` requires `--dimension-multiple WIDTHxHEIGHT` and accepts one
positive decimal u64 (1–18446744073709551615), in either option order.
For each successfully inventoried selected image aligned to both axes, the
scanner computes the exact integer product
`(encoded_width / cell_width) × (encoded_height / cell_height)`.
A 128 × 64 sheet aligned to 16 × 8 cells has 8 × 8 = 64 potential slots and
passes the example limit; a 144 × 64 sheet has 9 × 8 = 72 and receives
one `ASSET_GRID_CELL_COUNT_LARGE` warning. Equality passes and a rectangular
cell size is allowed.

A misaligned image receives its existing alignment warning instead; the
scanner does not round down, guess margins or invent a partial slot count.
Only observed selected PNG, JPEG and static WebP metadata participates.
On an incomplete scan, already observed aligned records can still warn,
but the scan exits 2 and is not a complete-folder verdict.
This is a project-specific uniform-grid **capacity**, not an actual number
of sprites or animation frames. No pixel decoding, transparency checks,
atlas parsing, gutter/margin detection or engine certification is performed.
Other size, filename and format policies remain independent. The HTML
settings panel shows the active limit, and the JSON schema is unchanged.

## Optional encoded aspect ratio

For an icon folder that should be square or a background folder that
should use a specific width-to-height ratio, select the expected ratio:

```sh
toris-asset-doctor scan "My Game/Backgrounds" --webp --jpeg --aspect-ratio 16:9 --json
```

`--aspect-ratio WIDTH:HEIGHT` accepts two positive decimal integers
from 1 to 4294967295 separated by a colon. Signs, suffixes, decimals,
spaces, or extra separators are invalid. Terms need not be reduced:
16:9 and 32:18 express the same rule. An encoded 16 × 9, 320 × 180
or 1280 × 720 image passes; a 32 × 9 or 9 × 16 image does not.

This rule compares exact integer cross-products (no floating-point
tolerance) on each successfully inventoried PNG, JPEG or static WebP.
A mismatch adds one `PNG_ASPECT_RATIO_MISMATCH`,
`JPEG_ASPECT_RATIO_MISMATCH` or `WEBP_ASPECT_RATIO_MISMATCH` warning
with the encoded dimensions and requested ratio. This option is off
by default; select only folders expected to follow the rule.

Aspect ratio and `--dimension-multiple` are independent. Divisibility
by 16 on width and 9 on height does not imply a 16:9 ratio (32 × 9
passes alignment, not ratio). This is not an EXIF-oriented display
ratio, visual crop/safe-area review, animation frame layout, GPU or
importer limit. The report schema is unchanged. An incomplete scan
may still report mismatches for its observed metadata records but
remains exit 2; whole-inventory presence and aggregate policies retain
their existing complete-only behavior.

## Optional exact encoded dimensions

Use `--exact-dimensions WIDTHxHEIGHT` when a folder should contain
assets exported at one specific size, such as 64 × 32 pixel tiles:

```sh
toris-asset-doctor scan "My Game/Tiles" --exact-dimensions 64x32 --webp --require-assets --json
```

Each axis is a positive ASCII decimal integer from 1 to 4294967295,
separated by lowercase `x`. Signs, spaces, suffixes, fractions, and
extra separators are invalid. Width and height are ordered, not
interchangeable: 64 × 32 passes, while 32 × 64, 128 × 64, and 64 × 31
do not. A mismatch on either or both axes adds one
`PNG_DIMENSION_MISMATCH`, `JPEG_DIMENSION_MISMATCH`, or
`WEBP_DIMENSION_MISMATCH` warning with the observed and requested sizes.

This opt-in rule checks successfully inventoried selected image metadata.
It is independent of `--aspect-ratio`, `--dimension-multiple`, and the
minimum/maximum size budgets. For example, 128 × 64 passes a 2:1 ratio
and 64x32 alignment but not a 64x32 exact-size rule. A matching exact
size can still exceed a selected budget, and deliberately different
policy targets are evaluated as separate findings; the existing
minimum/maximum range validation is unchanged. Select only folders
intended to use one export size.

This is an encoded-size check, not EXIF-oriented dimensions, resampling
quality, sprite content, importer compatibility, or app-store
certification. The report schema is unchanged. An incomplete scan
remains exit 2 and may report mismatches for observed records; the
complete-only presence and total-byte rules are unchanged. No assets
are modified.

## Optional power-of-two encoded sides

For a folder of textures intended to follow a power-of-two size policy, opt
into `--power-of-two` (no value required):

```sh
toris-asset-doctor scan "My Game/Textures" --power-of-two --webp --require-assets --html > texture-report.html
```

Both encoded axes must independently be powers of two: 1, 2, 4, 8, 16,
32, and so on. Rectangular 256 × 512 and 1 × 64 images pass; 192 × 512
and 256 × 300 do not. A mismatch on one or both axes adds exactly one
`PNG_DIMENSION_NOT_POWER_OF_TWO`, `JPEG_DIMENSION_NOT_POWER_OF_TWO`, or
`WEBP_DIMENSION_NOT_POWER_OF_TWO` warning per successfully read selected
image. With no `--power-of-two`, this rule is off and existing reports
are unchanged. The HTML settings panel lists the enabled flag.

This rule is independent of alignment, aspect ratio, exact size and all
size budgets. For example, 96 × 64 passes 16x16 alignment but not this
power-of-two rule. Some valid assets are intentionally non-power-of-two;
use this flag only for folders where your project requires it. This is
not a claim about GPU or engine compatibility, texture sampling, mipmaps,
compression, EXIF-oriented dimensions or decoded pixels. The report
schema is unchanged; partial scans may warn on observed records but
still exit 2. Complete-only presence and total-budget checks are unchanged.

## Optional ASCII lowercase relative paths

If your project uses a lowercase naming convention for exported textures,
sprite sheets or icons, opt into `--lowercase-paths` (no value required):

```sh
toris-asset-doctor scan "My Game/Textures" --lowercase-paths --webp --require-assets --json
```

Each successfully inventoried selected image whose relative path contains any
uppercase ASCII letter (A–Z) receives one `PNG_PATH_ASCII_UPPERCASE`,
`JPEG_PATH_ASCII_UPPERCASE` or `WEBP_PATH_ASCII_UPPERCASE` warning. The
rule examines the relative directory components, filename and literal
extension together. For example, `UI/icon.png`, `icon.PNG` and
`Hero.png` warn, while `ui/icon.png` passes. The supplied scan root's
own name is not part of the relative path. Unicode letters and other
characters are left as they are; this is not an ASCII-only path policy,
Unicode lowercase test, normalization or an engine/platform requirement.

This is independent of the existing case-collision and Windows-name checks.
A lone uppercase path can warn even when no case collision exists. The tool
does not rename paths, rewrite project references or inspect extra files;
review changes carefully in your project. Invalid, skipped and unselected
entries without metadata are not checked by this opt-in convention.
An incomplete scan may warn for its observed records while still exiting 2.
The HTML settings panel lists the enabled flag. JSON schema and default
reports are unchanged.

## Optional exact filename uniqueness

If a project uses a flat output folder or keys its texture inventory by the
filename alone, two different directories can produce the same key. Enable
this project-specific review only when that convention is intentional:

```sh
toris-asset-doctor scan "My Game/Textures" --jpeg --webp --require-unique-filenames --json
```

The valueless flag compares the literal final component of every successfully
inventoried selected relative path, including its extension, **case-sensitively**.
For example, `ui/icon.png` and `items/icon.png` each receive one
`ASSET_FILENAME_COLLISION` warning. `icon.png` and `Icon.png`, or
`icon.png` and `icon.webp`, are distinct under this rule. Unicode spelling is
not normalized. There is one finding per distinct conflicting path, not
one per pair; the message records the size of the group.

This is not a general loader simulation, stem-only check, path case-fold
check, or requirement of any engine. Hierarchical loaders often use different
relative paths as different asset keys and do not need this policy. The
existing full-relative-path case collision and optional lowercase checks
remain independent, including on incomplete scans. Invalid, skipped or
unselected assets do not participate; an incomplete scan never produces a
final filename collision finding and still exits 2. The scanner does not
read image contents, flatten directories, rename files or rewrite references
to check this convention. JSON schema and default reports remain unchanged.
The HTML settings panel lists the enabled flag.

## Optional UTF-8 relative asset key budget

If a custom asset pack or loader serializes relative keys into a field with
an explicit UTF-8 byte budget, set that project budget independently of
image byte size:

```sh
toris-asset-doctor scan "My Game/Textures" --jpeg --webp --max-relative-path-bytes 96 --json
```

`--max-relative-path-bytes N` accepts one positive decimal u64
(1–18446744073709551615). Every successfully inventoried selected relative
path strictly over N UTF-8 bytes receives one
`ASSET_RELATIVE_PATH_BYTES_LARGE` warning. The reported literal
slash-separated path includes folders, separators, filename and extension.
It excludes the supplied scan root, absolute OS path, terminator, and any
extra display or JSON escaping. For example, `a/漢.png` is 9 UTF-8
bytes, while `a/🙂.png` is 10; with a limit of 9, equality passes and
the latter warns. Unicode spellings are not normalized.

Use the byte budget that your project actually requires. This is not a
character-count check, UTF-16 limit, operating system path-length limit,
packaging overhead estimate or engine/platform requirement. It is
independent of full-path case collisions and filename uniqueness. Only
observed successful selected metadata records participate; invalid,
skipped or unselected assets do not. An incomplete scan may warn on
observed paths but still exits 2. The scanner does not follow path labels,
rename assets or read extra contents when checking the convention.
The optional HTML settings panel lists the limit and the JSON schema and
default reports are unchanged.

These are **review thresholds**, not engine limits, platform certification,
decoded-pixel or GPU-memory estimates. JPEG dimensions are encoded, not
EXIF-oriented. File bytes are metadata from disk, not installed size;
width × height describes the encoded pixel count, not decompression,
texture format, mipmaps, or actual runtime memory usage.

Exit codes are unchanged: 0 = completed without findings (possibly an empty
inventory), 1 = completed with findings, 2 = invalid or incomplete scan.
A higher threshold never turns an incomplete scan into success. Invalid
or repeated budget/alignment/ratio/exact-dimension/power-of-two options fail with exit 2 before scanning, even with
`--json`. See the [build input guide](BUILD_INPUTS.md) for a CI workflow.
