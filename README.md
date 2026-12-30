<p align="center"><img src="branding/logo.svg" width="88" height="88" alt="Toris Asset Doctor logo"></p>

# Toris Asset Doctor

**Spot costly PNG mistakes before your game or app ships.** A small, offline Rust command-line tool that inventories PNG assets and flags common portability and asset-budget problems, without changing your artwork.

English · [한국어](docs/README.ko.md) · [日本語](docs/README.ja.md) · [简体中文](docs/README.zh-CN.md) · [Français](docs/README.fr.md)

Rust 1.85+ · MIT · No third-party Rust dependencies

## Catch an oversized mobile texture before import

[Godot's texture-size guidance](https://docs.godotengine.org/en/stable/tutorials/3d/3d_rendering_limitations.html#texture-size-limits) describes 4,096 pixels per side as a typical mobile limit. Choose the budget for your actual target; this original synthetic example catches a PNG that is one pixel wider than a 4,096-pixel budget. It measures source metadata, not engine import or platform compatibility.

You need Git, [Rust and Cargo](https://rustup.rs/) 1.85 or newer, and a working native linker. In a Bash terminal (Git Bash on Windows; the Windows executable has an `.exe` suffix):

```sh
git clone https://github.com/torisKR/toris-asset-doctor.git
cd toris-asset-doctor
cargo build --release --locked --offline
./target/release/toris-asset-doctor scan examples/demo/clean --require-assets
```

That scan finds two valid PNG metadata records, no findings, and exits **0**. Run the following command separately to produce an offline report of the intentional budget violation:

```sh
./target/release/toris-asset-doctor scan examples/demo/oversized --max-edge-pixels 4096 --require-assets --html > asset-report.html
```

It still writes `asset-report.html`, but exits **1** because `banner.png` is 4097 × 8 pixels. Open that local file in a browser; no server, account or image upload is needed. The image files are not modified.

![Findings panel from the actual synthetic HTML report: one PNG_DIMENSION_LARGE warning for banner.png at 4097 by 8 pixels](docs/mobile-texture-findings.png)

Screenshot of the actual offline report's findings panel. To get the equivalent terminal finding, omit `--html` and the redirection:

```text
Toris Asset Doctor | local PNG preflight
Checked 1 directory entries; 1 PNG metadata record(s).
warning [PNG_DIMENSION_LARGE] banner.png: PNG is 4097 x 8 px. Check your target texture budget for sides over 4096 px.
0 error(s), 1 warning(s). Review the files and run the check again.
Use --json for per-file dimensions and byte sizes.
Read-only check; no files changed. This is not a full image decoder.
```

Need to catch a required sprite missing after an export? [Compare against a reviewed sprite baseline](docs/SPRITE_BASELINE.md), even if the remaining files pass the size check.

## Check an exported PNG + JSON atlas pair

A sprite atlas image can pass every image scan while an edited JSON frame extends outside it. For a single-page, unrotated TexturePacker JSON Hash at unit scale, run this Python 3.9+ standard-library-only helper from the checkout:

```sh
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/valid.json
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/out-of-bounds.json
```

Both use one original synthetic PNG: the first exits **0**, the second exits **1** with the second rectangle's right edge at 65 instead of at most 64. No image decoding or packing is performed. [Supported fields, report/exit codes, limitations and alternatives](docs/ATLAS_PAIR.md).

## Install from source, then scan your own assets

From the same source checkout:

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean --require-assets
```

Replace `"My Game/Assets"` with the real folder path. Quotes keep paths containing spaces together. Choose the scan that matches the formats you expect: the default checks only PNG.

For PNG-only assets:

```sh
toris-asset-doctor scan "My Game/Assets" --require-assets
```

For JPEG or static WebP assets, add the selector for each format you want to check. This example checks all three formats:

```sh
toris-asset-doctor scan "My Game/Assets" --jpeg --webp --require-assets
```

`--require-assets` makes a completed scan with no successfully inspected metadata records in the selected formats exit **1**. It does not require every selected format to be present. Omit it only if an empty inventory is intentional. Check the reported metadata count; add `--json` to the chosen command for per-file details.

If the folder is in another project, use its real absolute path, or open a terminal in that project and scan `./Assets`. Parent traversal (`..`) and root paths that contain a symbolic link or reparse point are intentionally rejected. If the installed command is not found, open a new terminal and make sure Cargo's binary directory (normally `.cargo/bin` in your home folder) is on your PATH. You can also keep using `cargo run --locked --offline -- scan ...` directly from the checkout.

The scan is local and read-only. There is no account, API key, upload, project setup or automatic asset rewrite. Source installation is the available method described here; published binaries and package-manager channels are not assumed.

## Put this check on pull requests

Copy this workflow into `.github/workflows/asset-preflight.yml` in your own GitHub repository. Change `Assets/Textures` to the actual source texture directory and review the chosen budget. If you test it in an Asset Doctor checkout, use `examples/demo/clean` for a passing check or `examples/demo/oversized` for the intentional failure shown above.

```yaml
name: Texture budget
on: [pull_request]
permissions:
  contents: read
jobs:
  textures:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - run: rustup toolchain install 1.85.0 --profile minimal --no-self-update
      - id: artwork
        uses: torisKR/toris-asset-doctor/.github/actions/preflight@a883d69611d5cc94f946418de650cb5a87b10996
        env:
          RUSTUP_TOOLCHAIN: '1.85.0'
        with:
          root: Assets/Textures
          report-format: html
          scan-options: |
            --max-edge-pixels
            4096
      - name: Save the HTML report (optional)
        if: always() && steps.artwork.outputs.report-path != ''
        uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2
        with:
          name: texture-report
          path: ${{ steps.artwork.outputs.report-path }}
          if-no-files-found: error
          retention-days: 7
```

The action is pinned to a source revision and compiles the tool; it does not download a released binary. The gate fails with exit 1 for findings or exit 2 for an incomplete or invalid scan. The separate artifact step can still save a report the scanner produced after a gate failure. In the workflow run, download `texture-report`, extract it and open the HTML locally. Only enable that artifact upload if its audience may see your relative asset paths, metadata and findings; no artwork is embedded. Removing the optional upload step does not weaken the gate.

See [GitHub Actions integration](docs/GITHUB_ACTION.md) for other report formats and input rules, and [multiple build-input roots](docs/BUILD_INPUTS.md) if your build uses common and target-specific art.

## What gets checked?

| Finding | What it means | What to do |
| --- | --- | --- |
| `PNG_HEADER_INVALID` | The file named `.png` does not have the expected PNG signature and IHDR header fields. | Re-export from the original asset and check it in your image editor. |
| `PNG_DIMENSION_LARGE` | Either dimension exceeds 4,096 pixels. | Check the target platform's texture limits; consider splitting or resizing only if appropriate. |
| `PNG_FILE_LARGE` | The file exceeds 8 MiB (8,388,608 bytes) on disk. | Review the project's storage/download budget and compression choices. |
| `PNG_PATH_CASE_COLLISION` | Distinct relative PNG paths are equal after ASCII case folding. | Rename conflicting paths to avoid problems when moving to case-insensitive filesystems. |
| `PNG_PATH_WINDOWS_INCOMPATIBLE` | A relative PNG path uses an ordinary Windows-incompatible name, or a regular file would end in `.png` only after Windows name trimming. | Rename the affected file or folder before sharing or building on Windows. |

Thresholds are advisory, not platform certification. For project-specific side, file-byte and optional encoded pixel-count thresholds, see [Choose per-image project budgets](docs/BUDGETS.md). Exactly 4,096 pixels and exactly 8 MiB do not trigger these warnings. A file may have more than one finding. Mixed-case path collisions can only be detected when both files actually coexist in the scanned tree. They are not checked against the Git index or by Unicode normalization; a case-sensitive working tree or CI can expose such conflicts before someone checks out the assets on a case-insensitive filesystem.

The Windows-name check covers reserved punctuation, device names such as
`CON.png` (including COM/LPT aliases with superscript digits), leading/trailing
ASCII spaces, and trailing periods in relative file or folder components.
See [Windows naming rules](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)
and [Windows filename whitespace behavior](https://learn.microsoft.com/en-us/troubleshoot/windows-client/shell-experience/file-folder-name-whitespace-characters).
Ordinary readable PNGs on Unix keep their existing header inventory and acquire
a warning when a component is incompatible. Regular names such as `icon.png `
or `icon.png.` are warned but not added to the inventory or read as PNGs because
their literal extension is not `.png`. Unrelated regular non-PNG files are
not subject to the PNG-name warning.

Every recognized PNG in the inventory has a relative path, width, height and file size. The tool inspects PNG headers, not complete images: it does not decompress pixels, verify PNG CRCs, detect duplicate image content, calculate GPU memory, validate complete sprite layouts or certify app-store submission requirements. The optional [dimension-multiple check](docs/BUDGETS.md#optional-dimension-alignment) only checks whether encoded image dimensions divide evenly by a chosen rectangular cell or block size. For a fixed uniform-grid export convention, add the optional [grid capacity limit](docs/BUDGETS.md#optional-uniform-grid-capacity) such as `--dimension-multiple 16x8 --max-grid-cells 64` to review aligned sheets with more than 64 potential cells, without inferring an actual frame count.

The optional `--jpeg` flag adds JPEG frame-header metadata and encoded dimensions (not EXIF-oriented display dimensions) to the PNG scan. Default PNG output is unchanged; JSON uses schema version 3 with `--jpeg` alone. See the [JPEG inspection guide](docs/JPEG.md). Optional `--webp` adds successfully inspected static WebP headers, independently of `--jpeg`, and selects JSON schema 4. See the [WebP inspection guide](docs/WEBP.md). Animated WebP is unsupported; SVG and other formats are not checked.

## Use in a project or CI

```sh
toris-asset-doctor scan "My Game/Assets" --json
toris-asset-doctor scan "My Game/Assets" --summary
toris-asset-doctor scan "My Game/Sprites" --dimensions
toris-asset-doctor scan "My Game/Textures" --jpeg --webp --totals
toris-asset-doctor scan "My Game/Assets" --require-assets --json
toris-asset-doctor scan "My Game/Textures" --webp --require-format webp --json
toris-asset-doctor scan "My Game/Sprites" --min-assets 12 --json
toris-asset-doctor scan "My Game/Sprites" --min-assets 12 --max-assets 12 --json
toris-asset-doctor scan "My Game/Assets" --jpeg --max-total-file-bytes 52428800 --json
toris-asset-doctor scan "My Game/Textures" --webp --max-format-total-file-bytes webp:10485760 --json
toris-asset-doctor scan "My Game/Assets" --webp --jpeg --json
toris-asset-doctor scan "My Game/Assets" --max-entries 5000 --max-depth 16
toris-asset-doctor scan "My Game/Sprite Sheets" --dimension-multiple 16x8
toris-asset-doctor scan "My Game/Backgrounds" --aspect-ratio 16:9 --webp
toris-asset-doctor scan "My Game/Tiles" --exact-dimensions 64x32 --require-assets
toris-asset-doctor scan "My Game/Textures" --power-of-two --webp
toris-asset-doctor scan "My Game/Textures" --lowercase-paths --webp
toris-asset-doctor scan "My Game/Textures" --max-total-image-pixels 104857600 --webp
toris-asset-doctor scan "My Game/Icons" --min-edge-pixels 128
toris-asset-doctor --help
```

Use the optional [lowercase path convention](docs/BUDGETS.md#optional-ascii-lowercase-relative-paths) to review uppercase ASCII letters in successfully inventoried relative asset paths, even when no case collision is present.

If your export or loader uses the filename rather than the full relative path as its asset key, opt into [exact filename uniqueness](docs/BUDGETS.md#optional-exact-filename-uniqueness) with `--require-unique-filenames`. For example, `ui/icon.png` and `items/icon.png` conflict. The case-sensitive rule includes the literal extension, applies to selected successfully inventoried records only after a complete scan, and is independent of full-path case collisions.

The normal output is for people; for the default PNG-only scan, `--json` produces a machine-readable report (schema version 1) containing the scan's completeness flag, entry count, asset inventory and findings. Redirect it to a report file only if you choose to do so. For compact CI logs, use `--summary` instead of the default detailed text. It reports the selected formats, scanned entry and metadata record counts, completeness, and finding counts grouped by severity and code (highest count first, then code). Findings are records, not unique files. Paths and messages are omitted; rerun without `--summary` for details. An incomplete scan summarizes only the observed subset and still exits 2. Fatal root errors use the same diagnostic as detailed text. Choose one of `--summary`, `--dimensions`, `--totals`, `--json`, or `--html`; they cannot be combined.

To spot inconsistent sprite, icon or texture sizes, use `--dimensions`. It reports the number of successfully inventoried images per selected format, then counts grouped by exact encoded width, height and format. Groups are ordered by count (largest first), then PNG, JPEG, WebP, then numeric width and height. Invalid or unsupported metadata is not counted; the finding totals and exit codes remain unchanged. An incomplete scan reports only its observed subset. JPEG and WebP dimensions are encoded, not EXIF-oriented; animated WebP is not counted. Paths are omitted for compactness; rerun without `--dimensions` for findings or with `--json` for individual image dimensions. This is a direct CLI report mode; the example project manifest supports summary, JSON and HTML, and the composite action additionally supports totals.

Use `--totals` for compact asset-size checks in terminal or CI logs without saving a full inventory. It shows the exact count of successfully inventoried metadata records, summed file lengths in bytes and summed encoded width × height in pixels for every selected format (including zero-record formats, in PNG/JPEG/WebP order) and for all selected formats together. Each inventoried path counts separately; these are not unique-content, packaged-size or decoded/GPU-memory estimates. Invalid or unsupported image headers are excluded. Incomplete scans show only the observed subtotal, not a verdict about the whole folder; the normal finding counts and exit codes still apply. Paths are omitted from generated totals reports, with fatal root errors using the usual text diagnostic. Use `--summary` for finding counts by code or `--json` for per-file metadata. For a single-root [GitHub Actions preflight](docs/GITHUB_ACTION.md), set `report-format: totals` to use the same compact report in logs and as a saved text report. The multi-root project manifest still supports summary, JSON and HTML only.

| Exit code | Meaning |
| --- | --- |
| 0 | Scan completed without findings. |
| 1 | Scan completed with one or more findings. |
| 2 | Scan incomplete, root could not be read, invalid usage, or report output failure. |

Check the metadata count as well as the exit code: by default, a folder with no successfully read PNG metadata can exit 0. Add `--require-assets` in a required input folder to report `ASSET_INVENTORY_EMPTY` and exit 1 if its completed inventory is empty. With `--jpeg` or `--webp`, at least one successfully read record of any selected format suffices. To check a larger expected minimum inventory rather than just nonemptiness, use `--min-assets N` instead of `--require-assets`; it reports `ASSET_INVENTORY_SMALL` if fewer than N successfully read records are found in a completed scan. See the [minimum inventory guide](docs/BUDGETS.md#optional-minimum-inventory-count). To review unexpected extra inventory records, use `--max-assets N` (or combine with `--min-assets` for an inclusive expected range); a completed inventory above N reports `ASSET_INVENTORY_LARGE`. See the [maximum inventory guide](docs/BUDGETS.md#optional-maximum-inventory-count). An incomplete scan remains exit 2; existing findings are preserved. When used as a CI step, exit 1 deliberately marks that step unsuccessful. Review the findings against your project's actual needs. Treat exit 2 as incomplete or invalid, not as a clean scan.

To budget reported file bytes for one selected format, use e.g. `--webp --max-format-total-file-bytes webp:10485760`. A completed WebP subtotal above the limit gives one root finding; equality and a zero-byte subtotal pass. This is separate from the whole-inventory budget and the selected-format presence requirement. See the [selected-format file-byte budget](docs/BUDGETS.md#optional-selected-format-file-byte-budget).

To require a specific selected format even if other images are present, use `--require-format png`, `--jpeg --require-format jpeg` or `--webp --require-format webp`. A completed inventory with no successful metadata records of that format adds `ASSET_REQUIRED_FORMAT_MISSING`. It accepts one lowercase value and never enables a new format implicitly. See the [selected-format requirement guide](docs/BUDGETS.md#optional-selected-format-requirement).

If a project stores relative asset keys in a custom UTF-8 field with an explicit byte budget, use the optional [relative asset-key budget](docs/BUDGETS.md#optional-utf-8-relative-asset-key-budget), e.g. `--max-relative-path-bytes 96`. It counts the raw reported relative path, including separators and extension, not the supplied root or an OS path-length limit.

For GitHub Actions and projects with multiple asset inputs, see the [build-input guide](docs/BUILD_INPUTS.md). For CI triage across several checked JSON roots, [summarize observed preflight metadata and finding codes](docs/BUILD_INPUTS.md#summarize-observed-metadata-across-preflight-roots), including genuine incomplete observations without clearing the original exit status. JSON is the default; add `--html` for an offline, keyboard-navigable project overview. For common and platform-specific inputs sharing one relative-key namespace, [check exact overlay key collisions](docs/BUILD_INPUTS.md#check-exact-relative-keys-across-overlay-roots) between explicitly selected roots in a complete JSON preflight.

For a known-good clean inventory, [draft a named requirement manifest](docs/BUILD_INPUTS.md#draft-named-requirements-from-a-reviewed-baseline) instead of typing every asset label and encoded dimension. Review the draft before using the existing named verifiers to detect missing paths or changed required metadata in later scans.

### Scan scope and safety

- By default, recursively checks regular files with a case-insensitive `.png` extension. Opt-in `--jpeg` also inspects regular files with a case-insensitive `.jpg` or `.jpeg` extension, and opt-in `--webp` inspects regular files with a literal case-insensitive `.webp` extension for static metadata. The following directory names are skipped (exact case): `.git`, `.hg`, `.svn`, `node_modules`, `target`, `build`, `dist`, `.gradle`, `.dart_tool`, `DerivedData`, `.next`, `.godot`, `Pods`, `.expo`.
- No static symbolic links or reparse points are followed; links anywhere in the supplied root path are rejected. Skipped links and non-regular PNG entries can themselves produce findings.
- The default and maximum limits are 20,000 directory entries and a depth of 32 (the scan root is depth 0). The two limit options can lower these caps; for larger repositories, scan smaller asset subfolders separately. Entry/read/path/depth failures can make results incomplete.
- File paths in the report are relative to the scan root. On Windows, an encountered component that could resolve to a device, alternate data stream, trimmed alias or other nonordinary entry is skipped before path joining with `PATH_UNSUPPORTED`; this makes the scan incomplete. Use a trusted, quiescent folder. This is not a sandbox for folders being maliciously changed while a scan is in progress.
- The header check is deliberately lightweight. Use your normal image decoder, engine import process and platform-specific validation for deeper checks.

## Included examples and contributing

All demo PNGs are generated locally by [the example generator](examples/make_demo.py), which only needs Python 3 if you want to regenerate them. Running the CLI does **not** require Python.

See [CONTRIBUTING](CONTRIBUTING.md) for development, tests and issue reports.

Licensed under [MIT](LICENSE). Original logo and synthetic demo files are included under the same license.
