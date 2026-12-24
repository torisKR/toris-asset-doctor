//! Reopen only observed, regular files from a trusted, quiescent project.
//! Portable metadata checks can detect many replacements between passes;
//! they are deliberately not an atomic, hostile-filesystem race guarantee.
use crate::duplicates::Failure;
use crate::model::{ScanReport, MAX_ENTRIES};
use crate::scan::{checked_root, linked, safe_component};
use std::{
    collections::BTreeMap,
    ffi::OsStr,
    fs::{self, File, Metadata},
    path::{Component, Path, PathBuf},
    time::SystemTime,
};

#[derive(Debug, Clone, PartialEq, Eq)]
struct Stamp {
    bytes: u64,
    modified: SystemTime,
    #[cfg(unix)]
    identity: (u64, u64, i64, i64),
    // Rust 1.85 exposes timestamps and attributes portably on Windows, but
    // not a stable volume/file ID. Same-size replacement with preserved
    // metadata may evade this best-effort check. Never claim race safety.
    #[cfg(windows)]
    identity: (u64, u32),
}
impl Stamp {
    fn from(md: &Metadata, rel: &str) -> Result<Self, Failure> {
        #[cfg(unix)]
        use std::os::unix::fs::MetadataExt;
        #[cfg(windows)]
        use std::os::windows::fs::MetadataExt;
        Ok(Self {
            bytes: md.len(),
            modified: md
                .modified()
                .map_err(|_| Failure::at("DUPLICATE_STAT_FAILED", rel))?,
            #[cfg(unix)]
            identity: (md.dev(), md.ino(), md.ctime(), md.ctime_nsec()),
            #[cfg(windows)]
            identity: (md.creation_time(), md.file_attributes()),
        })
    }
}

fn valid_relative(rel: &str, root_allowed: bool) -> bool {
    if rel == "." {
        return root_allowed;
    }
    rel.split('/').all(|part| {
        let name = OsStr::new(part);
        let mut components = Path::new(part).components();
        safe_component(name).is_some()
            && matches!(components.next(), Some(Component::Normal(n)) if n == name)
            && components.next().is_none()
    })
}
fn check_relative(rel: &str, root_allowed: bool) -> Result<(), Failure> {
    if valid_relative(rel, root_allowed) {
        Ok(())
    } else {
        // Do not disclose an invalid or possibly absolute/control-laden name.
        Err(Failure::at("DUPLICATE_INVALID_PATH", "."))
    }
}
fn file_stamp(md: &Metadata, rel: &str) -> Result<Stamp, Failure> {
    if linked(md) || !md.is_file() {
        return Err(Failure::at("DUPLICATE_LINK_OR_TYPE_CHANGED", rel));
    }
    Stamp::from(md, rel)
}
fn directory_stamp(md: &Metadata, rel: &str) -> Result<Stamp, Failure> {
    if linked(md) || !md.is_dir() {
        return Err(Failure::at("DUPLICATE_LINK_OR_TYPE_CHANGED", rel));
    }
    Stamp::from(md, rel)
}

/// Compare the initial stat, opened handle and post-read handle of the header
/// pass. Called only for the opt-in duplicate scan.
pub(crate) fn verify_header_source(
    rel: &str,
    earlier: &Metadata,
    later: &Metadata,
) -> Result<(), Failure> {
    check_relative(rel, false)?;
    if file_stamp(earlier, rel)? != file_stamp(later, rel)? {
        return Err(Failure::at("DUPLICATE_FILE_CHANGED", rel));
    }
    Ok(())
}

#[derive(Debug)]
struct FileObservation {
    stamp: Stamp,
    width: u32,
    height: u32,
}

#[derive(Debug, Default)]
pub(crate) struct Evidence {
    files: BTreeMap<String, FileObservation>,
    directories: BTreeMap<String, Stamp>,
}
impl Evidence {
    pub(crate) fn observe_file(
        &mut self,
        rel: &str,
        md: &Metadata,
        width: u32,
        height: u32,
    ) -> Result<(), Failure> {
        check_relative(rel, false)?;
        let stamp = file_stamp(md, rel)?;
        if self.files.len() >= MAX_ENTRIES || self.files.contains_key(rel) {
            return Err(Failure::at("DUPLICATE_INVALID_INVENTORY", rel));
        }
        self.files.insert(
            rel.to_owned(),
            FileObservation {
                stamp,
                width,
                height,
            },
        );
        Ok(())
    }
    pub(crate) fn observe_dir(&mut self, rel: &str, md: &Metadata) -> Result<(), Failure> {
        check_relative(rel, true)?;
        let stamp = directory_stamp(md, rel)?;
        // The chosen root also counts as an observation but not as an entry.
        if self.directories.len() > MAX_ENTRIES || self.directories.contains_key(rel) {
            return Err(Failure::at("DUPLICATE_INVALID_INVENTORY", rel));
        }
        self.directories.insert(rel.to_owned(), stamp);
        Ok(())
    }
}

#[derive(Debug)]
pub(crate) struct Row {
    pub rel: String,
    pub bytes: u64,
    pub width: u32,
    pub height: u32,
    stamp: Stamp,
}

#[derive(Debug)]
pub(crate) struct Inventory {
    root: PathBuf,
    directories: BTreeMap<String, Stamp>,
    rows: Vec<Row>,
}
impl Inventory {
    /// Bind exactly the header inventory to original file and directory
    /// observations, not fresh metadata from a possibly replaced pathname.
    pub(crate) fn capture(
        root: &Path,
        report: &ScanReport,
        evidence: Evidence,
    ) -> Result<Self, Failure> {
        if !report.complete {
            return Err(Failure::at("DUPLICATE_SOURCE_INCOMPLETE", "."));
        }
        if report.assets.len() > MAX_ENTRIES
            || evidence.files.len() + evidence.directories.len() > MAX_ENTRIES + 1
        {
            return Err(Failure::at("DUPLICATE_INPUT_LIMIT", "."));
        }
        if !evidence.directories.contains_key(".") || report.assets.len() != evidence.files.len() {
            return Err(Failure::at("DUPLICATE_INVALID_INVENTORY", "."));
        }
        let root = checked_root(root).map_err(|_| Failure::at("DUPLICATE_ROOT_CHANGED", "."))?;
        let mut assets: Vec<_> = report.assets.iter().collect();
        assets.sort_unstable_by(|a, b| a.path.cmp(&b.path));
        let mut rows = Vec::with_capacity(evidence.files.len());
        for (asset, (rel, observed)) in assets.into_iter().zip(evidence.files) {
            if !valid_relative(&asset.path, false)
                || asset.path != rel
                || asset.bytes != observed.stamp.bytes
                || asset.width != observed.width
                || asset.height != observed.height
            {
                return Err(Failure::at("DUPLICATE_INVALID_INVENTORY", "."));
            }
            rows.push(Row {
                rel,
                bytes: observed.stamp.bytes,
                width: observed.width,
                height: observed.height,
                stamp: observed.stamp,
            });
        }
        let inventory = Self {
            root,
            directories: evidence.directories,
            rows,
        };
        inventory.verify_all()?;
        Ok(inventory)
    }

    pub(crate) fn rows(&self) -> &[Row] {
        &self.rows
    }

    fn verify_directory_at(&self, path: &Path, rel: &str) -> Result<(), Failure> {
        let expected = self
            .directories
            .get(rel)
            .ok_or_else(|| Failure::at("DUPLICATE_INVALID_INVENTORY", rel))?;
        let md =
            fs::symlink_metadata(path).map_err(|_| Failure::at("DUPLICATE_STAT_FAILED", rel))?;
        if directory_stamp(&md, rel)? != *expected {
            return Err(Failure::at("DUPLICATE_DIRECTORY_CHANGED", rel));
        }
        Ok(())
    }

    /// Check the original chosen root, then each directory in a path before
    /// joining the next component; no canonicalize of a discovered link.
    fn checked_directory(&self, rel: &str) -> Result<PathBuf, Failure> {
        check_relative(rel, true)?;
        let mut path =
            checked_root(&self.root).map_err(|_| Failure::at("DUPLICATE_ROOT_CHANGED", "."))?;
        self.verify_directory_at(&path, ".")?;
        if rel == "." {
            return Ok(path);
        }
        let mut prefix = String::with_capacity(rel.len());
        for part in rel.split('/') {
            path.push(part);
            if !prefix.is_empty() {
                prefix.push('/');
            }
            prefix.push_str(part);
            self.verify_directory_at(&path, &prefix)?;
        }
        Ok(path)
    }

    fn verify_path(&self, row: &Row) -> Result<PathBuf, Failure> {
        check_relative(&row.rel, false)?;
        let (dir, name) = row.rel.rsplit_once('/').unwrap_or((".", row.rel.as_str()));
        let path = self.checked_directory(dir)?.join(name);
        let md = fs::symlink_metadata(&path)
            .map_err(|_| Failure::at("DUPLICATE_STAT_FAILED", &row.rel))?;
        if file_stamp(&md, &row.rel)? != row.stamp {
            return Err(Failure::at("DUPLICATE_FILE_CHANGED", &row.rel));
        }
        Ok(path)
    }
    fn verify_handle(file: &File, row: &Row) -> Result<(), Failure> {
        let md = file
            .metadata()
            .map_err(|_| Failure::at("DUPLICATE_STAT_FAILED", &row.rel))?;
        if file_stamp(&md, &row.rel)? != row.stamp {
            return Err(Failure::at("DUPLICATE_FILE_CHANGED", &row.rel));
        }
        Ok(())
    }

    pub(crate) fn open_row(&self, row: &Row) -> Result<File, Failure> {
        let path = self.verify_path(row)?;
        let file = File::open(path).map_err(|_| Failure::at("DUPLICATE_OPEN_FAILED", &row.rel))?;
        self.verify_open(&file, row)?;
        Ok(file)
    }

    /// Validate the same already-open handle AND the intended observed path.
    pub(crate) fn verify_open(&self, file: &File, row: &Row) -> Result<(), Failure> {
        Self::verify_handle(file, row)?;
        self.verify_path(row)?;
        Ok(())
    }

    /// Detect changes even to directories that initially contained no PNGs,
    /// since a newly-added file in an inventoried directory invalidates the
    /// claim that the old duplicate groups describe the complete project.
    pub(crate) fn verify_all(&self) -> Result<(), Failure> {
        for rel in self.directories.keys() {
            self.checked_directory(rel)?;
        }
        for row in &self.rows {
            self.verify_path(row)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{model::Limits, scan::scan_observed};
    use std::io::Read;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::{SystemTime, UNIX_EPOCH};
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    struct Project(PathBuf);
    impl Project {
        fn new() -> Self {
            let stamp = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos();
            let root = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "tad-dupe-evidence-{}-{stamp}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&root).unwrap();
            Self(root)
        }
        fn put(&self, rel: &str, tail: u8) {
            let path = self.0.join(rel);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            let mut png = vec![0; 34];
            png[..8].copy_from_slice(b"\x89PNG\r\n\x1a\n");
            png[8..12].copy_from_slice(&13_u32.to_be_bytes());
            png[12..16].copy_from_slice(b"IHDR");
            png[16..20].copy_from_slice(&1_u32.to_be_bytes());
            png[20..24].copy_from_slice(&1_u32.to_be_bytes());
            png[24] = 8;
            png[25] = 6;
            png[33] = tail;
            fs::write(path, png).unwrap();
        }
        fn observe(&self) -> (ScanReport, Evidence) {
            scan_observed(&self.0, &Limits::default()).unwrap()
        }
    }
    impl Drop for Project {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    #[test]
    fn original_inventory_opens_exact_paths_in_deterministic_order() {
        let p = Project::new();
        p.put("z.png", 6);
        p.put("a/눈.png", 5);
        fs::create_dir(p.0.join("empty")).unwrap();
        let (report, evidence) = p.observe();
        let plain = crate::scan::scan(&p.0, &Limits::default()).unwrap();
        assert_eq!(report, plain);
        let inv = Inventory::capture(&p.0, &report, evidence).unwrap();
        assert_eq!(
            inv.rows()
                .iter()
                .map(|r| r.rel.as_str())
                .collect::<Vec<_>>(),
            ["a/눈.png", "z.png"]
        );
        for (row, tail) in inv.rows().iter().zip([5, 6]) {
            let mut file = inv.open_row(row).unwrap();
            let mut data = Vec::new();
            file.read_to_end(&mut data).unwrap();
            assert_eq!((row.bytes, row.width, row.height), (34, 1, 1));
            assert_eq!(data[33], tail);
            inv.verify_open(&file, row).unwrap();
        }
        inv.verify_all().unwrap();
    }

    #[test]
    fn newly_created_file_in_originally_empty_directory_invalidates_claim() {
        let p = Project::new();
        p.put("asset.png", 0);
        fs::create_dir(p.0.join("empty")).unwrap();
        let (report, evidence) = p.observe();
        // Metadata clocks can be coarse on some volumes. Force an observable
        // directory identity change rather than assuming wall-clock granularity.
        fs::rename(p.0.join("empty"), p.0.join("old-empty")).unwrap();
        p.put("empty/new.png", 1);
        assert!(Inventory::capture(&p.0, &report, evidence).is_err());
    }

    #[test]
    fn same_size_replacement_and_open_handle_path_disagreement_fail() {
        let p = Project::new();
        p.put("snap.png", 1);
        let replacement = Project::new();
        replacement.put("other.png", 2);
        let (report, evidence) = p.observe();
        let inv = Inventory::capture(&p.0, &report, evidence).unwrap();
        let original = &inv.rows()[0];
        let file = inv.open_row(original).unwrap();
        let outside = File::open(replacement.0.join("other.png")).unwrap();
        #[cfg(unix)]
        assert!(inv.verify_open(&outside, original).is_err());
        // Drop handles before replacing to preserve Windows semantics.
        drop(outside);
        drop(file);
        fs::rename(p.0.join("snap.png"), p.0.join("old.png")).unwrap();
        p.put("snap.png", 3);
        assert!(inv.open_row(original).is_err());
        assert!(inv.verify_all().is_err());
    }

    #[test]
    fn invalid_report_cannot_reopen_absolute_parent_or_ambiguous_paths() {
        let p = Project::new();
        p.put("safe.png", 1);
        for invalid in [
            "/outside.png",
            "../safe.png",
            "./safe.png",
            "a//safe.png",
            "a/../safe.png",
            "a\\safe.png",
            "line\nsafe.png",
            "",
        ] {
            let (mut report, evidence) = p.observe();
            report.assets[0].path = invalid.into();
            let err = Inventory::capture(&p.0, &report, evidence).unwrap_err();
            assert_eq!(err.code, "DUPLICATE_INVALID_INVENTORY");
            assert_eq!(err.path, ".");
        }
    }

    #[test]
    fn public_inventory_metadata_must_match_original_observation() {
        let p = Project::new();
        p.put("safe.png", 1);
        for field in ["width", "height", "bytes"] {
            let (mut report, evidence) = p.observe();
            match field {
                "width" => report.assets[0].width += 1,
                "height" => report.assets[0].height += 1,
                _ => report.assets[0].bytes += 1,
            }
            let err = Inventory::capture(&p.0, &report, evidence).unwrap_err();
            assert_eq!(err.code, "DUPLICATE_INVALID_INVENTORY");
        }
    }

    #[cfg(unix)]
    #[test]
    fn observed_file_and_directory_replaced_with_links_are_refused() {
        use std::os::unix::fs::symlink;
        let outside = Project::new();
        outside.put("outside-only.png", 4);
        for mode in ["file", "directory", "root"] {
            let p = Project::new();
            p.put("nested/a.png", 1);
            let (report, evidence) = p.observe();
            let inv = Inventory::capture(&p.0, &report, evidence).unwrap();
            let row = &inv.rows()[0];
            match mode {
                "file" => {
                    fs::rename(p.0.join("nested/a.png"), p.0.join("nested/old.png")).unwrap();
                    symlink(outside.0.join("outside-only.png"), p.0.join("nested/a.png")).unwrap();
                }
                "directory" => {
                    fs::rename(p.0.join("nested"), p.0.join("old")).unwrap();
                    symlink(&outside.0, p.0.join("nested")).unwrap();
                }
                _ => {
                    let backup = p.0.with_extension("saved");
                    fs::rename(&p.0, &backup).unwrap();
                    symlink(&outside.0, &p.0).unwrap();
                    let err = inv.open_row(row).unwrap_err();
                    assert_eq!(err.code, "DUPLICATE_ROOT_CHANGED");
                    assert!(!format!("{err:?}").contains(outside.0.to_str().unwrap()));
                    fs::remove_file(&p.0).unwrap();
                    fs::rename(backup, &p.0).unwrap();
                    continue;
                }
            }
            let err = inv.open_row(row).unwrap_err();
            assert!(!format!("{err:?}").contains(outside.0.to_str().unwrap()));
            assert!(!format!("{err:?}").contains("outside-only.png"));
            assert!(inv.verify_all().is_err());
        }
    }
}
