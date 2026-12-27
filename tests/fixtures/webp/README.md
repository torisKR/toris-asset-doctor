# Original synthetic WebP fixtures

These tiny textures and three-frame sequence are original mathematical
patterns generated with Pillow 13.0.0 and its installed WebP encoder.
They are not copied from a game, production artwork or the web.

| File | Encoded dimensions | Format |
| --- | --- | --- |
| simple-lossy.webp | 13 × 9 | Simple VP8 |
| simple-lossless.webp | 17 × 11 | Simple VP8L with alpha |
| extended-alpha.webp | 16 × 8 | Extended VP8X + ALPH + VP8 |
| extended-metadata.webp | 19 × 7 | Extended VP8X + VP8L, original XMP and EXIF orientation 6 |
| aligned.webp | 32 × 16 | Simple VP8L |
| animated.webp | 8 × 8 | Extended WebP, three original frames; explicitly unsupported by the metadata check |

All six were opened and decoded successfully by Pillow. The checked-in
files are the test inputs; native and browser CI do not need Pillow.
For optional regeneration into a new output folder:

```sh
python tests/fixtures/webp/generate.py /tmp/original-webp-fixtures
```

Encoder versions can change the compressed bytes. Keep CI assertions on
observed file lengths and encoded dimensions, not re-encoder parity.
