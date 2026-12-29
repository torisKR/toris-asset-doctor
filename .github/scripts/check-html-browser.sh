#!/usr/bin/env bash
# Run after cargo build --release. Uses runner-provided Python 3.12 and OS
# libraries, not a general-purpose browser or OS dependency installer.
set -euo pipefail

if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
    echo "The pinned browser harness requires Linux x86_64." >&2
    exit 1
fi
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
work="$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/asset-doctor-browser.XXXXXX")"
trap 'rm -rf -- "$work"' EXIT

python3.12 -m venv "$work/venv"
python="$work/venv/bin/python"
"$python" -m pip --isolated --disable-pip-version-check install \
    --no-cache-dir --require-hashes --only-binary=:all: \
    --index-url https://pypi.org/simple \
    -r tests/browser-requirements-linux-x64.txt
"$python" -m pip --isolated --disable-pip-version-check check

# Official Chrome for Testing manifest:
# https://googlechromelabs.github.io/chrome-for-testing/151.0.7922.34.json
# SHA-256 recorded from the official linux64 headless shell archive.
version=151.0.7922.34
digest=3cfc2bd00d1bafcf8a68dc74c9c92bb7150ddc8d26ade948a776316e1cec4f14
archive="$work/chrome-headless-shell-linux64.zip"
curl --fail --silent --show-error --location --retry 3 \
    --proto '=https' --proto-redir '=https' \
    --connect-timeout 20 --max-time 180 \
    "https://storage.googleapis.com/chrome-for-testing-public/$version/linux64/chrome-headless-shell-linux64.zip" \
    --output "$archive"
printf '%s  %s\n' "$digest" "$archive" | sha256sum --check -
unzip -q "$archive" -d "$work"
browser="$work/chrome-headless-shell-linux64/chrome-headless-shell"
observed="$("$browser" --version)"
printf '%s\n' "$observed"
if [[ "$observed" != "Google Chrome for Testing $version" ]]; then
    echo "Unexpected browser version." >&2
    exit 1
fi

# Tests open actual release CLI reports as local file:// pages.
# The optional historical --baseline is for one-off compatibility reviews,
# not a permanent constraint on future intentional changes to the report.
"$python" -B tests/html_report.py --chromium-executable "$browser"
"$python" -B tests/html_path_note.py --chromium-executable "$browser"
"$python" -B tests/html_appearance.py --chromium-executable "$browser"
"$python" -B tests/html_format_summary.py --chromium-executable "$browser"

"$python" -B tests/html_webp.py --chromium-executable "$browser"
"$python" -B tests/html_finding_codes.py --chromium-executable "$browser"
"$python" -B tests/html_aspect_ratio.py --chromium-executable "$browser"

"$python" -B tests/html_min_edge.py --chromium-executable "$browser"
"$python" -B tests/html_exact_dimensions.py --chromium-executable "$browser"
"$python" -B tests/html_policy_settings.py --chromium-executable "$browser"
"$python" -B tests/html_total_image_pixels.py --chromium-executable "$browser"

"$python" -B tests/html_power_of_two.py --chromium-executable "$browser"

"$python" -B tests/html_min_assets.py --chromium-executable "$browser"

"$python" -B tests/html_max_assets.py --chromium-executable "$browser"

"$python" -B tests/html_lowercase_paths.py --chromium-executable "$browser"

"$python" -B tests/html_require_format.py --chromium-executable "$browser"

"$python" -B tests/html_folder_summary.py --chromium-executable "$browser"

"$python" -B tests/html_inventory_compare.py --chromium-executable "$browser"

"$python" -B tests/html_format_total_file_bytes.py --chromium-executable "$browser"

"$python" -B tests/html_unique_filenames.py --chromium-executable "$browser"

"$python" -B tests/html_grid_cells.py --chromium-executable "$browser"

"$python" -B tests/html_relative_path_bytes.py --chromium-executable "$browser"

"$python" -B tests/html_preflight_summary.py --chromium-executable "$browser"
