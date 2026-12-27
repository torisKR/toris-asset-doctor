# Scan the actual asset inputs to an app or game build

A build may use more than one asset directory: for example, the app's main
assets and shared game art. Read the build or engine configuration to identify
the PNG source directories actually selected for the target, including any
target-specific or generated input directories that are intentionally shipped.
Do not assume that scanning the repository root or its smallest asset folder
covers them all. Asset Doctor skips certain common build and cache directory
names when encountered during recursion; see the
[scan scope and safety notes](../README.md#scan-scope-and-safety).

## Gate each input root

For GitHub Actions, the [source-based preflight action](GITHUB_ACTION.md)
provides a reusable one-root gate with optional JSON or HTML report output.
Invoke it separately for each actual build input directory.

Install Asset Doctor from source as described in the [quick start](../README.md).
For a build input folder that must contain PNG metadata, the CLI alone can
enforce a nonempty inventory:

```sh
toris-asset-doctor scan "app/assets" --require-assets --json
```

The option adds an `ASSET_INVENTORY_EMPTY` finding at the scan root and
returns exit 1 when the scan is complete but no selected metadata records
were read successfully. This covers empty, wrong-format and invalid-only
folders without replacing existing file-level findings; it does not imply
that no matching filenames exist. Incomplete scans still exit 2, with no
new empty-inventory finding. By default, the empty-inventory rule is off.
With `--jpeg` or `--webp`, one successfully inventoried record of any
selected format satisfies it; use a PNG-only scan when a PNG is
specifically required. This is a metadata
presence check, not complete image validation.

The example below uses Python 3's standard library to scan two roots that
are both expected to contain PNGs. Save it as `preflight_inputs.py`, replace
the paths with your build's actual directories, and run
`python3 preflight_inputs.py` from your project checkout. This script is optional;
the Asset Doctor CLI itself does not require Python.

Keep the report directory outside every scanned tree. The example creates
a fresh directory so that reruns cannot silently reuse old reports. Use a
different report directory for each run, or move the old reports aside first.

```python
import json
from pathlib import Path
import subprocess
import sys

def scan_required_pngs(root, destination):
    try:
        with destination.open("wb") as output:
            code = subprocess.run(
                ["toris-asset-doctor", "scan", "--json", "--", root],
                stdout=output,
                check=False,
            ).returncode
        if code not in (0, 1):
            print(f"{root}: scan failed (exit {code})", file=sys.stderr)
            return 2
        report = json.loads(destination.read_text(encoding="utf-8"))
        if not (
            isinstance(report, dict)
            and report.get("complete") is True
            and isinstance(report.get("assets"), list)
            and report["assets"]
        ):
            print(f"{root}: expected a complete, nonempty PNG inventory",
                  file=sys.stderr)
            return 2
        return code
    except (OSError, ValueError) as error:
        print(f"{root}: could not obtain a JSON report: {error}",
              file=sys.stderr)
        return 2

reports = Path("asset-reports")
try:
    reports.mkdir()
except OSError as error:
    print(f"Could not create report directory: {error}", file=sys.stderr)
    sys.exit(2)

status = 0
for root, filename in [
    ("app/assets", "app.json"),
    ("shared/art", "shared.json"),
]:
    status = max(status, scan_required_pngs(root, reports / filename))

sys.exit(status)
```

Exit **0** means both expected roots produced complete, nonempty inventories
without findings; **1** means findings were present; **2** takes priority over
1 and means a scan or the report check failed. The wrapper also returns 2 for
an empty inventory, an unexpected CLI exit, or an unreadable or invalid report.
The second root is still attempted if the first root fails. Keep both output
files for debugging (a command that could not run may leave an empty report).
Both nonzero exit codes fail the CI gate.

Paths in each report are relative to that root. Collisions that arise only
when combining roots are not detected, and these scans do not establish
cross-root duplicate content. They do not prove which files the build will
package, verify pixel data, or test animations; keep your engine import,
packaging and build validation as separate checks.

## Reproduce a public two-root smoke test

The [Toris Sprite Studio checkout](https://github.com/torisKR/toris-sprite-studio/tree/8c5b3d92f07f1329d7ca3a41794dee44cee644d4)
contains original synthetic demo sprites and actual product documentation
screenshots, not native-game production artwork. From a folder with neither
of the two output names below, using the installed command:

```sh
(
    set -e
    git clone https://github.com/torisKR/toris-sprite-studio.git sprite-studio-smoke
    git -C sprite-studio-smoke checkout --detach 8c5b3d92f07f1329d7ca3a41794dee44cee644d4
    mkdir sprite-smoke-reports
    cd sprite-studio-smoke
    toris-asset-doctor scan examples/lantern-fox --json > ../sprite-smoke-reports/demo.json
    toris-asset-doctor scan docs/images --json > ../sprite-smoke-reports/screenshots.json
)
```

Recorded with Asset Doctor 0.1.0 at
[6d0c4c0](https://github.com/torisKR/toris-asset-doctor/tree/6d0c4c016d0a1118679492ac7a6fc616d2eb9e93):

| Public input root | PNG records | Metadata bytes | Complete | Exit |
| --- | ---: | ---: | --- | ---: |
| `examples/lantern-fox` | 2 | 11,539 | true | 0 |
| `docs/images` | 3 | 484,001 | true | 0 |

Both scans had zero findings and left the checked-out files unchanged.
These are PNG header/metadata and advisory-budget results only, not an APK,
native-game build, graphics or release validation.
