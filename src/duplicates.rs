//! Optional experimental analysis for a trusted, quiescent tree; no hashing,
//! pixel decoding, file writes or absolute paths in results. This compares the
//! accepted PNG inventory, NOT arbitrary additions after it was enumerated.
//! Portable path/metadata checks are not atomic protection against active races.

use crate::duplicate_files::{Inventory, Row};
use std::{collections::BTreeMap, io::Read};

const BLOCK: usize = 16 * 1024;
pub const MAX_READ_BYTES: u64 = 64 * 1024 * 1024;
pub const MAX_COMPARISONS: u32 = 16_384;

#[derive(Clone, Copy, Debug)]
pub struct Budget {
    /// Total file payload bytes actually read, BOTH sides of every comparison.
    pub bytes: u64,
    pub comparisons: u32,
}
impl Default for Budget {
    fn default() -> Self {
        Self {
            bytes: MAX_READ_BYTES,
            comparisons: MAX_COMPARISONS,
        }
    }
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Failure {
    pub code: &'static str,
    pub path: String,
}
impl Failure {
    pub(crate) fn at(code: &'static str, path: &str) -> Self {
        Self {
            code,
            path: path.to_owned(),
        }
    }
}
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Group {
    pub bytes_per_file: u64,
    pub paths: Vec<String>,
}
#[derive(Default, Copy, Clone, Debug, Eq, PartialEq)]
pub struct Meter {
    pub bytes_read: u64,
    pub comparisons: u32,
}
#[derive(Debug)]
pub struct ResultSet {
    pub complete: bool,
    pub groups: Vec<Group>,
    pub error: Option<Failure>,
    pub meter: Meter,
}
impl ResultSet {
    pub(crate) fn failed(reason: Failure, meter: Meter) -> Self {
        Self {
            complete: false,
            groups: Vec::new(),
            error: Some(reason),
            meter,
        }
    }
}

fn equal(
    inv: &Inventory,
    a: &Row,
    b: &Row,
    budget: Budget,
    meter: &mut Meter,
) -> Result<bool, Failure> {
    debug_assert_eq!(a.bytes, b.bytes);
    if meter.comparisons == budget.comparisons {
        return Err(Failure::at("DUPLICATE_COMPARISON_LIMIT", &b.rel));
    }
    meter.comparisons += 1;
    let mut left = inv.open_row(a)?;
    let mut right = inv.open_row(b)?;
    let mut lb = [0u8; BLOCK];
    let mut rb = [0u8; BLOCK];
    let mut todo = a.bytes;
    let mut matched = true;
    while todo != 0 {
        // Reserve space for BOTH sides. Short reads still count individually.
        let n = todo
            .min(BLOCK as u64)
            .min((budget.bytes - meter.bytes_read) / 2) as usize;
        if n == 0 {
            return Err(Failure::at("DUPLICATE_BYTE_LIMIT", &b.rel));
        }
        read_chunk(&mut left, &mut lb[..n], meter, &a.rel)?;
        read_chunk(&mut right, &mut rb[..n], meter, &b.rel)?;
        if lb[..n] != rb[..n] {
            matched = false;
            break;
        }
        todo -= n as u64;
    }
    inv.verify_open(&left, a)?;
    inv.verify_open(&right, b)?;
    Ok(matched)
}
fn groups(inv: &Inventory, budget: Budget, meter: &mut Meter) -> Result<Vec<Group>, Failure> {
    if budget.bytes > MAX_READ_BYTES || budget.comparisons > MAX_COMPARISONS {
        return Err(Failure::at("DUPLICATE_INVALID_BUDGET", ""));
    }
    // Equal bytes necessarily imply equal encoded size and IHDR dimensions.
    // These cheap rejection keys never establish equality by themselves.
    let mut buckets: BTreeMap<(u64, u32, u32), Vec<&Row>> = BTreeMap::new();
    for row in inv.rows() {
        buckets
            .entry((row.bytes, row.width, row.height))
            .or_default()
            .push(row);
    }
    let mut out = Vec::new();
    for ((bytes, _, _), bucket) in buckets {
        if bucket.len() < 2 {
            continue;
        }
        let mut classes: Vec<Vec<&Row>> = Vec::new();
        'candidate: for row in bucket {
            for class in &mut classes {
                if equal(inv, class[0], row, budget, meter)? {
                    class.push(row);
                    continue 'candidate;
                }
            }
            classes.push(vec![row]);
        }
        for class in classes.into_iter().filter(|c| c.len() > 1) {
            out.push(Group {
                bytes_per_file: bytes,
                paths: class.into_iter().map(|r| r.rel.clone()).collect(),
            });
        }
    }
    // No tentative group survives a detected change, including a changed
    // singleton that could otherwise invalidate the initial size grouping.
    inv.verify_all()?;
    out.sort_unstable_by(|a, b| a.paths[0].cmp(&b.paths[0]));
    Ok(out)
}
pub fn compare(inv: &Inventory, budget: Budget) -> ResultSet {
    let mut meter = Meter::default();
    match groups(inv, budget, &mut meter) {
        Ok(groups) => ResultSet {
            complete: true,
            groups,
            error: None,
            meter,
        },
        Err(e) => ResultSet::failed(e, meter),
    }
}

fn read_chunk(
    file: &mut impl Read,
    mut dest: &mut [u8],
    meter: &mut Meter,
    path: &str,
) -> Result<(), Failure> {
    while !dest.is_empty() {
        let n = file
            .read(dest)
            .map_err(|_| Failure::at("DUPLICATE_READ_FAILED", path))?;
        if n == 0 {
            return Err(Failure::at("DUPLICATE_FILE_CHANGED", path));
        }
        meter.bytes_read += n as u64;
        dest = &mut dest[n..];
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{duplicate_files::Inventory, model::Limits, scan::scan_observed};
    use std::{
        env, fs, io,
        path::PathBuf,
        sync::atomic::{AtomicUsize, Ordering},
    };

    static NEXT: AtomicUsize = AtomicUsize::new(0);
    struct Files(PathBuf);
    impl Files {
        fn new() -> Self {
            let base = fs::canonicalize(env::temp_dir()).unwrap();
            loop {
                let p = base.join(format!(
                    "tad-equal-unit-{}-{}",
                    std::process::id(),
                    NEXT.fetch_add(1, Ordering::Relaxed)
                ));
                match fs::create_dir(&p) {
                    Ok(()) => return Self(p),
                    Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
                    Err(e) => panic!("{e}"),
                }
            }
        }
        // Header-valid byte fixtures; separate end-to-end checks use decoded PNGs.
        fn write(&self, name: &str, payload: &[u8]) -> u64 {
            self.write_geometry(name, payload, 5, 7)
        }
        fn write_geometry(&self, name: &str, payload: &[u8], w: u32, h: u32) -> u64 {
            let mut image = vec![0u8; 33];
            image[..8].copy_from_slice(b"\x89PNG\r\n\x1a\n");
            image[8..12].copy_from_slice(&13u32.to_be_bytes());
            image[12..16].copy_from_slice(b"IHDR");
            image[16..20].copy_from_slice(&w.to_be_bytes());
            image[20..24].copy_from_slice(&h.to_be_bytes());
            image[24] = 8;
            image[25] = 6;
            image.extend_from_slice(payload);
            let dest = self.0.join(name);
            fs::create_dir_all(dest.parent().unwrap()).unwrap();
            fs::write(dest, &image).unwrap();
            image.len() as u64
        }
        fn inventory(&self) -> Inventory {
            let (mut report, stamps) = scan_observed(&self.0, &Limits::default()).unwrap();
            assert!(report.complete);
            report.assets.reverse();
            Inventory::capture(&self.0, &report, stamps).unwrap()
        }
    }
    impl Drop for Files {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    fn limits(bytes: u64, comparisons: u32) -> Budget {
        Budget { bytes, comparisons }
    }
    fn incomplete(r: &ResultSet, code: &str) {
        assert!(!r.complete);
        assert!(r.groups.is_empty());
        assert_eq!(r.error.as_ref().unwrap().code, code);
    }

    #[test]
    fn last_byte_and_middle_differences_do_not_match_despite_equal_sizes() {
        let p = Files::new();
        let original = vec![17; BLOCK * 3 + 7];
        let mut middle = original.clone();
        middle[BLOCK + 3] = 22;
        let mut last = original.clone();
        *last.last_mut().unwrap() = 31;
        let bytes = p.write("z/copy.png", &original);
        p.write("near/middle.png", &middle);
        p.write("art/hero.png", &original);
        p.write("near/last.png", &last);
        let smaller = p.write("b/two.png", b"short");
        p.write("a/one.png", b"short");
        p.write("singleton.png", b"other size");
        let result = compare(&p.inventory(), Budget::default());
        assert!(result.complete);
        assert_eq!(
            result.groups,
            [
                Group {
                    bytes_per_file: smaller,
                    paths: vec!["a/one.png".into(), "b/two.png".into()]
                },
                Group {
                    bytes_per_file: bytes,
                    paths: vec!["art/hero.png".into(), "z/copy.png".into()]
                },
            ]
        );
    }
    #[test]
    fn identical_files_use_one_representative_and_exact_double_sided_read_budget() {
        let p = Files::new();
        let n = p.write("3.png", b"all bytes matter");
        p.write("1.png", b"all bytes matter");
        p.write("2.png", b"all bytes matter");
        let inv = p.inventory();
        let full = compare(&inv, limits(n * 4, 2));
        assert!(full.complete);
        assert_eq!(full.groups.len(), 1);
        assert_eq!(full.groups[0].paths, ["1.png", "2.png", "3.png"]);
        assert_eq!(
            full.meter,
            Meter {
                bytes_read: n * 4,
                comparisons: 2
            }
        );
        let limited = compare(&inv, limits(n * 4 - 1, 2));
        incomplete(&limited, "DUPLICATE_BYTE_LIMIT");
        assert_eq!(limited.meter.bytes_read, n * 4 - 2);
        let count = compare(&inv, limits(n * 4, 1));
        incomplete(&count, "DUPLICATE_COMPARISON_LIMIT");
        assert_eq!(
            count.meter,
            Meter {
                bytes_read: n * 2,
                comparisons: 1
            }
        );
    }
    #[test]
    fn unique_sizes_do_not_open_payloads_or_spend_comparisons() {
        let p = Files::new();
        for n in 0..24 {
            p.write(&format!("f{n}.png"), &vec![0; n]);
        }
        let r = compare(&p.inventory(), limits(0, 0));
        assert!(r.complete && r.groups.is_empty());
        assert_eq!(r.meter, Meter::default());
    }
    #[test]
    fn equal_file_sizes_with_distinct_header_geometry_do_not_spend_payload_budget() {
        let p = Files::new();
        p.write_geometry("wide.png", b"same length", 9, 2);
        p.write_geometry("tall.png", b"same length", 2, 9);
        p.write_geometry("square.png", b"same length", 3, 3);
        let r = compare(&p.inventory(), limits(0, 0));
        assert!(r.complete && r.groups.is_empty());
        assert_eq!(r.meter, Meter::default());
    }
    #[test]
    fn early_mismatch_can_complete_under_small_budget_without_claiming_prefix_equality() {
        let p = Files::new();
        p.write("a.png", &vec![1; BLOCK * 3]);
        p.write("b.png", &vec![2; BLOCK * 3]);
        let inv = p.inventory();
        let r = compare(&inv, limits(68, 1));
        assert!(r.complete && r.groups.is_empty());
        assert_eq!(
            r.meter,
            Meter {
                bytes_read: 68,
                comparisons: 1
            }
        );
        let r = compare(&inv, limits(66, 1));
        incomplete(&r, "DUPLICATE_BYTE_LIMIT");
        assert_eq!(r.meter.bytes_read, 66);
    }
    #[test]
    fn later_limit_withholds_earlier_confirmed_group() {
        let p = Files::new();
        let n = p.write("small1.png", b"x");
        p.write("small2.png", b"x");
        p.write("big1.png", b"xx");
        p.write("big2.png", b"xx");
        let inv = p.inventory();
        let r = compare(&inv, limits(2 * n, 8));
        incomplete(&r, "DUPLICATE_BYTE_LIMIT");
        assert_eq!(r.meter.bytes_read, 2 * n);
        let all = compare(&inv, Budget::default());
        assert_eq!(all.groups.len(), 2);
    }
    #[test]
    fn hard_limits_cannot_be_raised_by_callers() {
        let p = Files::new();
        let inv = p.inventory();
        for limits in [limits(u64::MAX, 1), limits(1, u32::MAX)] {
            let r = compare(&inv, limits);
            incomplete(&r, "DUPLICATE_INVALID_BUDGET");
            assert_eq!(r.meter, Meter::default());
        }
    }
    #[test]
    fn short_reads_and_post_prefix_io_errors_are_accounted_for() {
        struct Fault {
            step: u8,
            fail: bool,
        }
        impl io::Read for Fault {
            fn read(&mut self, d: &mut [u8]) -> io::Result<usize> {
                self.step += 1;
                if self.step == 1 {
                    d[0] = 42;
                    Ok(1)
                } else if self.fail {
                    Err(io::Error::other("synthetic read failure"))
                } else {
                    Ok(0)
                }
            }
        }
        for (fail, code) in [
            (false, "DUPLICATE_FILE_CHANGED"),
            (true, "DUPLICATE_READ_FAILED"),
        ] {
            let mut meter = Meter::default();
            let mut bytes = [0; 3];
            let e = read_chunk(
                &mut Fault { step: 0, fail },
                &mut bytes,
                &mut meter,
                "x.png",
            )
            .unwrap_err();
            assert_eq!(meter.bytes_read, 1);
            assert_eq!(e.code, code);
            assert_eq!(e.path, "x.png");
        }
    }
}
