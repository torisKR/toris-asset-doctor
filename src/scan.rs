//! Read-only scanner for a trusted, quiescent project tree.
//! Never intentionally traverse symbolic links or Windows reparse points.
//! Metadata checks are not a sandbox against concurrent path replacement.
//! Only the first 33 bytes of each regular PNG are read (signature and IHDR
//! including space for the CRC). No CRC, later-chunk or pixel validation.
//! Opt-in JPEG inspection reads a bounded frame header without loading
//! metadata payloads or decoding pixels. Opt-in static WebP inspection
//! reads bounded RIFF envelopes and dimensions, not image pixels.
use crate::model::{Asset, ImageFormat, Issue, Limits, ScanReport, MAX_DEPTH, MAX_ENTRIES};
use std::{
    env,
    ffi::OsStr,
    fs::{self, File, Metadata},
    io::{self, Read},
    path::{Component, Path, PathBuf},
};

const IGNORED_DIRS: &[&str] = &[
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "target",
    "build",
    "dist",
    ".gradle",
    "Pods",
    ".dart_tool",
    "DerivedData",
    ".next",
    ".godot",
    ".expo",
];
const PNG_SIGNATURE: &[u8; 8] = b"\x89PNG\r\n\x1a\n";
const PNG_HEADER_BYTES: usize = 33;
const PNG_MAX_DIMENSION: u32 = (1 << 31) - 1;

fn linked(md: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if md.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    md.file_type().is_symlink()
}

// Reject links at every supplied root component, including ancestors and
// links followed by a trailing separator or ".". Do not canonicalize a
// symlink alias into a different project. A user can supply the real path.
fn checked_root(requested: &Path) -> Result<PathBuf, String> {
    if requested.as_os_str().is_empty() {
        return Err("Choose an existing project directory.".into());
    }
    if requested.components().any(|c| c == Component::ParentDir) {
        return Err("Choose a direct project directory path without '..'.".into());
    }
    #[cfg(windows)]
    if let Some(Component::Prefix(prefix)) = requested.components().next() {
        use std::os::windows::ffi::OsStrExt;
        if prefix.kind().is_verbatim()
            && requested
                .as_os_str()
                .encode_wide()
                .any(|c| c == u16::from(b'/'))
        {
            return Err("Choose a direct Windows verbatim path with backslashes only.".into());
        }
    }
    let absolute = if requested.is_absolute() {
        requested.to_path_buf()
    } else {
        if matches!(
            requested.components().next(),
            Some(Component::Prefix(_) | Component::RootDir)
        ) {
            return Err("Choose a direct project directory, not a drive-relative path.".into());
        }
        env::current_dir()
            .map_err(|_| "Could not resolve the current directory.".to_owned())?
            .join(requested)
    };
    let mut path = PathBuf::new();
    for component in absolute.components() {
        match component {
            Component::ParentDir => {
                return Err("Choose a direct project directory path without '..'.".into())
            }
            Component::CurDir => {}
            Component::Prefix(_) | Component::RootDir => path.push(component.as_os_str()),
            Component::Normal(name) => {
                path.push(name);
                let md = fs::symlink_metadata(&path)
                    .map_err(|_| "Could not inspect the requested project directory.".to_owned())?;
                if linked(&md) {
                    return Err(
                        "The requested project path contains a link or reparse point. Choose the real directory."
                            .into(),
                    );
                }
                if !md.is_dir() {
                    return Err("The requested project path is not a directory.".into());
                }
            }
        }
    }
    // Also cover a volume root with no Normal component.
    let md = fs::symlink_metadata(&path)
        .map_err(|_| "Could not inspect the requested project directory.".to_owned())?;
    if linked(&md) || !md.is_dir() {
        return Err("Choose a real project directory, not a link.".into());
    }
    Ok(path)
}

fn safe_component(name: &OsStr) -> Option<&str> {
    let text = name.to_str()?;
    // A Unix filename can contain a backslash or terminal escape code. Do
    // not pretend it is a Windows separator or emit a lossy, ambiguous name.
    (!text.is_empty()
        && !text.chars().any(|c| {
            c.is_control()
                || matches!(c, '\\' | '/' | '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{206f}')
        }))
    .then_some(text)
}

// Ordinary Windows filename compatibility, not a claim about every
// filesystem or all namespaces. Components already rejected by safe_component
// are never opened on any platform. Microsoft documents reserved filename
// characters, device names (including superscript digits), and trailing dot/
// space behavior; its Win32 whitespace note also describes leading ASCII space
// normalization during creation.
// https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file
// https://learn.microsoft.com/en-us/troubleshoot/windows-client/shell-experience/file-folder-name-whitespace-characters
fn windows_name_issue(name: &str, format: ImageFormat) -> Option<&'static str> {
    if name
        .chars()
        .any(|c| matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*'))
    {
        return Some(match format {
            ImageFormat::Png => "A relative PNG path component contains characters reserved by Windows. Rename the file or folder.",
            ImageFormat::Jpeg => "A relative JPEG path component contains characters reserved by Windows. Rename the file or folder.",
            ImageFormat::Webp => "A relative WebP path component contains characters reserved by Windows. Rename the file or folder.",
        });
    }
    if name.starts_with(' ') || name.ends_with([' ', '.']) {
        return Some(match format {
            ImageFormat::Png => "A relative PNG path component starts or ends with an ASCII space or ends with a period. Ordinary Windows paths may normalize these names; rename the file or folder.",
            ImageFormat::Jpeg => "A relative JPEG path component starts or ends with an ASCII space or ends with a period. Ordinary Windows paths may normalize these names; rename the file or folder.",
            ImageFormat::Webp => "A relative WebP path component starts or ends with an ASCII space or ends with a period. Ordinary Windows paths may normalize these names; rename the file or folder.",
        });
    }
    let stem = name
        .split('.')
        .next()
        .unwrap_or_default()
        .trim_end_matches(' ')
        .to_ascii_uppercase();
    if matches!(
        stem.as_str(),
        "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$"
    ) || ["COM", "LPT"].iter().any(|prefix| {
        stem.strip_prefix(prefix).is_some_and(|suffix| {
            matches!(
                suffix,
                "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"
            )
        })
    }) {
        return Some(match format {
            ImageFormat::Png => "A relative PNG path component is a reserved Windows device name, even with an extension. Rename the file or folder.",
            ImageFormat::Jpeg => "A relative JPEG path component is a reserved Windows device name, even with an extension. Rename the file or folder.",
            ImageFormat::Webp => "A relative WebP path component is a reserved Windows device name, even with an extension. Rename the file or folder.",
        });
    }
    None
}

// read_dir supplies a single native name. On Windows, an unusual spelling
// exposed by a mounted volume must not become a drive-relative path, device,
// alternate data stream, or trimmed alias when joined to the parent. Never
// pass such a component to symlink_metadata or File::open.
#[cfg(windows)]
pub(crate) fn windows_component_supported(name: &OsStr) -> bool {
    let Some(text) = safe_component(name) else {
        return false;
    };
    let mut components = Path::new(name).components();
    matches!(components.next(), Some(Component::Normal(part)) if part == name)
        && components.next().is_none()
        && windows_name_issue(text, ImageFormat::Png).is_none()
}

fn relative(parent: &str, name: &str) -> String {
    if parent == "." {
        name.to_owned()
    } else {
        format!("{parent}/{name}")
    }
}

fn png_name(name: &OsStr) -> bool {
    Path::new(name)
        .extension()
        .and_then(OsStr::to_str)
        .is_some_and(|extension| extension.eq_ignore_ascii_case("png"))
}

fn jpeg_name(name: &OsStr) -> bool {
    Path::new(name)
        .extension()
        .and_then(OsStr::to_str)
        .is_some_and(|extension| {
            extension.eq_ignore_ascii_case("jpg") || extension.eq_ignore_ascii_case("jpeg")
        })
}

fn webp_name(name: &OsStr) -> bool {
    Path::new(name)
        .extension()
        .and_then(OsStr::to_str)
        .is_some_and(|extension| extension.eq_ignore_ascii_case("webp"))
}

#[cfg(not(windows))]
fn webp_like_after_windows_trim(name: &str) -> bool {
    let trimmed = name.trim_end_matches([' ', '.']);
    trimmed != name && webp_name(OsStr::new(trimmed))
}

#[cfg(not(windows))]
fn jpeg_like_after_windows_trim(name: &str) -> bool {
    let trimmed = name.trim_end_matches([' ', '.']);
    trimmed != name && jpeg_name(OsStr::new(trimmed))
}

// A literal .png extension still defines the inventory. A regular Unix
// filename that would become PNG-like only after ordinary Windows trimming
// is also actionable, but never read as a PNG or added to the inventory.
#[cfg(not(windows))]
fn png_like_after_windows_trim(name: &str) -> bool {
    let trimmed = name.trim_end_matches([' ', '.']);
    trimmed != name && png_name(OsStr::new(trimmed))
}

#[derive(Debug, PartialEq, Eq)]
struct Header {
    width: u32,
    height: u32,
}

// W3C PNG Third Edition, IHDR: https://www.w3.org/TR/png-3/#11IHDR
// A syntactically valid header does NOT establish that the image is decodable.
fn parse_header(bytes: &[u8; PNG_HEADER_BYTES]) -> Result<Header, &'static str> {
    if &bytes[..8] != PNG_SIGNATURE {
        return Err("The PNG signature is invalid.");
    }
    if bytes[8..12] != 13_u32.to_be_bytes() || &bytes[12..16] != b"IHDR" {
        return Err("The first chunk must be a 13-byte IHDR.");
    }
    let width = u32::from_be_bytes(bytes[16..20].try_into().expect("fixed IHDR width"));
    let height = u32::from_be_bytes(bytes[20..24].try_into().expect("fixed IHDR height"));
    if !(1..=PNG_MAX_DIMENSION).contains(&width) || !(1..=PNG_MAX_DIMENSION).contains(&height) {
        return Err("PNG width and height must each be between 1 and 2,147,483,647.");
    }
    let depth = bytes[24];
    let allowed = match bytes[25] {
        0 => matches!(depth, 1 | 2 | 4 | 8 | 16),
        2 | 4 | 6 => matches!(depth, 8 | 16),
        3 => matches!(depth, 1 | 2 | 4 | 8),
        _ => false,
    };
    if !allowed {
        return Err("The PNG bit depth and color type are incompatible.");
    }
    if bytes[26] != 0 || bytes[27] != 0 || bytes[28] > 1 {
        return Err("The PNG compression, filter or interlace method is invalid.");
    }
    Ok(Header { width, height })
}

struct Scanner<'a> {
    report: ScanReport,
    limits: &'a Limits,
    stopped: bool,
}

impl Scanner<'_> {
    fn warn(&mut self, code: &'static str, path: &str, message: &'static str) {
        self.report.issues.push(Issue::warning(code, path, message));
    }

    fn incomplete(&mut self, code: &'static str, path: &str, message: &'static str) {
        self.report.complete = false;
        self.report.issues.push(Issue::error(code, path, message));
    }

    fn scan_png(&mut self, path: &Path, rel: &str, md: Metadata) {
        if md.len() < PNG_HEADER_BYTES as u64 {
            self.warn(
                "PNG_HEADER_INVALID",
                rel,
                "The file is shorter than the PNG signature and IHDR header.",
            );
            return;
        }
        let read = (|| -> io::Result<(Metadata, [u8; PNG_HEADER_BYTES])> {
            let mut file = File::open(path)?;
            let current = file.metadata()?;
            if linked(&current) || !current.is_file() || current.len() != md.len() {
                return Err(io::Error::other("File changed during the scan."));
            }
            let mut bytes = [0; PNG_HEADER_BYTES];
            file.read_exact(&mut bytes)?;
            // Detect obvious concurrent truncation. The scan assumes a
            // quiescent tree; these checks are not a complete race defense.
            if file.metadata()?.len() != current.len() {
                return Err(io::Error::other("File changed during the scan."));
            }
            Ok((current, bytes))
        })();
        match read {
            Ok((md, bytes)) => match parse_header(&bytes) {
                Ok(header) => self.report.assets.push(Asset {
                    format: ImageFormat::Png,
                    path: rel.to_owned(),
                    width: header.width,
                    height: header.height,
                    bytes: md.len(),
                }),
                Err(message) => self.warn("PNG_HEADER_INVALID", rel, message),
            },
            Err(_) => self.incomplete(
                "IO_ERROR",
                rel,
                "Could not read the PNG header or the file changed during scanning.",
            ),
        }
    }

    fn scan_jpeg(&mut self, path: &Path, rel: &str, md: Metadata) {
        use crate::jpeg::{inspect, HeaderError};
        let read = (|| {
            let mut file = File::open(path).map_err(|_| HeaderError::Io)?;
            let current = file.metadata().map_err(|_| HeaderError::Io)?;
            if linked(&current) || !current.is_file() || current.len() != md.len() {
                return Err(HeaderError::Io);
            }
            // Inspect only the bounded frame header; never decode pixels or
            // load APP/EXIF payloads, and recheck the handle's metadata even
            // when inspection returns an invalid/unsupported header finding.
            let header = inspect(&mut file, current.len());
            let after = file.metadata().map_err(|_| HeaderError::Io)?;
            if linked(&after) || !after.is_file() || after.len() != current.len() {
                return Err(HeaderError::Io);
            }
            header.map(|(width, height)| (width, height, current.len()))
        })();
        match read {
            Ok((width, height, bytes)) => self.report.assets.push(Asset {
                format: ImageFormat::Jpeg,
                path: rel.to_owned(),
                width,
                height,
                bytes,
            }),
            Err(HeaderError::Invalid(message)) => self.warn("JPEG_HEADER_INVALID", rel, message),
            Err(HeaderError::Unsupported(message)) => {
                self.warn("JPEG_HEADER_UNSUPPORTED", rel, message)
            }
            Err(HeaderError::Limit) => self.incomplete(
                "JPEG_HEADER_LIMIT",
                rel,
                "JPEG frame header inspection reached a limit (1 MiB offset, 1024 markers, or 4096 fill bytes). No dimensions reported.",
            ),
            Err(HeaderError::Io) => self.incomplete(
                "IO_ERROR",
                rel,
                "Could not read the JPEG frame header or the file changed during scanning.",
            ),
        }
    }

    fn scan_webp(&mut self, path: &Path, rel: &str, md: Metadata) {
        use crate::webp::{read_header, HeaderError};
        let read = (|| {
            let mut file = File::open(path).map_err(|_| HeaderError::Io)?;
            let current = file.metadata().map_err(|_| HeaderError::Io)?;
            if linked(&current) || !current.is_file() || current.len() != md.len() {
                return Err(HeaderError::Io);
            }
            // Use the same already-open regular file. No metadata payload,
            // compressed pixels or nested animation frames are inspected.
            let header = read_header(&mut file, current.len());
            let after = file.metadata().map_err(|_| HeaderError::Io)?;
            if linked(&after) || !after.is_file() || after.len() != current.len() {
                return Err(HeaderError::Io);
            }
            header.map(|header| (header.width, header.height, current.len()))
        })();
        match read {
            Ok((width, height, bytes)) => self.report.assets.push(Asset {
                format: ImageFormat::Webp,
                path: rel.to_owned(),
                width,
                height,
                bytes,
            }),
            Err(HeaderError::Invalid(message)) => self.warn("WEBP_HEADER_INVALID", rel, message),
            Err(HeaderError::Unsupported(message)) => self.warn("WEBP_HEADER_UNSUPPORTED", rel, message),
            Err(HeaderError::Limit) => self.incomplete(
                "WEBP_HEADER_LIMIT", rel,
                "WebP metadata inspection reached the limit of 128 top-level chunks. No dimensions reported.",
            ),
            Err(HeaderError::Io) => self.incomplete(
                "IO_ERROR", rel,
                "Could not read the WebP header or the file changed during scanning.",
            ),
        }
    }

    fn visit_directory(&mut self, path: &Path, rel: &str, depth: usize) {
        let entries = match fs::read_dir(path) {
            Ok(entries) => entries,
            Err(_) => {
                self.incomplete("IO_ERROR", rel, "Could not enumerate this directory.");
                return;
            }
        };
        // read_dir order is unspecified. Gather a bounded complete directory
        // first, then visit sorted names. If it exceeds the remaining budget,
        // discard this incomplete enumeration instead of returning a
        // nondeterministic subset. Probe one further entry to detect overflow.
        let mut items = Vec::new();
        for item in entries {
            if self.report.entries_seen == self.limits.max_entries {
                self.incomplete(
                    "SCAN_ENTRY_LIMIT",
                    rel,
                    "Entry limit reached while enumerating this directory. Scan a narrower folder.",
                );
                self.stopped = true;
                return;
            }
            self.report.entries_seen += 1;
            match item {
                Ok(item) => items.push(item.file_name()),
                Err(_) => {
                    self.incomplete("IO_ERROR", rel, "Could not fully enumerate this directory.");
                    return;
                }
            }
        }
        // OsString ordering differs between UTF-8 and UTF-16 platforms.
        // Use the portable string ordering for representable names, put
        // non-UTF8 names last; their diagnostics only name the same parent.
        items.sort_by(|a, b| match (a.to_str(), b.to_str()) {
            (Some(a), Some(b)) => a.cmp(b),
            (Some(_), None) => std::cmp::Ordering::Less,
            (None, Some(_)) => std::cmp::Ordering::Greater,
            (None, None) => a.cmp(b),
        });
        for name in items {
            if self.stopped {
                return;
            }
            let Some(name_text) = safe_component(&name) else {
                self.incomplete(
                    "PATH_UNSUPPORTED",
                    rel,
                    "An entry name cannot be represented safely as a UTF-8 relative path.",
                );
                continue;
            };
            let child_rel = relative(rel, name_text);
            #[cfg(windows)]
            if !windows_component_supported(&name) {
                self.incomplete(
                    "PATH_UNSUPPORTED",
                    &child_rel,
                    "Entry name is not safe to resolve as an ordinary Windows path. Skipped without looking up an alias, device or alternate data stream.",
                );
                continue;
            }
            let child = path.join(&name);
            let md = match fs::symlink_metadata(&child) {
                Ok(md) => md,
                Err(_) => {
                    self.incomplete("IO_ERROR", &child_rel, "Could not inspect this entry.");
                    continue;
                }
            };
            if linked(&md) {
                self.warn(
                    "SYMLINK_SKIPPED",
                    &child_rel,
                    "Skipped a symbolic link or reparse point without following it.",
                );
            } else if md.is_dir() {
                if IGNORED_DIRS.contains(&name_text) {
                    continue;
                }
                if depth >= self.limits.max_depth {
                    self.incomplete(
                        "SCAN_DEPTH_LIMIT",
                        &child_rel,
                        "Directory depth limit reached. Scan a narrower folder.",
                    );
                } else {
                    self.visit_directory(&child, &child_rel, depth + 1);
                }
            } else if md.is_file() {
                let is_png = png_name(&name);
                let is_jpeg = self.report.include_jpeg && jpeg_name(&name);
                let is_webp = self.report.include_webp && webp_name(&name);
                #[cfg(not(windows))]
                if is_png {
                    // Keep the inventory and header findings for actually
                    // readable regular PNGs. Check the entire observed
                    // relative path, including ancestors, even if IHDR is
                    // malformed. Emit at most one Windows-name warning per
                    // PNG path, from the first incompatible component.
                    if let Some(message) = child_rel
                        .split('/')
                        .find_map(|component| windows_name_issue(component, ImageFormat::Png))
                    {
                        self.warn("PNG_PATH_WINDOWS_INCOMPATIBLE", &child_rel, message);
                    }
                } else if png_like_after_windows_trim(name_text) {
                    self.warn(
                        "PNG_PATH_WINDOWS_INCOMPATIBLE",
                        &child_rel,
                        "Filename would end in .png after trimming trailing ASCII spaces or periods on Windows. Rename it; this is not a literal PNG extension and its header was not inspected.",
                    );
                } else if is_jpeg {
                    if let Some(message) = child_rel
                        .split('/')
                        .find_map(|component| windows_name_issue(component, ImageFormat::Jpeg))
                    {
                        self.warn("JPEG_PATH_WINDOWS_INCOMPATIBLE", &child_rel, message);
                    }
                } else if self.report.include_jpeg && jpeg_like_after_windows_trim(name_text) {
                    self.warn(
                        "JPEG_PATH_WINDOWS_INCOMPATIBLE",
                        &child_rel,
                        "Filename would end in .jpg or .jpeg after trimming trailing ASCII spaces or periods on Windows. Rename it; this is not a literal JPEG extension and its header was not inspected.",
                    );
                } else if is_webp {
                    if let Some(message) = child_rel
                        .split('/')
                        .find_map(|component| windows_name_issue(component, ImageFormat::Webp))
                    {
                        self.warn("WEBP_PATH_WINDOWS_INCOMPATIBLE", &child_rel, message);
                    }
                } else if self.report.include_webp && webp_like_after_windows_trim(name_text) {
                    self.warn(
                        "WEBP_PATH_WINDOWS_INCOMPATIBLE",
                        &child_rel,
                        "Filename would end in .webp after trimming trailing ASCII spaces or periods on Windows. Rename it; this is not a literal WebP extension and its header was not inspected.",
                    );
                }
                if is_png {
                    self.scan_png(&child, &child_rel, md);
                } else if is_jpeg {
                    self.scan_jpeg(&child, &child_rel, md);
                } else if is_webp {
                    self.scan_webp(&child, &child_rel, md);
                }
            } else if png_name(&name) {
                self.warn(
                    "NON_REGULAR_SKIPPED",
                    &child_rel,
                    "Skipped a non-regular PNG entry without opening it.",
                );
            } else if self.report.include_jpeg && jpeg_name(&name) {
                self.warn(
                    "NON_REGULAR_SKIPPED",
                    &child_rel,
                    "Skipped a non-regular JPEG entry without opening it.",
                );
            } else if self.report.include_webp && webp_name(&name) {
                self.warn(
                    "NON_REGULAR_SKIPPED",
                    &child_rel,
                    "Skipped a non-regular WebP entry without opening it.",
                );
            }
        }
    }
}

/// Inspect PNG headers and file sizes without altering the chosen folder.
/// Results contain slash-separated project-relative UTF-8 paths; "." denotes
/// the chosen root in diagnostics. A report may be incomplete; callers must
/// not treat a partial report as a clean scan. No symlink-target paths or
/// file contents are included in errors or reports.
pub fn scan(root: &Path, limits: &Limits) -> Result<ScanReport, String> {
    analyze(root, limits, false, false)
}

pub(crate) fn scan_with_jpeg(root: &Path, limits: &Limits) -> Result<ScanReport, String> {
    analyze(root, limits, true, false)
}

pub(crate) fn scan_with_webp(
    root: &Path,
    limits: &Limits,
    include_jpeg: bool,
) -> Result<ScanReport, String> {
    analyze(root, limits, include_jpeg, true)
}

fn analyze(
    root: &Path,
    limits: &Limits,
    include_jpeg: bool,
    include_webp: bool,
) -> Result<ScanReport, String> {
    if !(1..=MAX_ENTRIES).contains(&limits.max_entries) || limits.max_depth > MAX_DEPTH {
        return Err("Scan limits must use 1–20,000 entries and 0–32 directory levels.".into());
    }
    let root = checked_root(root)?;
    let mut scanner = Scanner {
        report: ScanReport {
            include_jpeg,
            include_webp,
            ..ScanReport::default()
        },
        limits,
        stopped: false,
    };
    scanner.visit_directory(&root, ".", 0);
    scanner.report.sort();
    Ok(scanner.report)
}

#[cfg(test)]
mod tests {
    use super::*;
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
            let root = env::temp_dir().canonicalize().unwrap().join(format!(
                "asset-doctor-scan-{}-{stamp}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&root).unwrap();
            Self(root)
        }
        fn write(&self, relative: impl AsRef<Path>, bytes: &[u8]) {
            let path = self.0.join(relative);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, bytes).unwrap();
        }
        fn scan(&self, max_entries: usize, max_depth: usize) -> ScanReport {
            scan(
                &self.0,
                &Limits {
                    max_entries,
                    max_depth,
                },
            )
            .unwrap()
        }
    }
    impl Drop for Project {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    // Deliberately header-only fixtures, not images with verified pixels.
    fn header(w: u32, h: u32) -> [u8; PNG_HEADER_BYTES] {
        let mut data = [0; PNG_HEADER_BYTES];
        data[..8].copy_from_slice(PNG_SIGNATURE);
        data[8..12].copy_from_slice(&13_u32.to_be_bytes());
        data[12..16].copy_from_slice(b"IHDR");
        data[16..20].copy_from_slice(&w.to_be_bytes());
        data[20..24].copy_from_slice(&h.to_be_bytes());
        data[24] = 8;
        data[25] = 6;
        data
    }
    fn report_paths(report: &ScanReport) -> Vec<&str> {
        report.assets.iter().map(|a| a.path.as_str()).collect()
    }

    #[test]
    fn ordinary_windows_name_rules_are_component_local_and_case_insensitive_for_devices() {
        for name in [
            "CON",
            "con.png",
            "Nul.tar.gz",
            "PRN",
            "AUX.png",
            "COM1",
            "COM9.ext",
            "COM¹.png",
            "COM².png",
            "COM³.png",
            "LPT1",
            "LPT9.ext",
            "LPT¹.png",
            "LPT².png",
            "LPT³.png",
            "CONIN$.png",
            "CONOUT$",
            "COM1 .png",
            "a:b.png",
            "a<.png",
            "a>.png",
            "a\".png",
            "a|b.png",
            "a?.png",
            "a*.png",
            "space ",
            " leading.png",
            "folder.",
        ] {
            assert!(
                windows_name_issue(name, ImageFormat::Png).is_some(),
                "{name:?}"
            );
        }
        for name in [
            "COM0.png",
            "COM10.png",
            "LPT0.png",
            "LPT10.png",
            "COM⁴.png",
            "auxiliary.png",
            "NULled.png",
            "foo.CON.png",
            ".hidden.png",
            "some space.png",
            "한글.png",
            "🎨.png",
            "\u{3000}asset.png",
        ] {
            assert!(
                windows_name_issue(name, ImageFormat::Png).is_none(),
                "{name:?}"
            );
        }
    }

    #[cfg(windows)]
    #[test]
    fn alias_prone_native_components_are_refused_without_filesystem_access() {
        // Pure lexical tests: do not try to create or open these aliases.
        for name in [
            r"C:drive.png",
            r"C:\absolute.png",
            r"\rooted.png",
            "file.png:stream",
            "file.png.",
            "file.png ",
            " leading.png",
            "CON.png",
            "LPT².png",
            "folder/child.png",
            r"folder\child.png",
            ".",
            "..",
        ] {
            assert!(!windows_component_supported(OsStr::new(name)), "{name:?}");
        }
        for name in [
            "safe.png",
            "COM10.png",
            ".hidden.png",
            "한글.png",
            "a b.png",
        ] {
            assert!(windows_component_supported(OsStr::new(name)), "{name:?}");
        }
    }

    #[cfg(not(windows))]
    #[test]
    fn png_like_trimmed_aliases_do_not_change_literal_extension_recognition() {
        for name in ["file.png ", "file.PNG.", "file.pNg .  "] {
            assert!(png_like_after_windows_trim(name), "{name:?}");
            assert!(!png_name(OsStr::new(name)));
        }
        for name in ["file.png", "file.png.bak ", "photo.jpg.", "notes.txt "] {
            assert!(!png_like_after_windows_trim(name), "{name:?}");
        }
    }

    #[test]
    fn valid_header_fields_and_exact_dimension_bound() {
        for color in 0..=8 {
            for depth in 0..=17 {
                for interlace in 0..=2 {
                    let mut h = header(2_147_483_647, 1);
                    h[24] = depth;
                    h[25] = color;
                    h[28] = interlace;
                    let expected = interlace <= 1
                        && match color {
                            0 => [1, 2, 4, 8, 16].contains(&depth),
                            2 | 4 | 6 => [8, 16].contains(&depth),
                            3 => [1, 2, 4, 8].contains(&depth),
                            _ => false,
                        };
                    assert_eq!(
                        parse_header(&h).is_ok(),
                        expected,
                        "{color},{depth},{interlace}"
                    );
                }
            }
        }
        for (w, h) in [(0, 1), (1, 0), (2_147_483_648, 1), (1, u32::MAX)] {
            assert!(parse_header(&header(w, h)).is_err());
        }
        for (index, value) in [(0, 0), (11, 14), (12, b'X'), (26, 1), (27, 1)] {
            let mut h = header(1, 1);
            h[index] = value;
            assert!(parse_header(&h).is_err(), "byte {index}");
        }
    }

    #[test]
    fn sorts_relative_paths_and_counts_only_header_valid_pngs() {
        let p = Project::new();
        p.write("z/last.PnG", &header(23, 7));
        p.write("a/first.png", &header(11, 19));
        p.write("한글.png", &header(32, 32));
        p.write("a/ignored.png.txt", &header(2, 2));
        p.write("not-a-png.PNG", b"not even a PNG");
        let mut wrong = header(1, 1);
        wrong[12] = b'X';
        p.write("wrong.png", &wrong);
        p.write("large.png", &header(2_147_483_647, 2_147_483_647));
        let report = p.scan(100, 5);
        assert!(report.complete);
        assert_eq!(report.entries_seen, 9);
        assert_eq!(
            report_paths(&report),
            ["a/first.png", "large.png", "z/last.PnG", "한글.png"]
        );
        assert_eq!(
            (
                report.assets[0].width,
                report.assets[0].height,
                report.assets[0].bytes
            ),
            (11, 19, 33)
        );
        assert_eq!(report.issues.len(), 2);
        assert!(report.issues.iter().all(|i| i.code == "PNG_HEADER_INVALID"));
    }

    #[test]
    fn exact_budget_and_overflow_do_not_admit_arbitrary_first_entries() {
        let roots = [Project::new(), Project::new()];
        for (i, p) in roots.iter().enumerate() {
            let names = if i == 0 {
                ["z.png", "m.png", "a.png"]
            } else {
                ["a.png", "m.png", "z.png"]
            };
            for name in names {
                p.write(name, &header(1, 1));
            }
            let fit = p.scan(3, 1);
            assert!(fit.complete);
            assert_eq!(fit.entries_seen, 3);
            assert_eq!(report_paths(&fit), ["a.png", "m.png", "z.png"]);
            let limited = p.scan(2, 1);
            assert_eq!(limited.entries_seen, 2);
            assert!(!limited.complete && limited.assets.is_empty());
            assert_eq!(limited.issues.len(), 1);
            assert_eq!(limited.issues[0].code, "SCAN_ENTRY_LIMIT");
            assert_eq!(limited.issues[0].path, ".");
        }
    }

    #[test]
    fn child_directory_overflow_is_also_order_independent() {
        for names in [["one.png", "two.png"], ["two.png", "one.png"]] {
            let p = Project::new();
            p.write("a.png", &header(1, 1));
            for name in names {
                p.write(format!("b/{name}"), &header(1, 1));
            }
            p.write("z.png", &header(1, 1));
            let report = p.scan(4, 1);
            assert_eq!(report.entries_seen, 4);
            assert_eq!(report_paths(&report), ["a.png"]);
            assert!(!report.complete);
            assert_eq!(report.issues[0].path, "b");
            assert_eq!(report.issues[0].code, "SCAN_ENTRY_LIMIT");
        }
    }

    #[test]
    fn depth_limit_ignores_only_documented_actual_directories() {
        let p = Project::new();
        for name in IGNORED_DIRS {
            p.write(format!("{name}/skip.png"), &header(1, 1));
        }
        p.write("home.png", &header(1, 1));
        p.write("nested/one.PNG", &header(1, 1));
        p.write("nested/two/deep.png", &header(1, 1));
        p.write("nested/build/skipped.png", &header(1, 1));
        let report = p.scan(100, 1);
        assert_eq!(report_paths(&report), ["home.png", "nested/one.PNG"]);
        assert!(!report.complete);
        assert_eq!(report.issues.len(), 1);
        assert_eq!(report.issues[0].code, "SCAN_DEPTH_LIMIT");
        assert_eq!(report.issues[0].path, "nested/two");
        let full = p.scan(100, 2);
        assert!(full.complete);
        assert_eq!(
            report_paths(&full),
            ["home.png", "nested/one.PNG", "nested/two/deep.png"]
        );
    }

    #[test]
    fn very_large_file_does_not_require_reading_its_body() {
        let p = Project::new();
        let path = p.0.join("sparse.png");
        fs::write(&path, header(4096, 4096)).unwrap();
        File::options()
            .write(true)
            .open(&path)
            .unwrap()
            .set_len(64 * 1024 * 1024)
            .unwrap();
        let report = p.scan(10, 1);
        assert!(report.complete);
        assert_eq!(report.assets.len(), 1);
        assert_eq!(report.assets[0].bytes, 64 * 1024 * 1024);
    }

    #[test]
    fn invalid_root_and_options_are_rejected_without_paths_in_errors() {
        let p = Project::new();
        p.write("regular.png", &header(1, 1));
        let limits = Limits {
            max_entries: 10,
            max_depth: 1,
        };
        for root in [p.0.join("missing"), p.0.join("regular.png")] {
            let err = scan(&root, &limits).unwrap_err();
            assert!(!err.contains(p.0.to_str().unwrap()));
        }

        // PathBuf::join normalizes . and .. on Windows verbatim paths
        // (which canonicalize() returns). Append native text instead so
        // the scanner actually receives the requested parent traversal.
        let mut requested = p.0.as_os_str().to_os_string();
        requested.push(std::path::MAIN_SEPARATOR_STR);
        requested.push("..");
        requested.push(std::path::MAIN_SEPARATOR_STR);
        requested.push(".");
        let traversal = PathBuf::from(requested);
        assert!(traversal.components().any(|c| c == Component::ParentDir));
        let err = scan(&traversal, &limits).unwrap_err();
        assert_eq!(err, "Choose a direct project directory path without '..'.");
        assert!(!err.contains(p.0.to_str().unwrap()));

        #[cfg(windows)]
        {
            // Reproduce the original fixture construction, without touching
            // any hard-coded path on the host. The rejected raw verbatim
            // input must retain its parent component before scanning.
            let verbatim = Path::new(r"\\?\C:\fixture\project");
            assert_eq!(verbatim.join("..").join("."), Path::new(r"\\?\C:\fixture"));
            let raw = Path::new(r"\\?\C:\fixture\project\..\.");
            assert!(raw.components().any(|c| c == Component::ParentDir));
            assert_eq!(
                scan(raw, &limits).unwrap_err(),
                "Choose a direct project directory path without '..'."
            );
        }
        for invalid in [
            Limits {
                max_entries: 0,
                max_depth: 1,
            },
            Limits {
                max_entries: MAX_ENTRIES + 1,
                max_depth: 1,
            },
            Limits {
                max_entries: 1,
                max_depth: MAX_DEPTH + 1,
            },
        ] {
            assert!(scan(&p.0, &invalid).is_err());
        }
    }

    #[cfg(unix)]
    #[test]
    fn symlink_files_dirs_loops_and_root_aliases_are_not_traversed() {
        use std::os::unix::fs::symlink;
        let p = Project::new();
        let external = Project::new();
        external.write("outside-private.png", &header(1, 1));
        fs::create_dir(p.0.join("inside")).unwrap();
        p.write("inside/real.png", &header(2, 2));
        symlink(&external.0, p.0.join("outside")).unwrap();
        symlink(external.0.join("outside-private.png"), p.0.join("link.png")).unwrap();
        symlink(&p.0, p.0.join("inside").join("loop")).unwrap();
        symlink(p.0.join("absent"), p.0.join("dangling.png")).unwrap();
        let report = p.scan(100, 5);
        assert!(report.complete);
        assert_eq!(report_paths(&report), ["inside/real.png"]);
        assert_eq!(report.issues.len(), 4);
        assert!(report.issues.iter().all(|i| i.code == "SYMLINK_SKIPPED"));
        let limits = Limits {
            max_entries: 100,
            max_depth: 5,
        };
        for root in [
            p.0.join("outside"),
            p.0.join("outside/"),
            p.0.join("outside/."),
            p.0.join("inside/loop/inside"),
        ] {
            assert!(scan(&root, &limits).is_err());
        }
        assert!(!format!("{report:?}").contains("outside-private.png"));
        assert!(!format!("{report:?}").contains(external.0.to_str().unwrap()));
    }

    #[cfg(unix)]
    #[test]
    fn nonregular_and_nonrepresentable_paths_remain_unsampled() {
        use std::os::unix::fs::FileTypeExt;
        let p = Project::new();
        let fifo = p.0.join("fifo.png");
        // Unix mkfifo is standard on both supported POSIX CI runners.
        // Creating a FIFO also works where a sandbox disallows sockets.
        let out = std::process::Command::new("mkfifo")
            .arg(&fifo)
            .output()
            .unwrap();
        assert!(out.status.success(), "{out:?}");
        assert!(fs::symlink_metadata(&fifo).unwrap().file_type().is_fifo());
        p.write("back\\slash.png", &header(1, 1));
        p.write("line\nbreak.png", &header(1, 1));
        p.write("bad\u{202e}rtl.png", &header(1, 1));
        p.write("good.png", &header(1, 1));
        let report = p.scan(100, 1);
        assert!(!report.complete);
        assert_eq!(report_paths(&report), ["good.png"]);
        assert_eq!(report.entries_seen, 5);
        assert_eq!(
            report
                .issues
                .iter()
                .filter(|i| i.code == "PATH_UNSUPPORTED")
                .count(),
            3
        );
        assert_eq!(
            report
                .issues
                .iter()
                .filter(|i| i.code == "NON_REGULAR_SKIPPED")
                .count(),
            1
        );
        assert!(report
            .issues
            .iter()
            .filter(|i| i.code == "PATH_UNSUPPORTED")
            .all(|i| i.path == "."));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn non_utf8_native_filename_is_unsampled() {
        // Linux CI can create raw invalid UTF-8 filenames. The macOS
        // filesystem may reject them at creation (EILSEQ), before our
        // scanner runs. Test actual enumeration here and the pure native
        // name classifier on both Unix and Windows below.
        use std::os::unix::ffi::OsStringExt;
        let p = Project::new();
        p.write(
            std::ffi::OsString::from_vec(vec![b'x', 0xff, b'.', b'p', b'n', b'g']),
            &header(1, 1),
        );
        p.write("good.png", &header(1, 1));
        let report = p.scan(100, 1);
        assert!(!report.complete);
        assert_eq!(report.entries_seen, 2);
        assert_eq!(report_paths(&report), ["good.png"]);
        assert_eq!(report.issues.len(), 1);
        assert_eq!(report.issues[0].code, "PATH_UNSUPPORTED");
        assert_eq!(report.issues[0].path, ".");
    }

    #[cfg(any(unix, windows))]
    #[test]
    fn nonrepresentable_native_component_is_rejected_without_filesystem() {
        // Test the same classifier even on filesystems unable to store
        // malformed native names. This does not claim such names were
        // materialized on macOS or Windows.
        #[cfg(unix)]
        let invalid = {
            use std::os::unix::ffi::OsStringExt;
            std::ffi::OsString::from_vec(vec![b'x', 0xff, b'.', b'p', b'n', b'g'])
        };
        #[cfg(windows)]
        let invalid = {
            use std::os::windows::ffi::OsStringExt;
            std::ffi::OsString::from_wide(&[0x78, 0xd800, 0x2e, 0x70, 0x6e, 0x67])
        };
        assert!(invalid.to_str().is_none());
        assert_eq!(safe_component(&invalid), None);
        assert_eq!(safe_component(OsStr::new("한글.png")), Some("한글.png"));
    }
}
