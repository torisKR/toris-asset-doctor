#!/usr/bin/env bash
set -euo pipefail

# Record expected failures as data before the composite's final gate step, so
# callers can inspect the outputs even when that gate fails.
finish() {
    printf 'exit-code=%s\n' "$1" >> "$GITHUB_OUTPUT"
    exit 0
}

fail() {
    printf 'Asset Doctor preflight: %s\n' "$1" >&2
    finish 2
}

[[ -n "${ASSET_DOCTOR_ROOT:-}" ]] || fail 'root is required.'
format="${ASSET_DOCTOR_FORMAT:-}"
case "$format" in
    summary|totals) extension=txt ;;
    json|html) extension="$format" ;;
    *) fail 'report-format must be summary, totals, json or html.' ;;
esac
args=(scan "--$format")
case "${ASSET_DOCTOR_REQUIRE:-}" in
    true) args+=(--require-assets) ;;
    false) ;;
    *) fail 'require-assets must be true or false.' ;;
esac
# No shell expansion, splitting or eval. Blank lines are ignored; each other
# line is one argument. The CLI validates actual option names and values.
while IFS= read -r arg; do
    arg="${arg%$'\r'}"
    [[ -n "$arg" ]] || continue
    case "$arg" in
        --|--help|-h|--version|-V|--json|--html|--summary|--dimensions|--totals|--require-assets)
            fail 'scan-options cannot set the root, help/version, report-format or require-assets.'
            ;;
    esac
    args+=("$arg")
done <<< "${ASSET_DOCTOR_OPTIONS:-}"
args+=(-- "$ASSET_DOCTOR_ROOT")

action_path="$ASSET_DOCTOR_ACTION_PATH"
temp_path="$RUNNER_TEMP"
workspace_path="$GITHUB_WORKSPACE"
if [[ "${RUNNER_OS:-}" == Windows ]]; then
    action_path="$(cygpath -u "$action_path")" || fail 'could not convert the action path.'
    temp_path="$(cygpath -u "$temp_path")" || fail 'could not convert the temporary path.'
    workspace_path="$(cygpath -u "$workspace_path")" || fail 'could not convert the caller path.'
fi
source_root="$(cd -- "$action_path/../../.." && pwd -P)" || fail 'could not locate the source revision.'
temp_root="$(cd -- "$temp_path" && pwd -P)" || fail 'could not locate the runner temporary directory.'
work="$(mktemp -d "$temp_root/asset-doctor.XXXXXX")" || fail 'could not create temporary report directory.'
build="$work/build"
manifest="$source_root/Cargo.toml"
report="$work/report.$extension"
if [[ "${RUNNER_OS:-}" == Windows ]]; then
    # Git for Windows Bash uses POSIX paths. Pass native paths to Cargo and
    # publish a native absolute path for subsequent Windows actions.
    build_arg="$(cygpath -m "$build")" || fail 'could not convert the build directory.'
    manifest="$(cygpath -m "$manifest")" || fail 'could not convert the source manifest path.'
else
    build_arg="$build"
fi
# Build in the runner temporary directory, not the caller's Rust workspace.
# Explicitly select the installed toolchain's native host even when the app
# workflow sets a cross-compilation target. With runner temp outside the
# checkout, Cargo does not read the caller workspace .cargo/config.
cd -- "$work" || fail 'could not enter temporary build directory.'
host="$(rustc -vV | sed -n 's/^host: //p')" || fail 'could not identify the native Rust target.'
[[ "$host" =~ ^[a-zA-Z0-9_-]+$ ]] || fail 'could not identify the native Rust target.'
executable="$build/$host/release/toris-asset-doctor"
if [[ "${RUNNER_OS:-}" == Windows ]]; then
    executable+=.exe
fi
MSYS2_ARG_CONV_EXCL='*' MSYS_NO_PATHCONV=1 cargo build --manifest-path "$manifest" --target-dir "$build_arg" --target "$host" --locked --offline --release || fail 'offline source build failed.'
cd -- "$workspace_path" || fail 'could not enter the caller workspace.'
status=0
# Preserve each literal option and root exactly, including on Git for Windows.
MSYS2_ARG_CONV_EXCL='*' MSYS_NO_PATHCONV=1 "$executable" "${args[@]}" > "$report" || status=$?
case "$status" in
    0|1|2) ;;
    *) fail 'scanner exited unexpectedly.' ;;
esac
if [[ -s "$report" ]]; then
    output_path="$report"
    if [[ "${RUNNER_OS:-}" == Windows ]]; then
        output_path="$(cygpath -m "$report")" || fail 'could not convert the report path.'
    fi
    printf 'report-path=%s\n' "$output_path" >> "$GITHUB_OUTPUT"
    if [[ "$format" == summary || "$format" == totals ]]; then
        cat -- "$report" || fail "could not display the $format."
    fi
fi
finish "$status"
