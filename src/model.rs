//! In-memory report, shared between collection, policy, and presentation.

pub const MAX_ENTRIES: usize = 20_000;
pub const MAX_DEPTH: usize = 32;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Limits {
    pub max_entries: usize,
    pub max_depth: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            max_entries: MAX_ENTRIES,
            max_depth: MAX_DEPTH,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub enum ImageFormat {
    Png,
    Jpeg,
    Webp,
}

impl ImageFormat {
    pub fn label(self) -> &'static str {
        match self {
            Self::Png => "PNG",
            Self::Jpeg => "JPEG",
            Self::Webp => "WebP",
        }
    }

    pub fn wire(self) -> &'static str {
        match self {
            Self::Png => "png",
            Self::Jpeg => "jpeg",
            Self::Webp => "webp",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Asset {
    pub format: ImageFormat,
    pub path: String,
    pub width: u32,
    pub height: u32,
    pub bytes: u64,
}

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub enum Severity {
    Warning,
    Error,
}

impl Severity {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Warning => "warning",
            Self::Error => "error",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Issue {
    pub severity: Severity,
    pub code: &'static str,
    pub path: String,
    pub message: String,
}

impl Issue {
    pub fn warning(
        code: &'static str,
        path: impl Into<String>,
        message: impl Into<String>,
    ) -> Self {
        Self {
            severity: Severity::Warning,
            code,
            path: path.into(),
            message: message.into(),
        }
    }
    pub fn error(code: &'static str, path: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            severity: Severity::Error,
            code,
            path: path.into(),
            message: message.into(),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ScanReport {
    /// The selected scan scope, even when no asset metadata could be read.
    pub include_jpeg: bool,
    pub include_webp: bool,
    pub assets: Vec<Asset>,
    pub issues: Vec<Issue>,
    pub complete: bool,
    pub entries_seen: usize,
}

impl Default for ScanReport {
    fn default() -> Self {
        Self {
            include_jpeg: false,
            include_webp: false,
            assets: Vec::new(),
            issues: Vec::new(),
            complete: true,
            entries_seen: 0,
        }
    }
}

impl ScanReport {
    /// Deterministic selected-format order, including zero-record formats.
    pub fn selected_formats(&self) -> &'static [ImageFormat] {
        use ImageFormat::{Jpeg, Png, Webp};
        match (self.include_jpeg, self.include_webp) {
            (false, false) => &[Png],
            (true, false) => &[Png, Jpeg],
            (false, true) => &[Png, Webp],
            (true, true) => &[Png, Jpeg, Webp],
        }
    }

    pub fn scope(&self) -> &'static str {
        match (self.include_jpeg, self.include_webp) {
            (false, false) => "PNG",
            (true, false) => "PNG/JPEG",
            (false, true) => "PNG/WebP",
            (true, true) => "PNG/JPEG/WebP",
        }
    }

    pub fn explicit_formats(&self) -> bool {
        self.include_jpeg || self.include_webp
    }

    pub fn sort(&mut self) {
        self.assets.sort_by(|a, b| a.path.cmp(&b.path));
        self.issues.sort_by(|a, b| {
            (&a.path, a.code, a.severity, &a.message)
                .cmp(&(&b.path, b.code, b.severity, &b.message))
        });
    }
}
