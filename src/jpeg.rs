//! Lightweight JPEG frame-header inspection, not a full image decoder.
//! ITU-T T.81 (09/92), B.1.1 and B.2.2:
//! https://www.w3.org/Graphics/JPEG/itu-t81.pdf
//! Only inspect the first supported, non-hierarchical frame header; don't
//! load application metadata, tables, scans, pixels, or EXIF orientation.

use std::io::{Read, Seek, SeekFrom};

pub(crate) const MAX_HEADER_OFFSET: u64 = 1024 * 1024;
const MAX_MARKERS: usize = 1024;
const MAX_FILL_BYTES: usize = 4096;

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum HeaderError {
    Invalid(&'static str),
    Unsupported(&'static str),
    Limit,
    Io,
}

type Result<T> = std::result::Result<T, HeaderError>;

struct Cursor<'a, R> {
    reader: &'a mut R,
    file_len: u64,
    offset: u64,
    fill_bytes: usize,
}

impl<R: Read + Seek> Cursor<'_, R> {
    fn end(&self, count: u64) -> Result<u64> {
        let next = self.offset.checked_add(count).ok_or(HeaderError::Invalid(
            "The JPEG marker segment length is invalid.",
        ))?;
        if next > self.file_len {
            return Err(HeaderError::Invalid("The JPEG header is truncated."));
        }
        if next > MAX_HEADER_OFFSET {
            return Err(HeaderError::Limit);
        }
        Ok(next)
    }

    fn read<const N: usize>(&mut self) -> Result<[u8; N]> {
        let next = self.end(N as u64)?;
        let mut bytes = [0; N];
        self.reader
            .read_exact(&mut bytes)
            .map_err(|_| HeaderError::Io)?;
        self.offset = next;
        Ok(bytes)
    }

    fn skip(&mut self, count: u64) -> Result<()> {
        let next = self.end(count)?;
        // Seek only within the declared regular file and offset cap. No
        // ancillary metadata or table payload is read into memory.
        let actual = self
            .reader
            .seek(SeekFrom::Start(next))
            .map_err(|_| HeaderError::Io)?;
        if actual != next {
            return Err(HeaderError::Io);
        }
        self.offset = next;
        Ok(())
    }

    fn marker(&mut self) -> Result<u8> {
        if self.read::<1>()?[0] != 0xff {
            return Err(HeaderError::Invalid(
                "Expected a JPEG marker before the frame header.",
            ));
        }
        loop {
            match self.read::<1>()?[0] {
                0xff => {
                    self.fill_bytes += 1;
                    if self.fill_bytes > MAX_FILL_BYTES {
                        return Err(HeaderError::Limit);
                    }
                }
                0x00 => {
                    return Err(HeaderError::Invalid(
                        "Unexpected byte stuffing before the JPEG frame header.",
                    ))
                }
                marker => return Ok(marker),
            }
        }
    }

    fn length(&mut self) -> Result<usize> {
        let length = usize::from(u16::from_be_bytes(self.read::<2>()?));
        if length < 2 {
            return Err(HeaderError::Invalid(
                "The JPEG marker segment length must be at least two bytes.",
            ));
        }
        self.end((length - 2) as u64)?;
        Ok(length)
    }

    fn frame(&mut self, marker: u8, length: usize) -> Result<(u32, u32)> {
        if length < 8 {
            return Err(HeaderError::Invalid("The JPEG frame header is too short."));
        }
        let [precision, hi_y, lo_y, hi_x, lo_x, n] = self.read::<6>()?;
        let n = usize::from(n);
        if n == 0 || length != 8 + 3 * n {
            return Err(HeaderError::Invalid(
                "The JPEG frame length and component count disagree.",
            ));
        }
        let progressive = matches!(marker, 0xc2 | 0xca);
        let lossless = matches!(marker, 0xc3 | 0xcb);
        let valid_precision = if lossless {
            (2..=16).contains(&precision)
        } else if marker == 0xc0 {
            precision == 8
        } else {
            matches!(precision, 8 | 12)
        };
        if !valid_precision || (progressive && n > 4) {
            return Err(HeaderError::Invalid(
                "The JPEG frame precision or component count is invalid.",
            ));
        }
        let width = u32::from(u16::from_be_bytes([hi_x, lo_x]));
        let height = u32::from(u16::from_be_bytes([hi_y, lo_y]));
        if width == 0 {
            return Err(HeaderError::Invalid("JPEG frame width must be nonzero."));
        }
        if height == 0 {
            return Err(HeaderError::Unsupported(
                "JPEG dimensions deferred to a later DNL marker are not supported.",
            ));
        }
        let mut seen = [false; 256];
        for _ in 0..n {
            let [id, sampling, quantization] = self.read::<3>()?;
            if seen[usize::from(id)]
                || !(1..=4).contains(&(sampling >> 4))
                || !(1..=4).contains(&(sampling & 0x0f))
                || quantization > if lossless { 0 } else { 3 }
            {
                return Err(HeaderError::Invalid(
                    "The JPEG frame component identifiers, sampling, or table selectors are invalid.",
                ));
            }
            seen[usize::from(id)] = true;
        }
        Ok((width, height))
    }
}

/// Read at most the first supported frame header from a regular file, starting
/// at offset zero. Encoded dimensions are not orientation-corrected. File and
/// resource limits are checked before any read or seek. No allocations depend
/// on file-provided lengths.
pub(crate) fn inspect(reader: &mut (impl Read + Seek), file_len: u64) -> Result<(u32, u32)> {
    let mut cursor = Cursor {
        reader,
        file_len,
        offset: 0,
        fill_bytes: 0,
    };
    if cursor.read::<2>()? != [0xff, 0xd8] {
        return Err(HeaderError::Invalid("The JPEG signature is invalid."));
    }
    for _ in 0..MAX_MARKERS {
        let marker = cursor.marker()?;
        match marker {
            // Non-differential sequential, progressive and lossless T.81
            // frames, in both Huffman and arithmetic coding variants.
            0xc0..=0xc3 | 0xc9..=0xcb => {
                let length = cursor.length()?;
                return cursor.frame(marker, length);
            }
            // APPn, COM, DHT, DAC, DQT and DRI are length-delimited.
            // The payload is outside the scope of this dimension check.
            0xe0..=0xef | 0xfe | 0xc4 | 0xcc | 0xdb | 0xdd => {
                let length = cursor.length()?;
                cursor.skip((length - 2) as u64)?;
            }
            // TEM is standalone, not a length-delimited segment.
            0x01 => {}
            0xd0..=0xd9 | 0xda | 0xdc => {
                return Err(HeaderError::Invalid(
                    "Unexpected JPEG restart, image, scan, or DNL marker before the frame header.",
                ));
            }
            // Differential/hierarchical, JPEG extension and reserved
            // markers: do not assume their payload or dimensions.
            _ => {
                return Err(HeaderError::Unsupported(
                    "This JPEG frame process or marker is not supported by the header check.",
                ));
            }
        }
    }
    Err(HeaderError::Limit)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{self, Cursor as IoCursor};

    fn frame(marker: u8, precision: u8, width: u16, height: u16, n: u8) -> Vec<u8> {
        let mut data = vec![0xff, marker];
        data.extend_from_slice(&(8 + 3 * u16::from(n)).to_be_bytes());
        data.push(precision);
        data.extend_from_slice(&height.to_be_bytes());
        data.extend_from_slice(&width.to_be_bytes());
        data.push(n);
        for id in 0..n {
            data.extend_from_slice(&[id, 0x11, 0]);
        }
        data
    }

    fn jpeg(frame: &[u8]) -> Vec<u8> {
        [[0xff, 0xd8].as_slice(), frame].concat()
    }

    fn parse(data: &[u8]) -> Result<(u32, u32)> {
        inspect(&mut IoCursor::new(data), data.len() as u64)
    }

    #[test]
    fn real_frame_shapes_and_malformed_fields() {
        for marker in [0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc9, 0xca, 0xcb] {
            for precision in 0..=17 {
                for count in [0, 1, 4, 5, 255] {
                    let data = jpeg(&frame(marker, precision, 65_535, 1, count));
                    let result = parse(&data);
                    if marker == 0xc5 {
                        assert!(matches!(result, Err(HeaderError::Unsupported(_))));
                        continue;
                    }
                    let valid = count > 0
                        && (!matches!(marker, 0xc2 | 0xca) || count <= 4)
                        && match marker {
                            0xc0 => precision == 8,
                            0xc3 | 0xcb => (2..=16).contains(&precision),
                            _ => matches!(precision, 8 | 12),
                        };
                    assert_eq!(result.is_ok(), valid, "{marker:x} {precision} {count}");
                    if valid {
                        assert_eq!(result, Ok((65_535, 1)));
                    }
                }
            }
        }
        for (width, height) in [(0, 1), (1, 0)] {
            let result = parse(&jpeg(&frame(0xc0, 8, width, height, 1)));
            if width == 0 {
                assert!(matches!(result, Err(HeaderError::Invalid(_))));
            } else {
                assert!(matches!(result, Err(HeaderError::Unsupported(_))));
            }
        }
        let good = jpeg(&frame(0xc0, 8, 37, 19, 3));
        for end in 0..good.len() {
            assert!(matches!(parse(&good[..end]), Err(HeaderError::Invalid(_))));
        }
        for (index, value) in [(0, 0), (5, 8), (13, 0x00), (14, 4), (15, 0)] {
            let mut bad = good.clone();
            bad[index] = value;
            assert!(
                matches!(parse(&bad), Err(HeaderError::Invalid(_))),
                "{index}"
            );
        }
        assert_eq!(parse(&good), Ok((37, 19)));
    }

    #[test]
    fn actual_baseline_progressive_grayscale_and_cmyk_files() {
        // Original synthetic patterns encoded by Pillow/libjpeg, not
        // hand-written frame markers. Raw dimensions deliberately differ
        // from the display orientation for the EXIF-rotated fixture.
        for (bytes, expected) in [
            (
                include_bytes!("../tests/fixtures/jpeg/baseline-exif.jpg").as_slice(),
                (17, 29),
            ),
            (
                include_bytes!("../tests/fixtures/jpeg/progressive.jpg").as_slice(),
                (41, 13),
            ),
            (
                include_bytes!("../tests/fixtures/jpeg/gray.jpg").as_slice(),
                (8, 19),
            ),
            (
                include_bytes!("../tests/fixtures/jpeg/cmyk.jpg").as_slice(),
                (25, 7),
            ),
        ] {
            assert_eq!(parse(bytes), Ok(expected));
            let mut cursor = IoCursor::new(bytes);
            assert_eq!(inspect(&mut cursor, bytes.len() as u64), Ok(expected));
            let frame_end = cursor.position() as usize;
            assert!(frame_end < bytes.len());
            assert_eq!(parse(&bytes[..frame_end]), Ok(expected));
            for end in 0..frame_end {
                assert!(matches!(parse(&bytes[..end]), Err(HeaderError::Invalid(_))));
            }
        }
    }

    #[test]
    fn skips_payloads_and_accepts_marker_fill_without_sampling_body() {
        struct Probe {
            inner: IoCursor<Vec<u8>>,
            bytes_read: usize,
        }
        impl Read for Probe {
            fn read(&mut self, output: &mut [u8]) -> io::Result<usize> {
                let n = self.inner.read(output)?;
                self.bytes_read += n;
                Ok(n)
            }
        }
        impl Seek for Probe {
            fn seek(&mut self, position: SeekFrom) -> io::Result<u64> {
                self.inner.seek(position)
            }
        }

        let mut data = vec![0xff, 0xd8, 0xff, 0xff, 0xe1, 0xff, 0xff];
        data.resize(data.len() + 65_533, 0x42);
        data.extend_from_slice(&[0xff, 0x01, 0xff, 0xfe, 0, 2]);
        data.extend(frame(0xc2, 8, 123, 456, 3));
        let frame_end = data.len();
        data.resize(data.len() + 100_000, 0x55);
        let len = data.len() as u64;
        let mut probe = Probe {
            inner: IoCursor::new(data),
            bytes_read: 0,
        };
        assert_eq!(inspect(&mut probe, len), Ok((123, 456)));
        assert_eq!(probe.inner.position(), frame_end as u64);
        assert_eq!(probe.bytes_read, frame_end - 65_533);
    }

    #[test]
    fn exact_header_offset_marker_and_fill_limits() {
        let sof = frame(0xc0, 8, 1, 1, 1);
        let mut data = vec![0xff, 0xd8];
        // Fit an SOF precisely at the 1 MiB cap with legal APP lengths.
        let mut skip = MAX_HEADER_OFFSET as usize - data.len() - sof.len();
        while skip > 0 {
            let total = skip.min(65_537);
            data.extend([0xff, 0xe2]);
            data.extend(((total - 2) as u16).to_be_bytes());
            data.resize(data.len() + total - 4, 0);
            skip -= total;
        }
        data.extend(&sof);
        assert_eq!(data.len() as u64, MAX_HEADER_OFFSET);
        assert_eq!(parse(&data), Ok((1, 1)));
        data.insert(data.len() - sof.len() + 1, 0xff);
        assert_eq!(parse(&data), Err(HeaderError::Limit));

        for count in [MAX_MARKERS - 1, MAX_MARKERS] {
            let mut bytes = vec![0xff, 0xd8];
            for _ in 0..count {
                bytes.extend([0xff, 0xfe, 0, 2]);
            }
            bytes.extend(&sof);
            assert_eq!(
                parse(&bytes),
                if count < MAX_MARKERS {
                    Ok((1, 1))
                } else {
                    Err(HeaderError::Limit)
                }
            );
        }
        for count in [MAX_FILL_BYTES, MAX_FILL_BYTES + 1] {
            let mut bytes = vec![0xff, 0xd8];
            bytes.resize(bytes.len() + count, 0xff);
            bytes.extend(&sof);
            assert_eq!(
                parse(&bytes),
                if count == MAX_FILL_BYTES {
                    Ok((1, 1))
                } else {
                    Err(HeaderError::Limit)
                }
            );
        }
    }

    #[test]
    fn reports_malformed_bounds_io_and_unsupported_markers_distinctly() {
        for bytes in [
            vec![0xff, 0xd8, 0xff, 0xe1, 0, 1],
            vec![0xff, 0xd8, 0xff, 0xe1, 0, 8, 1],
            vec![0xff, 0xd8, 0xff, 0x00],
            vec![0xff, 0xd8, 0xff, 0xda, 0, 2],
            vec![0xff, 0xd8, 0xff, 0xd9],
            vec![0xff, 0xd8, 0xff, 0xd0],
            vec![0xff, 0xd8, 0xff, 0xd8],
            vec![0xff, 0xd8, 0x42, 0x43],
        ] {
            assert!(
                matches!(parse(&bytes), Err(HeaderError::Invalid(_))),
                "{bytes:?}"
            );
        }
        for marker in [0xc5, 0xc6, 0xc7, 0xc8, 0xcd, 0xce, 0xcf, 0xde, 0xdf, 0xf7] {
            assert!(matches!(
                parse(&[0xff, 0xd8, 0xff, marker]),
                Err(HeaderError::Unsupported(_))
            ));
        }
        assert_eq!(
            inspect(&mut IoCursor::new([0xff, 0xd8, 0xff]), 100),
            Err(HeaderError::Io)
        );
    }
}
