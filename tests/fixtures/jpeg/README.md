# Synthetic JPEG test fixtures

These six original synthetic test patterns are included under the repository's
MIT license. Pillow 13/libjpeg encoded them as JPEGs, independently of the
Doctor's header scanner. They are not production artwork.

| File | Encoded frame dimensions | Mode |
| --- | --- | --- |
| `baseline-exif.jpg` | 17 × 29 | Baseline RGB; EXIF orientation 6 |
| `progressive.jpg` | 41 × 13 | Progressive RGB |
| `gray.jpg` | 8 × 19 | Baseline grayscale |
| `cmyk.jpg` | 25 × 7 | Baseline CMYK |
| `orientation-1.jpg` | 1200 × 800 | Baseline RGB; EXIF orientation 1 |
| `orientation-6.jpg` | 1200 × 800 | Baseline RGB; EXIF orientation 6 |

Generation for the first four files: for each pixel (x, y), set channel i to
`(13*x + 7*y + 61*i) % 256` (zero-based), save via Pillow in JPEG format,
quality 80. Set `progressive=True` for the progressive fixture, and EXIF
tag 274 to 6 for the first fixture. The scanner reports encoded dimensions,
not display dimensions after applying orientation.

For the two larger orientation controls, use a 1200 × 800 RGB canvas filled
with `(30, 60, 90)`, top-left 600 × 400 rectangle `(120, 150, 180)`,
bottom-right 600 × 400 rectangle `(200, 100, 30)`, quality 80. Set EXIF
tag 274 to 1 or 6 respectively. Pillow independently decoded both; after
applying EXIF, their display dimensions are 1200 × 800 and 800 × 1200.
