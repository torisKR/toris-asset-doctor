# Contributing to Toris Asset Doctor

Thank you for helping make game and app asset preflight easier to use.

## Get started locally

Use Rust 1.85 or later. From the source root:

```sh
cargo fmt --all -- --check
cargo test --locked --offline
cargo run --locked --offline -- scan examples/demo/clean
cargo run --locked --offline -- scan examples/demo/oversized
cargo run --locked --offline -- scan examples/duplicates --duplicates
```

The clean example should exit 0. The oversized and optional byte-identical file examples intentionally exit 1; that is a successful detection, not a failing example. A report with exit 2 is incomplete or invalid and must not count as a clean scan.

## Report a bug

Please include the tool version, OS, exact command (with private folder names removed), exit code, expected behavior and actual finding or sanitized JSON. Include the smallest synthetic reproduction you can make. Do not attach proprietary game art, customer data, tokens or private asset directories.

If you change the scanner, explain what a check does and does not guarantee. Add tests for the new behavior and relevant boundary cases. Findings should be actionable, stable across platforms where possible, and avoid unnecessary filesystem access.

Keep the initial product small:

- Changes are read-only with respect to the scanned tree.
- No automatic modifications, telemetry, network calls or account setup.
- PNG header inventory is not a full PNG decoder or a platform certification tool.
- Preserve the documented exit-code contract and versioned JSON structure.
- Keep examples original and small. Update the other language summaries when the core workflow or behavior changes.

The [basic example generator](examples/make_demo.py) and [duplicate example generator](examples/make_duplicate_demo.py) use only Python's standard library. Their PNGs are already included, so you do not need Python to build or scan them.

By contributing original code or assets, ensure you have the right to contribute them under the project's [MIT license](LICENSE).
