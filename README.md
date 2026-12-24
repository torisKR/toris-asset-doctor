<p align="center"><img src="branding/logo.svg" width="88" height="88" alt="Toris Asset Doctor logo"></p>

# Toris Asset Doctor

**Spot costly PNG mistakes before your game or app ships.** A small, offline Rust command-line tool that inventories PNG assets and flags common portability and asset-budget problems, without changing your artwork. An optional check also finds byte-identical PNG files.

English · [한국어](docs/README.ko.md) · [日本語](docs/README.ja.md) · [简体中文](docs/README.zh-CN.md) · [Français](docs/README.fr.md)

Rust 1.85+ · MIT · No third-party Rust dependencies

## Try it on sample artwork first

You need [Rust and Cargo](https://rustup.rs/) 1.85 or newer and a working native linker. In a terminal opened at the source checkout (the directory containing `Cargo.toml`):

```sh
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
```

The first folder contains two intentionally small, valid PNGs. It should finish with exit code **0**. The second contains a 4097 × 8 PNG, which should trigger a dimension warning and exit **1**. Both examples are original synthetic images included in this project. They are not production artwork.

Actual report for the second example (exit code 1):

```text
Toris Asset Doctor | local PNG preflight
Checked 1 directory entries; 1 PNG metadata record(s).
warning [PNG_DIMENSION_LARGE] banner.png: PNG is 4097 x 8 px. Check your target texture budget for sides over 4096 px.
0 error(s), 1 warning(s). Review the files and run the check again.
Use --json for per-file dimensions and byte sizes.
Read-only check; no files changed. This is not a full image decoder.
```

## Install from source, then scan your own assets

From the same source checkout:

```sh
cargo install --path . --locked --offline
toris-asset-doctor --version
toris-asset-doctor scan examples/demo/clean
toris-asset-doctor scan "My Game/Assets"
```

Replace `"My Game/Assets"` with the real folder path. Quotes keep paths containing spaces together. If the folder is in another project, use its real absolute path, or open a terminal in that project and scan `./Assets`. Parent traversal (`..`) and root paths that contain a symbolic link or reparse point are intentionally rejected. If the installed command is not found, open a new terminal and make sure Cargo's binary directory (normally `.cargo/bin` in your home folder) is on your PATH. You can also keep using `cargo run --locked --offline -- scan ...` directly from the checkout.

The scan is read-only; the tool makes no network requests of its own. Choose a local folder if your OS also has network-mounted drives. There is no account, API key, upload, project setup or automatic asset rewrite. Source installation is the available method described here; published binaries and package-manager channels are not assumed.

## What gets checked?

| Finding | What it means | What to do |
| --- | --- | --- |
| `PNG_HEADER_INVALID` | The file named `.png` does not have the expected PNG signature and IHDR header fields. | Re-export from the original asset and check it in your image editor. |
| `PNG_DIMENSION_LARGE` | Either dimension exceeds 4,096 pixels. | Check the target platform's texture limits; consider splitting or resizing only if appropriate. |
| `PNG_FILE_LARGE` | The file exceeds 8 MiB (8,388,608 bytes) on disk. | Review the project's storage/download budget and compression choices. |
| `PNG_PATH_CASE_COLLISION` | Distinct relative PNG paths are equal after ASCII case folding. | Rename conflicting paths to avoid problems when moving to case-insensitive filesystems. |

Thresholds are advisory, not platform certification. Exactly 4,096 pixels and exactly 8 MiB do not trigger these warnings. A file may have more than one finding. Mixed-case path collisions can only be detected when both files actually coexist in the scanned tree. They are not checked against the Git index or by Unicode normalization; a case-sensitive working tree or CI can expose such conflicts before someone checks out the assets on a case-insensitive filesystem.

Every recognized PNG in the inventory has a relative path, width, height and file size. The tool inspects PNG headers, not complete images: it does not decompress pixels, verify PNG CRCs, compare rendered pixels, calculate GPU memory, validate sprite grids or certify app-store submission requirements. JPEG, WebP, SVG and other formats are not checked in this version.

## Optional: find byte-identical files

A game team might export the same gem icon to both the inventory and the shop. To inspect suspected copies, add `--duplicates`:

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

This separate demo contains three 16 × 16 PNGs of exactly the same file size. `inventory/gem.png` and `shop/gem.png` contain exactly the same bytes. `shop/gem_with_note.png` decodes to the same pixels but has a different PNG text comment, so it must not be grouped with them. Expect one duplicate finding and exit **1**. Without `--duplicates`, the same folder has no duplicate findings.

Actual report (exit code 1):

```text
Toris Asset Doctor | local PNG preflight
Checked 5 directory entries; 3 PNG metadata record(s).
warning [PNG_DUPLICATE_BYTES] inventory/gem.png: 2 paths contain byte-identical PNG files. Review whether each is needed.
0 error(s), 1 warning(s). Review the files and run the check again.
Exact-byte duplicate groups: 1.
Group 1 (180 bytes per file):
  inventory/gem.png
  shop/gem.png
Duplicate comparison: 720 aggregate bytes read, 2 pair comparison(s).
Byte identity is not a deletion recommendation. Review project references; no files deleted.
Use --json for per-file dimensions, byte sizes, and duplicate groups.
Read-only check; no files changed. This is not a full image decoder.
```

To check your own assets after installation, use `toris-asset-doctor scan "My Game/Assets" --duplicates`. The optional pass considers only files recognized by the PNG header scan. It compares complete file bytes, not visual similarity. It reports `PNG_DUPLICATE_BYTES` once per group whose files contain exactly the same bytes. Review all references to the assets before changing anything: even files with identical bytes may be intentionally separate. A group is not proof that deleting a file is safe or that disk space is reclaimable (for example, paths can refer to hard-linked files).

For large folders, the additional duplicate comparison work is bounded: at most **64 MiB** (67,108,864 bytes) of file payload read cumulatively across both sides of comparisons, and at most **16,384** pairs compared. Header-inspection reads are not included in that duplicate byte total. If the requested comparisons cannot finish within those budgets, or the pass fails for another reason, it withholds all groups and exits **2**. Scan a narrower folder, but remember that comparing separate folders independently cannot find copies across them.

### Duplicate reports for automation

```sh
cargo run --locked --offline -- scan examples/duplicates --duplicates --json
```

The ordinary `--json` report remains schema version 1. With `--duplicates --json`, the report is schema version 2 and adds the fields below (see the [JSON report schema](schemas/report.schema.json) for the machine contract):

- `duplicate_scan.complete`: whether the requested duplicate pass completed.
- `duplicate_scan.groups`: groups of byte-identical paths, each with `bytes_per_file` and `paths` (relative to the scan root).
- `duplicate_scan.bytes_read`: cumulative bytes actually read across both comparison sides, not the group's size or a savings estimate.
- `duplicate_scan.comparisons`: number of file pairs compared.

On an incomplete duplicate pass, `duplicate_scan.complete` is false and `groups` is empty. Never interpret that empty array as a finding-free result. Exit code 2 takes precedence over duplicate warnings.

## Use in a project or CI

```sh
toris-asset-doctor scan "My Game/Assets" --json
toris-asset-doctor scan "My Game/Assets" --max-entries 5000 --max-depth 16
toris-asset-doctor --help
```

The normal output is for people; `--json` without `--duplicates` produces a machine-readable report (schema version 1) containing the scan's completeness flag, entry count, asset inventory and findings. Redirect it to a report file only if you choose to do so.

| Exit code | Meaning |
| --- | --- |
| 0 | Scan completed without findings. |
| 1 | Scan completed with one or more findings. |
| 2 | Scan incomplete, root could not be read, invalid usage, or report output failure. |

Check the PNG count as well as the exit code: a folder with no matching PNGs can also exit 0. When used as a CI step, exit 1 deliberately marks that step unsuccessful. Review the findings against your project's actual needs. Treat exit 2 as incomplete or invalid, not as a clean scan.

### Scan scope and safety

- Recursively checks regular files with a case-insensitive `.png` extension. The following directory names are skipped (exact case): `.git`, `.hg`, `.svn`, `node_modules`, `target`, `build`, `dist`, `.gradle`, `.dart_tool`, `DerivedData`, `.next`, `.godot`, `Pods`, `.expo`.
- No static symbolic links or reparse points are followed; links anywhere in the supplied root path are rejected. Skipped links and non-regular PNG entries can themselves produce findings.
- The default and maximum limits are 20,000 directory entries and a depth of 32 (the scan root is depth 0). The two limit options can lower these caps; for larger repositories, scan smaller asset subfolders separately. Entry/read/path/depth failures can make results incomplete.
- File paths in the report are relative to the scan root. Use a trusted, quiescent folder. This is not a sandbox for folders being maliciously changed while a scan is in progress.
- The header check is deliberately lightweight. Use your normal image decoder, engine import process and platform-specific validation for deeper checks.

## Included examples and contributing

The basic demo PNGs are generated locally by [the example generator](examples/make_demo.py); [the duplicate demo generator](examples/make_duplicate_demo.py) adds its own harmless text metadata to the original gem PNG. Both only need Python 3 if you want to regenerate them. Running the CLI does **not** require Python.

See [CONTRIBUTING](CONTRIBUTING.md) for development, tests and issue reports.

Licensed under [MIT](LICENSE). Original logo and synthetic demo files are included under the same license.
