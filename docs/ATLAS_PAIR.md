# Check one exported PNG and JSON Hash atlas pair

A packed atlas has two pieces: the image and a descriptor that tells the runtime where each frame lives. The image can pass every dimension and inventory rule while one rectangle in an edited descriptor extends outside the texture. A reviewed named inventory [still helps catch missing or resized images](SPRITE_BASELINE.md); it does not read the atlas descriptor.

## Try the original synthetic pair

From the source checkout, use Python 3.9+ (standard library only; use `python` on Windows if needed). This helper is separate from the Rust scanner and does not need a packer, the original sprites, or a source build.

```sh
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/valid.json
python3 -B examples/ci/verify_atlas_pair.py examples/atlas-pair/atlas.png examples/atlas-pair/out-of-bounds.json
```

Both descriptors use the same original 64 × 32 synthetic PNG (196 bytes). The first exits 0: both 32 × 32 rectangles fit exactly. The second exits 1: one byte in its descriptor moves the second frame from x=32 to x=33. Its right edge is 65, one pixel beyond the actual image. The input files are unchanged. The report includes `ATLAS_FRAME_OUT_OF_BOUNDS`, `frame_ordinal: 2`, `right: 65`, `bottom: 32` and actual 64 × 32 PNG dimensions. The regular scanner and named verifier see identical image metadata in those two examples.

## Supported export subset

Choose the generic TexturePacker **JSON Hash** exporter, single PNG page, unit scale and rotation disabled. [TexturePacker's format documentation](https://www.codeandweb.com/texturepacker/documentation) and [CLI options](https://www.codeandweb.com/texturepacker/documentation/commandline/parameters) describe the generic formats, disabling rotation and scale. [Phaser's JSON Hash API](https://docs.phaser.io/api-documentation/4.0.0/class/textures-texturemanager#addAtlasJSONHash) describes loading an atlas image with a companion frames object. This helper checks a narrow subset, not all files accepted by Phaser or by other engines or exporters.

| Object | Required supported shape |
| --- | --- |
| Descriptor | Exactly `frames` and `meta` objects; 1–10,000 frame members |
| Each frame | Exactly `frame`, `rotated`, `trimmed`, `spriteSourceSize`, `sourceSize`; `rotated` is `false`, `trimmed` is a boolean |
| Rectangles | `frame` and `spriteSourceSize`: exactly integer `x`, `y`, `w`, `h`; nonnegative x/y, positive w/h |
| Size | `sourceSize` and `meta.size`: exactly positive integer `w`, `h` |
| Metadata | `image` is a literal portable PNG basename, `size`, `scale` (string `"1"` or integer `1`); optional bounded text-only `app`, `version`, `format`, `smartupdate` |

Frame labels are nonempty Unicode scalar text up to 256 UTF-8 bytes without controls or direction-override markers. Optional metadata text is bounded to 1,024 bytes. Explicit image/JSON and declared image basenames are bounded to 255 bytes and ordinary portable names. Numeric coordinates and dimensions are integers at most 2,147,483,647; booleans, floating-point tokens and signed numbers are not integers in this subset. At most 4 MiB of JSON and 2 MiB of report output.

JSON Arrays, additional keys, pivots, animations, polygon/engine-specific extensions, multipack descriptors, rotated frames, non-unit scale and directory-qualified, URL or query-string image references are **unsupported**, not silently treated as clean. The declared image basename is compared literally and case-sensitively to the supplied PNG basename. The helper never opens a filename from metadata.

## Read the gate

| Exit | Meaning |
| --- | --- |
| 0 | Complete supported metadata pair with no selected discrepancies |
| 1 | Supported input with mismatched image basename, declared size or physical frame rectangle outside actual encoded dimensions |
| 2 | Unsupported, malformed, oversized or unreadable input; no report on invalid input, fixed diagnostics |

The helper uses each physical packed rectangle's `x + w` and `y + h` against the actual encoded PNG width and height. Equality at an outer edge passes. It checks the entire supported descriptor before writing a JSON report to stdout, never echoes raw frame names, metadata text, source paths or filenames. `frame_ordinal` counts members in original JSON object order, starting at 1; consult the local descriptor to identify the corresponding frame. Numeric dimensions and fixed finding codes in the report are local metadata, not engine observations. If stdout fails, exit 2; the OS may have already received partial output.

Only the two explicitly selected ordinary local file leaves are opened. Symbolic links, reparse points and special files are refused. The check assumes trusted, quiescent local parent directories, not a security sandbox for concurrent path changes. It reads only the PNG's first 33 bytes (syntactic signature and IHDR checks consistent with the scanner), not CRC validation or a full image decode. It checks structural types of trim fields, not trim placement or content. Shared regions are allowed: TexturePacker can alias identical sprites. No animation, padding, overlaps, pixel quality, packing integrity, GPU memory estimate, reference resolution, runtime loading or platform compatibility is established by a passing check.

Use the helper in CI after exporting, as an ordinary nonzero-exit gate before build; choose the exact existing PNG and descriptor files and retain any local report only if its audience is appropriate. Do not suppress exit 1 or 2. If you already have the original project and sprites, [TexturePacker's normal build/Smart Update workflow](https://www.codeandweb.com/texturepacker/documentation/commandline#using-texturepacker-in-your-build) can regenerate the pair. For manual pixel and animation preview, a local visual tool such as [Atlas Check](https://zistudio.itch.io/atlas-check) is another option (see the vendor's documented features). This helper is only a dependency-light CI check of two already-exported files, not a replacement for a packer, visual QA or engine tests.
