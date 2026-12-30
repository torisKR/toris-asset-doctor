# Catch a missing sprite export

A folder can pass a size and presence scan but still be missing one required sprite. Preserve the expected filenames and encoded dimensions from a trusted, reviewed inventory, then compare the next export against that saved list.

This matters when an engine scene names exact source files. For example, the [official Godot Dodge the Creeps player scene](https://github.com/godotengine/godot-demo-projects/blob/64e8cd6dd1495acf1dfa1461d632b9b18abeab0e/2d/dodge_the_creeps/player.tscn) references specific sprite filenames. That is an example of applicability, not an endorsement or engine validation. This exercise uses **only Asset Doctor's original synthetic demo images**, not that game's artwork.

## Prepare two isolated snapshots

From the Asset Doctor source checkout, use Rust 1.85+ and Python 3. In Bash (including Git Bash on Windows; use the `.exe` binary and `python` if needed), build the tool and prepare a new demo directory. If the directory already exists, choose another new path and update the commands rather than overwriting it. Continue only if this setup succeeds.

```sh
cargo build --release --locked --offline &&
  mkdir asset-baseline-demo &&
  mkdir asset-baseline-demo/before asset-baseline-demo/after &&
  cp examples/demo/clean/gem.png examples/demo/clean/tile.png asset-baseline-demo/before/ &&
  cp examples/demo/clean/gem.png asset-baseline-demo/after/
```

Both snapshots contain copies, so the original example files are unchanged. The `after` snapshot intentionally leaves out `tile.png`. Reports and manifests will be outside both scanned directories. These commands are for a fresh demonstration only, with new report filenames. Bash's `set -C` refuses to overwrite an existing report; choose a fresh path if you repeat a check.

## 1. Freeze a reviewed baseline

Start from a trusted inventory that is **complete, clean and nonempty**. The `--require-assets` check ensures that at least one image was inventoried. Stop if the scanner fails or reports findings; do not draft requirements from an incomplete inventory.

```sh
(
  set -C
  ./target/release/toris-asset-doctor scan asset-baseline-demo/before --require-assets --json > asset-baseline-demo/before.json &&
    python3 examples/ci/freeze_requirements.py inventory asset-baseline-demo/before.json > asset-baseline-demo/required-assets-draft.json
)
```

Both commands exit **0**. Inspect the draft: it lists `gem.png` (16 × 16) and `tile.png` (32 × 32) as required PNG metadata. For this synthetic exercise both are intentionally required. In a real project, remove optional assets and review each required path, format and encoded dimension before saving the manifest; a clean scan alone does not prove that the right files were exported.

```sh
cat asset-baseline-demo/required-assets-draft.json &&
  python3 -B -c "from pathlib import Path; data=Path('asset-baseline-demo/required-assets-draft.json').read_bytes(); f=Path('asset-baseline-demo/required-assets.json').open('xb'); f.write(data); f.close()" &&
  python3 examples/ci/verify_inventory.py asset-baseline-demo/before.json asset-baseline-demo/required-assets.json
```

The exclusive write creates a new reviewed manifest and refuses an existing one. If a save fails, stop and inspect the local output; do not overwrite a reviewed baseline. The reviewed list matches **2 of 2** required assets (exit **0**). Keep this list for subsequent checks.

## 2. Check the next export

```sh
(
  set -C
  ./target/release/toris-asset-doctor scan asset-baseline-demo/after --require-assets --json > asset-baseline-demo/after.json
)
```

The basic scanner exits **0** because one image remains, with no metadata or configured policy findings. It does not know that a second image was expected. Now verify against the saved requirements from step 1 (do **not** regenerate the baseline from this snapshot):

```sh
python3 examples/ci/verify_inventory.py asset-baseline-demo/after.json asset-baseline-demo/required-assets.json
```

The named verifier exits **1**. Excerpt of its actual JSON output:

```json
{
  "required_asset_count": 2,
  "matched_count": 1,
  "missing": [
    {"path": "tile.png", "format": "png", "width": 32, "height": 32}
  ],
  "metadata_mismatches": []
}
```

That is the intended missing-file regression in this exercise, not a finding in the original bundled artwork. In CI, treat both the current scanner and the named verifier as gates: require each command to succeed, keep the reviewed manifest versioned, and update it only when the expected inventory intentionally changes. A new baseline made from a broken export would hide the missing file.

Use project-specific policies rather than assuming every sprite must be power-of-two or lowercase. The named verifier checks exact declared paths, format and encoded dimensions, not image contents, scene references, engine import, GPU use or runtime behavior. It is not a substitute for project build and play tests.

See the full [baseline drafting contract](BUILD_INPUTS.md#draft-named-requirements-from-a-reviewed-baseline) and [named requirements verifier](BUILD_INPUTS.md#gate-exact-required-asset-paths-and-metadata) for other formats, errors and multi-root projects.
