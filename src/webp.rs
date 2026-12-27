//! Bounded static WebP metadata preflight, not a full image decoder.
//! Sources: Google WebP RIFF container and lossless-bitstream specifications,
//! plus the VP8 keyframe header specification linked by the container spec.
//! This reads container envelopes and encoded dimensions, not pixel data.
#![forbid(unsafe_code)]

use std::io::{Read, Seek, SeekFrom};

const MAX_RIFF_SIZE: u64 = (1_u64 << 32) - 10;
const MAX_CHUNKS: usize = 128;
const ANIMATION_FLAG: u8 = 0x02;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Encoding {
    Lossy,
    Lossless,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Header {
    pub(crate) width: u32,
    pub(crate) height: u32,
    pub(crate) encoding: Encoding,
    pub(crate) extended: bool,
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum HeaderError {
    Invalid(&'static str),
    Unsupported(&'static str),
    Limit,
    Io,
}

type Result<T> = std::result::Result<T, HeaderError>;

fn invalid(message: &'static str) -> HeaderError {
    HeaderError::Invalid(message)
}

fn checked_end(start: u64, count: u64, limit: u64) -> Result<u64> {
    start
        .checked_add(count)
        .filter(|&end| end <= limit)
        .ok_or_else(|| invalid("The WebP container or chunk is truncated."))
}

// Read a fixed prefix or a padding byte only. The caller supplies the
// containing region's checked end, never an unbounded read or relative seek.
fn read_at<R: Read + Seek, const N: usize>(
    reader: &mut R,
    offset: u64,
    limit: u64,
) -> Result<[u8; N]> {
    checked_end(offset, N as u64, limit)?;
    let actual = reader
        .seek(SeekFrom::Start(offset))
        .map_err(|_| HeaderError::Io)?;
    if actual != offset {
        return Err(HeaderError::Io);
    }
    let mut bytes = [0; N];
    reader.read_exact(&mut bytes).map_err(|_| HeaderError::Io)?;
    Ok(bytes)
}

fn le24(bytes: [u8; 3]) -> u32 {
    u32::from_le_bytes([bytes[0], bytes[1], bytes[2], 0])
}

fn vp8<R: Read + Seek>(reader: &mut R, start: u64, end: u64) -> Result<(u32, u32)> {
    let h = read_at::<R, 10>(reader, start, end)?;
    let tag = le24([h[0], h[1], h[2]]);
    if tag & 1 != 0 || h[3..6] != [0x9d, 0x01, 0x2a] {
        return Err(invalid("The WebP VP8 keyframe header is invalid."));
    }
    if (tag >> 1) & 7 > 3 {
        return Err(HeaderError::Unsupported(
            "This WebP VP8 version is not supported.",
        ));
    }
    let first_partition = u64::from(tag >> 5);
    if first_partition == 0 || first_partition > end - start - 10 {
        return Err(invalid("The WebP VP8 first-partition length is invalid."));
    }
    // The top two bits are VP8 scaling codes, not encoded dimensions.
    let width = u32::from(u16::from_le_bytes([h[6], h[7]]) & 0x3fff);
    let height = u32::from(u16::from_le_bytes([h[8], h[9]]) & 0x3fff);
    if width == 0 || height == 0 {
        return Err(invalid("WebP VP8 dimensions must be nonzero."));
    }
    Ok((width, height))
}

fn vp8l<R: Read + Seek>(reader: &mut R, start: u64, end: u64) -> Result<(u32, u32)> {
    let h = read_at::<R, 5>(reader, start, end)?;
    let fields = u32::from_le_bytes([h[1], h[2], h[3], h[4]]);
    if h[0] != 0x2f || fields >> 29 != 0 {
        return Err(invalid("The WebP VP8L signature or version is invalid."));
    }
    // Width and height are stored minus one. The alpha bit is only a hint.
    Ok(((fields & 0x3fff) + 1, ((fields >> 14) & 0x3fff) + 1))
}

fn vp8x<R: Read + Seek>(reader: &mut R, start: u64, end: u64) -> Result<(u32, u32)> {
    let h = read_at::<R, 10>(reader, start, end)?;
    let width = le24([h[4], h[5], h[6]]) + 1;
    let height = le24([h[7], h[8], h[9]]) + 1;
    if u64::from(width) * u64::from(height) > u64::from(u32::MAX) {
        return Err(invalid(
            "The WebP VP8X canvas area is outside the container specification.",
        ));
    }
    // The container spec instructs readers to ignore reserved bits and
    // future fields. An animation declaration is not a validated animation.
    if h[0] & ANIMATION_FLAG != 0 {
        return Err(HeaderError::Unsupported(
            "Animated WebP is outside the static metadata scope.",
        ));
    }
    Ok((width, height))
}

/// Read a static WebP's encoded dimensions from a stable, regular file.
/// The file length should come from the same opened file. This preflight
/// requires an exact RIFF envelope with zero-valued odd-chunk padding and
/// traverses at most MAX_CHUNKS top-level chunk envelopes. Unknown payloads,
/// optional metadata, alpha data, and compressed pixels are not read.
pub(crate) fn read_header<R: Read + Seek>(reader: &mut R, file_len: u64) -> Result<Header> {
    let head = read_at::<R, 12>(reader, 0, file_len)?;
    if &head[..4] != b"RIFF" || &head[8..12] != b"WEBP" {
        return Err(invalid("Expected a RIFF WebP file header."));
    }
    let riff_size = u64::from(u32::from_le_bytes([head[4], head[5], head[6], head[7]]));
    if !(4..=MAX_RIFF_SIZE).contains(&riff_size) || riff_size & 1 != 0 {
        return Err(invalid(
            "The WebP RIFF size is outside the container specification.",
        ));
    }
    let declared_end = riff_size + 8;
    if declared_end > file_len {
        return Err(invalid("The declared WebP RIFF envelope is truncated."));
    }
    if declared_end < file_len {
        // The specification discourages trailing data but permits readers
        // to ignore it. This strict inventory subset declines such files;
        // do not call them universally invalid.
        return Err(HeaderError::Unsupported(
            "Trailing bytes outside the WebP RIFF envelope are outside this preflight.",
        ));
    }

    let mut pos = 12;
    let mut canvas = None;
    let mut image = None;
    let mut alpha = false;
    let mut chunks = 0;
    while pos < file_len {
        if chunks == MAX_CHUNKS {
            return Err(HeaderError::Limit);
        }
        let h = read_at::<R, 8>(reader, pos, file_len)?;
        let tag = [h[0], h[1], h[2], h[3]];
        let len = u64::from(u32::from_le_bytes([h[4], h[5], h[6], h[7]]));
        let start = checked_end(pos, 8, file_len)?;
        let end = checked_end(start, len, file_len)?;
        let next = checked_end(end, len & 1, file_len)?;
        if len & 1 != 0 && read_at::<R, 1>(reader, end, next)?[0] != 0 {
            return Err(invalid("The WebP RIFF padding byte must be zero."));
        }
        // Support the normal simple layout (image bitstream first) and
        // extended layout (VP8X first). Leave other initial layouts outside
        // this prototype instead of claiming full container conformance.
        if chunks == 0 && !matches!(&tag, b"VP8 " | b"VP8L" | b"VP8X") {
            return Err(HeaderError::Unsupported(
                "This WebP initial chunk layout is not supported.",
            ));
        }
        match &tag {
            b"VP8X" => {
                if chunks != 0 {
                    return Err(invalid(
                        "The WebP VP8X header must start the extended layout.",
                    ));
                }
                canvas = Some(vp8x(reader, start, end)?);
            }
            b"VP8 " | b"VP8L" => {
                if image.is_some() {
                    return Err(invalid("Expected exactly one static WebP image bitstream."));
                }
                let (width, height, encoding) = if &tag == b"VP8 " {
                    let (w, h) = vp8(reader, start, end)?;
                    (w, h, Encoding::Lossy)
                } else {
                    if alpha {
                        return Err(invalid(
                            "A separate WebP alpha chunk does not apply to VP8L.",
                        ));
                    }
                    let (w, h) = vp8l(reader, start, end)?;
                    (w, h, Encoding::Lossless)
                };
                if canvas.is_some_and(|want| want != (width, height)) {
                    return Err(invalid(
                        "The static WebP canvas and bitstream dimensions disagree.",
                    ));
                }
                image = Some(Header {
                    width,
                    height,
                    encoding,
                    extended: canvas.is_some(),
                });
            }
            b"ALPH" => {
                if canvas.is_none() || image.is_some() || alpha || len == 0 {
                    return Err(invalid(
                        "The static WebP alpha chunk is misplaced or empty.",
                    ));
                }
                alpha = true;
            }
            b"ICCP" => {
                if canvas.is_none() || image.is_some() || alpha {
                    return Err(invalid(
                        "The WebP color-profile chunk is out of the static layout order.",
                    ));
                }
                // No ICC payload or profile validity check.
            }
            b"EXIF" | b"XMP " => {
                if canvas.is_none() {
                    return Err(HeaderError::Unsupported(
                        "WebP metadata without an extended header is outside this layout.",
                    ));
                }
                // Optional metadata may occur out of order. Its payload and
                // consistency with VP8X feature flags are not validated.
            }
            b"ANIM" => {
                // The container specification says to ignore ANIM when
                // animation is not declared. Declared animations returned
                // Unsupported above; no animation payload is inspected.
            }
            b"ANMF" => {
                return Err(HeaderError::Unsupported(
                    "WebP animation frames are outside the static metadata scope.",
                ));
            }
            _ => {} // Unknown chunks are skipped, not interpreted.
        }
        chunks += 1;
        pos = next;
    }
    image.ok_or_else(|| invalid("No static WebP image bitstream was found."))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{self, Cursor};

    fn chunk(tag: &[u8; 4], data: &[u8]) -> Vec<u8> {
        let mut out = tag.to_vec();
        out.extend((data.len() as u32).to_le_bytes());
        out.extend(data);
        if data.len() % 2 == 1 {
            out.push(0);
        }
        out
    }
    fn riff(chunks: &[Vec<u8>]) -> Vec<u8> {
        let mut out = b"RIFF".to_vec();
        let len = 4 + chunks.iter().map(Vec::len).sum::<usize>();
        out.extend((len as u32).to_le_bytes());
        out.extend(b"WEBP");
        for chunk in chunks {
            out.extend(chunk);
        }
        out
    }
    // Metadata-envelope fixtures, not complete decodable pictures.
    fn lossy(w: u16, h: u16) -> Vec<u8> {
        let mut data = vec![0x30, 0, 0, 0x9d, 1, 0x2a]; // 1-byte declared control partition
        data.extend(w.to_le_bytes());
        data.extend(h.to_le_bytes());
        data.push(0);
        chunk(b"VP8 ", &data)
    }
    fn lossless(w: u32, h: u32, alpha: bool) -> Vec<u8> {
        let bits = (w - 1) | ((h - 1) << 14) | (u32::from(alpha) << 28);
        let mut data = vec![0x2f];
        data.extend(bits.to_le_bytes());
        chunk(b"VP8L", &data)
    }
    fn extended(w: u32, h: u32, flags: u8) -> Vec<u8> {
        let mut data = vec![flags, 0, 0, 0];
        data.extend(&(w - 1).to_le_bytes()[..3]);
        data.extend(&(h - 1).to_le_bytes()[..3]);
        chunk(b"VP8X", &data)
    }
    fn parse(data: &[u8]) -> Result<Header> {
        read_header(&mut Cursor::new(data), data.len() as u64)
    }
    fn expected(w: u32, h: u32, encoding: Encoding, extended: bool) -> Header {
        Header {
            width: w,
            height: h,
            encoding,
            extended,
        }
    }

    #[test]
    fn simple_lossy_and_lossless_dimensions_at_valid_bounds() {
        assert_eq!(
            parse(&riff(&[lossy(1, 1)])).unwrap(),
            expected(1, 1, Encoding::Lossy, false)
        );
        assert_eq!(
            parse(&riff(&[lossy(16383 | (2 << 14), 777 | (3 << 14))])).unwrap(),
            expected(16383, 777, Encoding::Lossy, false)
        );
        assert_eq!(
            parse(&riff(&[lossless(16384, 16384, true)])).unwrap(),
            expected(16384, 16384, Encoding::Lossless, false)
        );
        assert_eq!(
            parse(&riff(&[lossless(9, 19, false)])).unwrap(),
            expected(9, 19, Encoding::Lossless, false)
        );
    }

    #[test]
    fn extended_static_cross_checks_canvas_and_accepts_opaque_optional_payloads() {
        let extended_lossy = riff(&[
            extended(31, 7, 0x3c),
            chunk(b"ICCP", b"opaque profile"),
            chunk(b"XMP ", b"opaque metadata"),
            chunk(b"ALPH", b"opaque alpha"),
            lossy(31, 7),
            chunk(b"EXIF", b"opaque orientation data"),
            chunk(b"JUNK", b"opaque custom data"),
        ]);
        assert_eq!(
            parse(&extended_lossy).unwrap(),
            expected(31, 7, Encoding::Lossy, true)
        );
        let mut header = extended(20, 3, 0xc1);
        // Reserved bits and unknown extension fields are ignored by readers.
        header[9] = 99;
        let mut future_fields = header[8..].to_vec();
        future_fields.extend([1, 2]);
        assert_eq!(
            parse(&riff(&[
                chunk(b"VP8X", &future_fields),
                lossless(20, 3, true)
            ]))
            .unwrap(),
            expected(20, 3, Encoding::Lossless, true)
        );
        assert!(matches!(
            parse(&riff(&[extended(32, 7, 0), lossy(31, 7)])),
            Err(HeaderError::Invalid(_))
        ));
    }

    #[test]
    fn animation_is_explicitly_unsupported_no_frame_data_validation_claim() {
        assert!(matches!(
            parse(&riff(&[
                extended(32, 32, ANIMATION_FLAG),
                chunk(b"ANIM", &[0; 6]),
                chunk(b"ANMF", &[0; 16])
            ])),
            Err(HeaderError::Unsupported(_))
        ));
        assert!(matches!(
            parse(&riff(&[extended(32, 32, 0), chunk(b"ANMF", &[0; 16])])),
            Err(HeaderError::Unsupported(_))
        ));
        assert!(matches!(
            parse(&riff(&[extended(65536, 65536, ANIMATION_FLAG)])),
            Err(HeaderError::Invalid(_))
        ));
    }

    #[test]
    fn ordinary_incomplete_or_inconsistent_headers_are_not_inventoried() {
        assert!(matches!(parse(b"not a WebP"), Err(HeaderError::Invalid(_))));
        let good = riff(&[lossy(32, 64)]);
        for cut in 0..good.len() {
            assert!(parse(&good[..cut]).is_err());
        }
        let mut trailing = good.clone();
        trailing.push(0);
        assert!(matches!(parse(&trailing), Err(HeaderError::Unsupported(_))));
        let mut wrong_chunk_length = good.clone();
        wrong_chunk_length[16..20].copy_from_slice(&64_u32.to_le_bytes());
        assert!(matches!(
            parse(&wrong_chunk_length),
            Err(HeaderError::Invalid(_))
        ));
        assert_eq!(
            read_header(&mut Cursor::new(&good[..20]), good.len() as u64),
            Err(HeaderError::Io)
        );
        let mut nonzero_pad = good.clone();
        *nonzero_pad.last_mut().unwrap() = 1;
        assert!(matches!(parse(&nonzero_pad), Err(HeaderError::Invalid(_))));
        let mut invalid_keyframe = good.clone();
        invalid_keyframe[23] = 0;
        assert!(matches!(
            parse(&invalid_keyframe),
            Err(HeaderError::Invalid(_))
        ));
        let mut bad_version = lossless(5, 6, false);
        bad_version[12] |= 0x20;
        assert!(matches!(
            parse(&riff(&[bad_version])),
            Err(HeaderError::Invalid(_))
        ));
        for invalid in [
            riff(&[lossy(0, 5)]),
            riff(&[extended(4, 4, 0)]),
            riff(&[lossy(4, 4), lossless(4, 4, false)]),
            riff(&[
                extended(4, 4, 0),
                chunk(b"ALPH", b"alpha"),
                lossless(4, 4, true),
            ]),
            riff(&[extended(4, 4, 0), lossy(4, 4), chunk(b"ALPH", b"alpha")]),
            riff(&[extended(4, 4, 0), lossy(4, 4), chunk(b"ICCP", b"profile")]),
        ] {
            assert!(matches!(parse(&invalid), Err(HeaderError::Invalid(_))));
        }
    }

    struct Meter {
        inner: Cursor<Vec<u8>>,
        bytes: usize,
        seeks: usize,
        max_pos: u64,
    }
    impl Read for Meter {
        fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            let n = self.inner.read(buf)?;
            self.bytes += n;
            self.max_pos = self.max_pos.max(self.inner.position());
            Ok(n)
        }
    }
    impl Seek for Meter {
        fn seek(&mut self, pos: SeekFrom) -> io::Result<u64> {
            let SeekFrom::Start(at) = pos else {
                panic!("unexpected seek mode")
            };
            assert!(at <= self.inner.get_ref().len() as u64);
            self.seeks += 1;
            self.max_pos = self.max_pos.max(at);
            self.inner.seek(pos)
        }
    }

    // Model a standards-sized RIFF metadata payload without allocating,
    // reading, or writing a giant physical file. All read prefixes must
    // remain in the small stored header.
    struct HeaderOnlyEnvelope {
        prefix: Vec<u8>,
        pos: u64,
        length: u64,
        read: usize,
    }
    impl Seek for HeaderOnlyEnvelope {
        fn seek(&mut self, where_: SeekFrom) -> io::Result<u64> {
            let SeekFrom::Start(pos) = where_ else {
                panic!("unexpected seek mode")
            };
            assert!(pos <= self.length);
            self.pos = pos;
            Ok(pos)
        }
    }
    impl Read for HeaderOnlyEnvelope {
        fn read(&mut self, bytes: &mut [u8]) -> io::Result<usize> {
            let start = usize::try_from(self.pos).unwrap();
            let end = start.checked_add(bytes.len()).unwrap();
            assert!(end <= self.prefix.len(), "opaque payload must not be read");
            bytes.copy_from_slice(&self.prefix[start..end]);
            self.pos += bytes.len() as u64;
            self.read += bytes.len();
            Ok(bytes.len())
        }
    }

    #[test]
    fn riff_standard_size_bound_uses_bounded_fixed_prefix_reads() {
        let length = MAX_RIFF_SIZE + 8;
        let mut prefix = b"RIFF".to_vec();
        prefix.extend((MAX_RIFF_SIZE as u32).to_le_bytes());
        prefix.extend(b"WEBP");
        prefix.extend(lossy(4, 4));
        prefix.extend(b"JUNK");
        let payload_len = u32::try_from(length - prefix.len() as u64 - 4).unwrap();
        assert_eq!(payload_len & 1, 0);
        prefix.extend(payload_len.to_le_bytes());
        let mut reader = HeaderOnlyEnvelope {
            prefix,
            pos: 0,
            length,
            read: 0,
        };
        assert_eq!(
            read_header(&mut reader, length).unwrap(),
            expected(4, 4, Encoding::Lossy, false)
        );
        assert_eq!(reader.read, 12 + 8 + 1 + 10 + 8);
        for riff_size in [MAX_RIFF_SIZE + 2, MAX_RIFF_SIZE - 1] {
            reader.prefix[4..8].copy_from_slice(&(riff_size as u32).to_le_bytes());
            reader.length = riff_size + 8;
            reader.read = 0;
            assert!(matches!(
                read_header(&mut reader, riff_size + 8),
                Err(HeaderError::Invalid(_))
            ));
            assert_eq!(reader.read, 12);
        }
    }

    #[test]
    fn bounded_envelopes_and_payload_skipping() {
        let mut chunks = vec![lossy(4, 4), chunk(b"JUNK", &vec![0; 1024 * 1024 + 1])];
        chunks.extend((2..MAX_CHUNKS).map(|_| chunk(b"JUNK", b"x")));
        let body = riff(&chunks);
        let len = body.len() as u64;
        let mut reader = Meter {
            inner: Cursor::new(body),
            bytes: 0,
            seeks: 0,
            max_pos: 0,
        };
        assert_eq!(
            read_header(&mut reader, len).unwrap(),
            expected(4, 4, Encoding::Lossy, false)
        );
        // File header + each chunk envelope and pad + one frame prefix.
        assert_eq!(reader.bytes, 12 + MAX_CHUNKS * 9 + 10);
        assert_eq!(reader.seeks, 1 + MAX_CHUNKS * 2 + 1);
        assert_eq!(reader.max_pos, len);
        chunks.push(chunk(b"JUNK", b""));
        assert_eq!(parse(&riff(&chunks)), Err(HeaderError::Limit));
    }
}
