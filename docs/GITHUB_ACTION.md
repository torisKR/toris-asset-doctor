# Gate app and game assets in GitHub Actions

Use the composite action in `.github/actions/preflight` when your project
already builds on GitHub Actions. It compiles Asset Doctor from the selected
source revision, then scans one input directory in your checked-out project.
It requires Bash (Git Bash on Windows), Rust 1.85 or newer and a native linker;
there are no extra Rust dependencies or prebuilt binaries to download. The
caller must check out its own code and prepare Rust before using the action.

## Example workflow step

Replace `<commit-containing-the-action>` with the full Git commit SHA of a
reviewed Asset Doctor revision that contains the action. This is a source
integration, not a published tag or package. Change `root` and the limits for
your actual build inputs. The checkout reference below matches the pinned
checkout used in Asset Doctor's own CI.

```yaml
permissions:
  contents: read
jobs:
  assets:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - run: rustup toolchain install 1.85.0 --profile minimal --no-self-update
      - id: artwork
        uses: torisKR/toris-asset-doctor/.github/actions/preflight@<commit-containing-the-action>
        env:
          RUSTUP_TOOLCHAIN: '1.85.0'
        with:
          root: My Game/Assets
          report-format: json
          scan-options: |
            --jpeg
            --webp
            --max-edge-pixels
            2048
      - name: Locate the report, including on a failed gate
        if: always() && steps.artwork.outputs.report-path != ''
        shell: bash
        env:
          REPORT_PATH: ${{ steps.artwork.outputs.report-path }}
        run: printf 'Asset report: %s\n' "$REPORT_PATH"
```

This example fails the job for any findings or incomplete scan, but the last
step can still locate a produced report after the gate fails. If you need the
report after the job ends, add your own pinned artifact-upload step using the
same condition and `steps.artwork.outputs.report-path`. No files are uploaded
by the Asset Doctor action itself.

## Inputs and results

| Input | Default | Meaning |
| --- | --- | --- |
| `root` | Required | One directory path relative to `GITHUB_WORKSPACE`, or a native absolute path (including on Windows). Spaces and leading dashes are literal. |
| `report-format` | `summary` | `summary` for compact finding counts; `totals` for compact observed file counts, bytes and encoded pixels; `json` for versioned data; `html` for an offline report. |
| `require-assets` | `true` | `true` requires at least one successfully inspected image in the selected format(s); explicitly choose `false` for intentionally empty input roots or when using `--min-assets`. |
| `scan-options` | Empty | Additional scanner arguments, one per line; blank lines are ignored. Use separate lines for a flag and its value. |

Additional options use the scanner's existing validation and defaults. They
are literal arguments, not shell expressions. Do not quote individual lines,
join flags and values on one line, include a path or `--`, or repeat the action's
`report-format`/`require-assets` options. For thresholds and other opt-in
checks, see the [budget guide](BUDGETS.md).
For example, to require twelve successfully inspected texture records and
review non-power-of-two encoded dimensions, use this action input block:

```yaml
with:
  root: My Game/Textures
  require-assets: 'false'
  scan-options: |
    --min-assets
    12
    --power-of-two
```

`--min-assets` and `--require-assets` are mutually exclusive. The action
provides `--require-assets` by default, so explicitly set `require-assets:
'false'` with `--min-assets`; otherwise the scanner rejects usage with exit 2.
`--min-assets` still cannot exceed the effective `--max-entries`.

To review unexpected extra inventory records, add `--max-assets` and its
value on separate `scan-options` lines. The default `require-assets: 'true'`
can remain enabled for a nonempty inventory capped at that value. With both
`--min-assets` and `--max-assets`, set `require-assets: 'false'` and choose an
inclusive range (equal bounds express an exact count of successfully
inventoried selected paths). Both count bounds must be within the effective
`--max-entries`. A reversed range is invalid usage (exit 2), while a complete
inventory outside the range produces a finding (exit 1). Incomplete scans
remain exit 2 without a final count-limit finding.

For a project-specific lowercase naming convention, add `--lowercase-paths` on its own `scan-options` line. It reviews ASCII uppercase letters in relative inventoried asset paths, not the root name, and does not rename assets.

To ensure a format is present even alongside other images, provide the selector
and requirement as separate lines. The default nonempty gate can remain
enabled; the two checks report distinct findings if both fail.

```yaml
with:
  root: My Game/Textures
  scan-options: |
    --webp
    --require-format
    webp
```

`--require-format` accepts one lowercase value (`png`, `jpeg`, `webp`).
JPEG and WebP require their corresponding selector; the requirement does not
enable formats implicitly. See the [selected-format guide](BUDGETS.md#optional-selected-format-requirement).

For compact size and inventory checks in the build log, opt into the same
observed metadata totals as the CLI's `--totals` mode:

```yaml
with:
  root: My Game/Textures
  report-format: totals
  scan-options: |
    --jpeg
    --webp
```

The text report counts successfully inventoried paths and sums their file
lengths and encoded width × height, by selected format (including zero-record
formats) and overall. It does not estimate unique content, packaged size or
decoded/GPU memory. An incomplete scan reports only the observed subtotal
and still fails the gate with exit 2. Use `report-format: summary` for finding
counts by code, or `json` for per-file data. Set `report-format` directly rather
than adding `--totals` to `scan-options`. The multi-root project manifest's
report formats remain unchanged.

For a basename-keyed asset pipeline, add `--require-unique-filenames` as a
valueless line in `scan-options`. Completed selected inventories report an
exact case-sensitive filename conflict (extension included) per path; this
is independent of full-path case collision checks. See the
[filename uniqueness guide](BUDGETS.md#optional-exact-filename-uniqueness).

For regular-grid sheets, add `--dimension-multiple`, `16x8`,
`--max-grid-cells` and `64` as separate lines in `scan-options`. The
optional per-aligned-image maximum counts potential uniform-grid slots
from encoded dimensions, not actual frames. See the
[grid capacity guide](BUDGETS.md#optional-uniform-grid-capacity).

For a custom UTF-8 relative asset-key byte budget, include
`--max-relative-path-bytes` and a chosen positive value (e.g. `96`)
as separate `scan-options` lines. The optional policy checks the
reported relative path label, not the OS path length. See the
[relative key budget guide](BUDGETS.md#optional-utf-8-relative-asset-key-budget).

The action exposes two step outputs:

- `exit-code`: `0` (complete, no findings), `1` (complete with findings), or
  `2` (incomplete or failed). Both `1` and `2` fail the action. An input or
  build failure also returns `2`. Unexpected runner failures may occur before
  outputs can be written; these do not indicate a clean scan.
- `report-path`: an absolute path to the nonempty report, if the scanner
  produced one. A fatal input/build error or a fatal summary- or totals-mode
  scan may not produce a report. JSON and HTML reports are saved without dumping
  their contents into the build log. Summary and totals reports are saved as
  `report.txt` and also shown in the build log, even when a produced report
  accompanies a failing gate. The path is local to the current runner job.

Run another action step for each required input root, with a different step
ID. By default, subsequent steps will not run after a failing gate; use the
[build-input guidance](BUILD_INPUTS.md) if you need to scan multiple roots
and preserve all individual results even when one fails.

## Scope

The action builds into a fresh directory under the runner's temporary
location and saves the report there. It selects the native Rust host target,
independent of an app-specific cross-compilation target configured in the
caller workspace. Cargo home settings and compiler environment variables
(such as `RUSTFLAGS`) still apply; use settings compatible with a native
build. Keep the runner temporary location outside the checked-out
caller workspace and every scanned asset tree, especially on self-hosted runners. The scanner is still
read-only, offline and header-based, with the same format, path, limits and
policy semantics as the CLI. This action does not modify assets, fetch images,
validate decoded pixels, change workflows or permissions, or certify an app
or game for release. The Rust toolchain and checkout steps may use the network;
the action's Cargo build uses `--locked --offline`.
