//! Advisory review budgets and portable-name checks for scanned image assets.
//! These budgets are not device limits and do not predict importer support.

use crate::model::{Asset, ImageFormat, Issue, ScanReport};
use std::num::{NonZeroU32, NonZeroU64};

const EDGE_BUDGET_PX: u32 = 4096;
const FILE_BUDGET_BYTES: u64 = 8 * 1024 * 1024;

/// Desired independently aligned encoded image axes.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DimensionMultiple {
    pub width: NonZeroU32,
    pub height: NonZeroU32,
}

/// Desired ratio of encoded width to encoded height; terms need not be reduced.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct AspectRatio {
    pub width: NonZeroU32,
    pub height: NonZeroU32,
}

impl AspectRatio {
    fn matches(self, width: u32, height: u32) -> bool {
        // Compare cross-products exactly. Each operand is at most u32::MAX;
        // widening to u128 before multiplication cannot overflow.
        u128::from(width) * u128::from(self.height.get())
            == u128::from(height) * u128::from(self.width.get())
    }
}

/// Desired encoded image width and height, not a ratio or alignment rule.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct ExactDimensions {
    pub width: NonZeroU32,
    pub height: NonZeroU32,
}

/// One selected-format reported file-byte budget; never selects the format.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct FormatFileBudget {
    pub format: ImageFormat,
    pub maximum: NonZeroU64,
}

/// Project-specific advisory thresholds, dimension alignment, ratio and size,
/// separate from the scan traversal caps. Pixel area is opt-in and always
/// describes encoded dimensions, not memory.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Budgets {
    pub max_edge_pixels: u32,
    pub min_edge_pixels: Option<u32>,
    pub max_file_bytes: u64,
    pub max_image_pixels: Option<u64>,
    pub max_total_file_bytes: Option<u64>,
    pub max_format_total_file_bytes: Option<FormatFileBudget>,
    pub max_total_image_pixels: Option<u64>,
    pub min_assets: Option<usize>,
    pub max_assets: Option<usize>,
    pub required_format: Option<ImageFormat>,
    pub dimension_multiple: Option<DimensionMultiple>,
    pub max_grid_cells: Option<NonZeroU64>,
    pub aspect_ratio: Option<AspectRatio>,
    pub exact_dimensions: Option<ExactDimensions>,
    pub power_of_two: bool,
    pub lowercase_paths: bool,
    pub max_relative_path_bytes: Option<NonZeroU64>,
    pub require_unique_filenames: bool,
}

impl Default for Budgets {
    fn default() -> Self {
        Self {
            max_edge_pixels: EDGE_BUDGET_PX,
            min_edge_pixels: None,
            max_file_bytes: FILE_BUDGET_BYTES,
            max_image_pixels: None,
            max_total_file_bytes: None,
            max_format_total_file_bytes: None,
            max_total_image_pixels: None,
            min_assets: None,
            max_assets: None,
            required_format: None,
            dimension_multiple: None,
            max_grid_cells: None,
            aspect_ratio: None,
            exact_dimensions: None,
            power_of_two: false,
            lowercase_paths: false,
            max_relative_path_bytes: None,
            require_unique_filenames: false,
        }
    }
}

/// Sum observed file lengths once per successfully inventoried selected path.
/// Even a full capped inventory (20,000 entries with u64 byte sizes) fits
/// comfortably in u128; checked addition keeps this invariant explicit.
/// For an incomplete inventory this is a subtotal.
pub(crate) fn observed_total_file_bytes(assets: &[Asset]) -> u128 {
    assets.iter().fold(0_u128, |sum, asset| {
        sum.checked_add(u128::from(asset.bytes))
            .expect("bounded metadata inventory fits in u128")
    })
}

/// A whole-inventory finding requires a completed scan.
pub fn evaluate_total_file_bytes(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let maximum = budgets.max_total_file_bytes?;
    if !report.complete {
        return None;
    }
    let total = observed_total_file_bytes(&report.assets);
    if total <= u128::from(maximum) {
        return None;
    }
    let scope = report.scope();
    Some(Issue::warning(
        "ASSET_TOTAL_FILE_BYTES_LARGE",
        "",
        format!("Inventoried {scope} file sizes total {total} bytes on disk, above the project budget of {maximum} bytes. Review the selected assets; this is not installed size."),
    ))
}

/// Sum file lengths only for successfully inventoried paths of one selected
/// format. An incomplete report provides an observed subtotal, not a verdict.
pub(crate) fn observed_format_total_file_bytes(assets: &[Asset], format: ImageFormat) -> u128 {
    assets
        .iter()
        .filter(|asset| asset.format == format)
        .fold(0_u128, |sum, asset| {
            sum.checked_add(u128::from(asset.bytes))
                .expect("bounded metadata inventory fits in u128")
        })
}

pub fn evaluate_format_total_file_bytes(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let budget = budgets.max_format_total_file_bytes?;
    if !report.complete || !report.selected_formats().contains(&budget.format) {
        return None;
    }
    let total = observed_format_total_file_bytes(&report.assets, budget.format);
    let maximum = budget.maximum.get();
    if total <= u128::from(maximum) {
        return None;
    }
    let label = budget.format.label();
    Some(Issue::warning(
        "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE",
        "",
        format!("Inventoried {label} file sizes total {total} bytes on disk, above the selected-format project budget of {maximum} bytes. Review the selected assets; this is not installed size."),
    ))
}

/// Sum encoded image areas once per observed selected path. A product of
/// two u32 dimensions fits in u64; up to MAX_ENTRIES such products fit
/// comfortably in u128. For an incomplete inventory this is a subtotal.
pub(crate) fn observed_total_image_pixels(assets: &[Asset]) -> u128 {
    assets.iter().fold(0_u128, |sum, asset| {
        let pixels = u128::from(asset.width) * u128::from(asset.height);
        sum.checked_add(pixels)
            .expect("bounded metadata inventory fits in u128")
    })
}

/// The whole-inventory finding still requires a completed scan.
pub fn evaluate_total_image_pixels(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let maximum = budgets.max_total_image_pixels?;
    if !report.complete {
        return None;
    }
    let total = observed_total_image_pixels(&report.assets);
    if total <= u128::from(maximum) {
        return None;
    }
    let scope = report.scope();
    Some(Issue::warning(
        "ASSET_TOTAL_IMAGE_PIXELS_LARGE",
        "",
        format!("Inventoried {scope} dimensions total {total} encoded pixels, above the project budget of {maximum} encoded pixels. Review the selected assets; this is not decoded or GPU memory."),
    ))
}

/// A minimum inventory count is meaningful only after a completed scan.
/// Each successful selected metadata record counts once per path.
pub fn evaluate_min_assets(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let minimum = budgets.min_assets?;
    let count = report.assets.len();
    if !report.complete || count >= minimum {
        return None;
    }
    let scope = report.scope();
    Some(Issue::warning(
        "ASSET_INVENTORY_SMALL",
        "",
        format!("Inventoried {count} {scope} metadata record(s), below the project minimum of {minimum}. Check the asset folder and selected formats; review any header or path findings."),
    ))
}

/// A maximum inventory count uses the same complete-only scope as the
/// minimum: one successful selected metadata record per path.
pub fn evaluate_max_assets(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let maximum = budgets.max_assets?;
    let count = report.assets.len();
    if !report.complete || count <= maximum {
        return None;
    }
    let scope = report.scope();
    Some(Issue::warning(
        "ASSET_INVENTORY_LARGE",
        "",
        format!("Inventoried {count} {scope} metadata record(s), above the project maximum of {maximum}. Review the selected asset folder for unexpected extra records."),
    ))
}

/// A selected format's absence can be established only for a completed scan.
/// Count successful metadata records, not extensions or full decoded images.
pub fn evaluate_required_format(report: &ScanReport, budgets: &Budgets) -> Option<Issue> {
    let required = budgets.required_format?;
    if !report.complete
        || !report.selected_formats().contains(&required)
        || report.assets.iter().any(|asset| asset.format == required)
    {
        return None;
    }
    let label = required.label();
    let scope = report.scope();
    Some(Issue::warning(
        "ASSET_REQUIRED_FORMAT_MISSING",
        "",
        format!("No {label} metadata records were read successfully in the completed {scope} inventory; the project requires at least one. Check the asset folder and review any header or path findings."),
    ))
}

/// Check basename-keyed asset pipelines only when the selected inventory is
/// complete. The literal final component includes its extension and is
/// compared case-sensitively; no filesystem path, content or normalization.
pub fn evaluate_unique_filenames(report: &ScanReport, budgets: &Budgets) -> Vec<Issue> {
    if !budgets.require_unique_filenames || !report.complete {
        return Vec::new();
    }
    let mut names: Vec<_> = report
        .assets
        .iter()
        .filter(|asset| report.selected_formats().contains(&asset.format))
        .filter_map(|asset| {
            let path = asset.path.as_str();
            let name = path.rsplit('/').next()?;
            (!name.is_empty()).then_some((name, path))
        })
        .collect();
    names.sort_unstable();
    names.dedup();
    let mut issues = Vec::new();
    for group in names.chunk_by(|left, right| left.0 == right.0) {
        if group.len() > 1 {
            // Do not list every peer for every path: even a large group
            // produces one short finding per distinct conflicting record.
            let message = format!(
                "Exact filename is shared by {} successfully inventoried paths. If your project keys assets by filename, use unique filenames or hierarchical identifiers.",
                group.len()
            );
            for &(_, path) in group {
                issues.push(Issue::warning("ASSET_FILENAME_COLLISION", path, &message));
            }
        }
    }
    issues.sort_unstable_by(|left, right| left.path.cmp(&right.path));
    issues
}

/// Return warnings in path, code, then message order, independent of traversal order.
/// Paths are slash-separated, UTF-8 and relative to the scan root.
pub fn evaluate(assets: &[Asset], budgets: &Budgets) -> Vec<Issue> {
    let mut issues = Vec::new();
    let mut names = Vec::with_capacity(assets.len());
    for asset in assets {
        let format = asset.format.label();
        if asset.width > budgets.max_edge_pixels || asset.height > budgets.max_edge_pixels {
            issues.push(Issue::warning(
                match asset.format {
                    ImageFormat::Png => "PNG_DIMENSION_LARGE",
                    ImageFormat::Jpeg => "JPEG_DIMENSION_LARGE",
                    ImageFormat::Webp => "WEBP_DIMENSION_LARGE",
                },
                &asset.path,
                format!(
                    "{format} is {} x {} px. Check your target texture budget for sides over {} px.",
                    asset.width, asset.height, budgets.max_edge_pixels
                ),
            ));
        }
        if let Some(minimum) = budgets.min_edge_pixels {
            if asset.width < minimum || asset.height < minimum {
                issues.push(Issue::warning(
                    match asset.format {
                        ImageFormat::Png => "PNG_DIMENSION_SMALL",
                        ImageFormat::Jpeg => "JPEG_DIMENSION_SMALL",
                        ImageFormat::Webp => "WEBP_DIMENSION_SMALL",
                    },
                    &asset.path,
                    format!(
                        "{format} is {} x {} px. Review encoded sides under {minimum} px for your project.",
                        asset.width, asset.height
                    ),
                ));
            }
        }
        if asset.bytes > budgets.max_file_bytes {
            // Preserve the original default message exactly.
            let budget = if budgets.max_file_bytes == FILE_BUDGET_BYTES {
                "8 MiB".to_owned()
            } else {
                format!("{} bytes", budgets.max_file_bytes)
            };
            issues.push(Issue::warning(
                match asset.format {
                    ImageFormat::Png => "PNG_FILE_LARGE",
                    ImageFormat::Jpeg => "JPEG_FILE_LARGE",
                    ImageFormat::Webp => "WEBP_FILE_LARGE",
                },
                &asset.path,
                format!(
                    "{format} is {} bytes on disk. Review files over {budget} for download or package size.",
                    asset.bytes
                ),
            ));
        }
        // Both factors are u32; their product fits in u64 without overflow,
        // including the largest PNG header dimensions the scanner accepts.
        let pixels = u64::from(asset.width) * u64::from(asset.height);
        if let Some(max_pixels) = budgets.max_image_pixels {
            if pixels > max_pixels {
                issues.push(Issue::warning(
                    match asset.format {
                        ImageFormat::Png => "PNG_PIXEL_COUNT_LARGE",
                        ImageFormat::Jpeg => "JPEG_PIXEL_COUNT_LARGE",
                    ImageFormat::Webp => "WEBP_PIXEL_COUNT_LARGE",
                    },
                    &asset.path,
                    format!(
                        "{format} has {pixels} encoded pixels ({} x {} px). Review images over {max_pixels} encoded pixels.",
                        asset.width, asset.height
                    ),
                ));
            }
        }
        if let Some(multiple) = budgets.dimension_multiple {
            let width = multiple.width.get();
            let height = multiple.height.get();
            let width_remainder = asset.width % width;
            let height_remainder = asset.height % height;
            if width_remainder != 0 || height_remainder != 0 {
                issues.push(Issue::warning(
                    match asset.format {
                        ImageFormat::Png => "PNG_DIMENSION_MISALIGNED",
                        ImageFormat::Jpeg => "JPEG_DIMENSION_MISALIGNED",
                    ImageFormat::Webp => "WEBP_DIMENSION_MISALIGNED",
                    },
                    &asset.path,
                    format!(
                        "{format} has {} x {} px encoded dimensions. Review alignment to {width} x {height} px (width remainder {width_remainder} px, height remainder {height_remainder} px).",
                        asset.width, asset.height
                    ),
                ));
            } else if let Some(maximum) = budgets.max_grid_cells {
                // Only an exactly aligned image has a uniform grid under
                // the declared cell dimensions. Both quotients fit in u32;
                // widening before multiplication preserves every slot.
                let columns = asset.width / width;
                let rows = asset.height / height;
                let cells = u64::from(columns) * u64::from(rows);
                if cells > maximum.get() {
                    issues.push(Issue::warning(
                        "ASSET_GRID_CELL_COUNT_LARGE",
                        &asset.path,
                        format!(
                            "{format} aligned dimensions {} x {} px fit {columns} x {rows} uniform {width} x {height} px cells ({cells} potential grid slots), above the project maximum of {maximum}. Review the sheet; this is not an actual frame count.",
                            asset.width, asset.height
                        ),
                    ));
                }
            }
        }
        if let Some(ratio) = budgets.aspect_ratio {
            if !ratio.matches(asset.width, asset.height) {
                issues.push(Issue::warning(
                    match asset.format {
                        ImageFormat::Png => "PNG_ASPECT_RATIO_MISMATCH",
                        ImageFormat::Jpeg => "JPEG_ASPECT_RATIO_MISMATCH",
                        ImageFormat::Webp => "WEBP_ASPECT_RATIO_MISMATCH",
                    },
                    &asset.path,
                    format!(
                        "{format} has {} x {} px encoded dimensions, which do not match the requested {}:{} aspect ratio.",
                        asset.width, asset.height, ratio.width, ratio.height
                    ),
                ));
            }
        }
        if let Some(exact) = budgets.exact_dimensions {
            if asset.width != exact.width.get() || asset.height != exact.height.get() {
                issues.push(Issue::warning(
                    match asset.format {
                        ImageFormat::Png => "PNG_DIMENSION_MISMATCH",
                        ImageFormat::Jpeg => "JPEG_DIMENSION_MISMATCH",
                        ImageFormat::Webp => "WEBP_DIMENSION_MISMATCH",
                    },
                    &asset.path,
                    format!(
                        "{format} has {} x {} px encoded dimensions, which do not match the requested {} x {} px size.",
                        asset.width, asset.height, exact.width, exact.height
                    ),
                ));
            }
        }
        if budgets.power_of_two
            && (!asset.width.is_power_of_two() || !asset.height.is_power_of_two())
        {
            issues.push(Issue::warning(
                match asset.format {
                    ImageFormat::Png => "PNG_DIMENSION_NOT_POWER_OF_TWO",
                    ImageFormat::Jpeg => "JPEG_DIMENSION_NOT_POWER_OF_TWO",
                    ImageFormat::Webp => "WEBP_DIMENSION_NOT_POWER_OF_TWO",
                },
                &asset.path,
                format!(
                    "{format} has {} x {} px encoded dimensions. Review the project requirement for both sides to be powers of two.",
                    asset.width, asset.height
                ),
            ));
        }
        // Only inspect the already inventoried relative path. This is a
        // project convention, not Unicode normalization or a rename operation.
        if budgets.lowercase_paths && asset.path.bytes().any(|b| b.is_ascii_uppercase()) {
            issues.push(Issue::warning(
                match asset.format {
                    ImageFormat::Png => "PNG_PATH_ASCII_UPPERCASE",
                    ImageFormat::Jpeg => "JPEG_PATH_ASCII_UPPERCASE",
                    ImageFormat::Webp => "WEBP_PATH_ASCII_UPPERCASE",
                },
                &asset.path,
                format!("Relative {format} path contains uppercase ASCII letters (A-Z). Review your project's lowercase naming convention."),
            ));
        }
        if let Some(maximum) = budgets.max_relative_path_bytes {
            // Rust string length is the byte count of the raw UTF-8
            // slash-separated relative label, not the display/JSON form.
            let bytes = asset.path.len();
            if (bytes as u128) > u128::from(maximum.get()) {
                issues.push(Issue::warning(
                    "ASSET_RELATIVE_PATH_BYTES_LARGE",
                    &asset.path,
                    format!(
                        "Reported relative {format} path uses {bytes} UTF-8 bytes, above the project key budget of {maximum} bytes. Review the relative asset key; this is not an OS path-length limit."
                    ),
                ));
            }
        }
        names.push((
            asset.format,
            asset.path.to_ascii_lowercase(),
            asset.path.as_str(),
        ));
    }

    // Sort each distinct spelling once. A large collision group costs one warning
    // per path, not one per pair. Non-ASCII letters are deliberately not folded.
    names.sort_unstable();
    names.dedup();
    for group in names.chunk_by(|left, right| left.0 == right.0 && left.1 == right.1) {
        if group.len() > 1 {
            for &(format, _, path) in group {
                // Give each file one real, distinct peer even when the group is
                // large. Debug quoting keeps newlines and quotes unambiguous.
                let peer = if path == group[0].2 {
                    group[1].2
                } else {
                    group[0].2
                };
                let message = format!(
                    "{} relative {} paths match when ASCII letter case is ignored. One matching path is {peer:?}. Rename a file or folder so the paths differ by more than case.",
                    group.len(), format.label(),
                );
                issues.push(Issue::warning(
                    match format {
                        ImageFormat::Png => "PNG_PATH_CASE_COLLISION",
                        ImageFormat::Jpeg => "JPEG_PATH_CASE_COLLISION",
                        ImageFormat::Webp => "WEBP_PATH_CASE_COLLISION",
                    },
                    path,
                    message,
                ));
            }
        }
    }
    issues.sort_unstable_by(|left, right| {
        (&left.path, left.code, &left.message).cmp(&(&right.path, right.code, &right.message))
    });
    issues
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::model::Severity;

    fn asset(path: &str, width: u32, height: u32, bytes: u64) -> Asset {
        Asset {
            format: ImageFormat::Png,
            path: path.into(),
            width,
            height,
            bytes,
        }
    }

    #[test]
    fn grid_capacity_counts_only_aligned_records_and_widens_before_multiplication() {
        let cell = DimensionMultiple {
            width: NonZeroU32::new(8).unwrap(),
            height: NonZeroU32::new(4).unwrap(),
        };
        let mut budgets = Budgets {
            dimension_multiple: Some(cell),
            max_grid_cells: NonZeroU64::new(8),
            ..Budgets::default()
        };
        let records = [
            asset("equal.png", 16, 16, 80),
            asset("over.png", 24, 16, 80),
            asset("misaligned.png", 25, 16, 80),
            asset("undersized.png", 4, 4, 80),
        ];
        let issues = evaluate(&records, &budgets);
        let grid: Vec<_> = issues
            .iter()
            .filter(|i| i.code == "ASSET_GRID_CELL_COUNT_LARGE")
            .collect();
        assert_eq!(grid.len(), 1);
        assert_eq!(grid[0].path, "over.png");
        assert!(grid[0]
            .message
            .contains("3 x 4 uniform 8 x 4 px cells (12 potential grid slots)"));
        assert_eq!(
            issues
                .iter()
                .filter(|i| i.code == "PNG_DIMENSION_MISALIGNED")
                .count(),
            2
        );
        budgets.max_grid_cells = None;
        assert!(!evaluate(&records, &budgets)
            .iter()
            .any(|i| i.code == "ASSET_GRID_CELL_COUNT_LARGE"));

        budgets.dimension_multiple = Some(DimensionMultiple {
            width: NonZeroU32::new(1).unwrap(),
            height: NonZeroU32::new(1).unwrap(),
        });
        let max = u64::from(u32::MAX) * u64::from(u32::MAX);
        let big = [asset("widened.png", u32::MAX, u32::MAX, 80)];
        for (maximum, expected) in [(max - 1, 1), (max, 0), (u64::MAX, 0)] {
            budgets.max_grid_cells = NonZeroU64::new(maximum);
            let actual: Vec<_> = evaluate(&big, &budgets)
                .into_iter()
                .filter(|i| i.code == "ASSET_GRID_CELL_COUNT_LARGE")
                .collect();
            assert_eq!(actual.len(), expected);
            if expected == 1 {
                assert!(actual[0]
                    .message
                    .contains(&format!("{max} potential grid slots")));
            }
        }
    }

    #[test]
    fn relative_key_budget_counts_raw_utf8_not_codepoints_or_display_escapes() {
        let assets = [
            asset("a/漢.png", 16, 16, 100),       // 9
            asset("b/🙂.png", 16, 16, 100),       // 10
            asset("c/é.png", 16, 16, 100),        // 8
            asset("d/e\u{301}.png", 16, 16, 100), // 9 (distinct raw spelling)
            asset("e/\u{200b}.png", 16, 16, 100), // 9 even if report displays a note
            asset("한글/🙂.png", 16, 16, 100),    // 15
        ];
        let budgets = Budgets {
            max_relative_path_bytes: NonZeroU64::new(9),
            ..Budgets::default()
        };
        let issues = evaluate(&assets, &budgets);
        assert_eq!(
            issues.iter().map(|i| i.path.as_str()).collect::<Vec<_>>(),
            ["b/🙂.png", "한글/🙂.png"]
        );
        assert!(issues[0].message.contains("10 UTF-8 bytes"));
        assert!(issues[1].message.contains("15 UTF-8 bytes"));
        assert!(issues.iter().all(
            |i| i.code == "ASSET_RELATIVE_PATH_BYTES_LARGE" && i.severity == Severity::Warning
        ));
        let unlimited = Budgets {
            max_relative_path_bytes: NonZeroU64::new(u64::MAX),
            ..budgets
        };
        assert!(evaluate(&assets, &unlimited).is_empty());
        assert!(evaluate(&assets, &Budgets::default()).is_empty());
    }

    #[test]
    fn unique_filenames_are_exact_selected_complete_and_deterministic() {
        let budgets = Budgets {
            require_unique_filenames: true,
            ..Budgets::default()
        };
        let mut report = ScanReport {
            include_jpeg: true,
            assets: vec![
                asset("ui/icon.png", 16, 16, 64),
                asset("icon.png", 16, 16, 64),
                asset("items/icon.png", 16, 16, 64),
                asset("Items/Icon.png", 16, 16, 64),
                asset("items/icon.png", 16, 16, 64),
                asset("raw/é.png", 16, 16, 64),
                asset("other/e\u{301}.png", 16, 16, 64),
                Asset {
                    format: ImageFormat::Jpeg,
                    ..asset("a/photo.jpg", 16, 16, 64)
                },
                Asset {
                    format: ImageFormat::Jpeg,
                    ..asset("b/photo.jpg", 16, 16, 64)
                },
                Asset {
                    format: ImageFormat::Webp,
                    ..asset("b/atlas.webp", 16, 16, 64)
                },
                Asset {
                    format: ImageFormat::Webp,
                    ..asset("a/atlas.webp", 16, 16, 64)
                },
            ],
            ..ScanReport::default()
        };
        let first = evaluate_unique_filenames(&report, &budgets);
        assert_eq!(
            first.iter().map(|i| i.path.as_str()).collect::<Vec<_>>(),
            [
                "a/photo.jpg",
                "b/photo.jpg",
                "icon.png",
                "items/icon.png",
                "ui/icon.png"
            ]
        );
        assert!(first
            .iter()
            .all(|i| i.code == "ASSET_FILENAME_COLLISION" && i.severity == Severity::Warning));
        assert!(first[0]
            .message
            .contains("2 successfully inventoried paths"));
        assert!(first[2]
            .message
            .contains("3 successfully inventoried paths"));
        report.assets.reverse();
        assert_eq!(evaluate_unique_filenames(&report, &budgets), first);
        assert!(evaluate_unique_filenames(&report, &Budgets::default()).is_empty());
        report.include_webp = true;
        assert_eq!(evaluate_unique_filenames(&report, &budgets).len(), 7);
        report.complete = false;
        assert!(evaluate_unique_filenames(&report, &budgets).is_empty());
        assert!(evaluate_unique_filenames(&ScanReport::default(), &budgets).is_empty());
    }

    #[test]
    fn unique_filename_group_is_linear_at_inventory_cap() {
        let report = ScanReport {
            assets: (0..crate::model::MAX_ENTRIES)
                .map(|n| asset(&format!("folder-{n:05}/hero.png"), 16, 16, 64))
                .collect(),
            ..ScanReport::default()
        };
        let budgets = Budgets {
            require_unique_filenames: true,
            ..Budgets::default()
        };
        let issues = evaluate_unique_filenames(&report, &budgets);
        assert_eq!(issues.len(), crate::model::MAX_ENTRIES);
        assert_eq!(issues[0].path, "folder-00000/hero.png");
        assert_eq!(issues.last().unwrap().path, "folder-19999/hero.png");
        assert!(issues.iter().all(|i| i.message == issues[0].message
            && i.message.contains("20000 successfully inventoried paths")
            && i.message.len() < 200));
    }

    #[test]
    fn lowercase_path_convention_is_ascii_only_and_distinct_from_case_collision() {
        let budgets = Budgets {
            lowercase_paths: true,
            ..Budgets::default()
        };
        let assets = [
            asset("folder/item.png", 16, 32, 64),
            asset("Folder/item.PNG", 16, 32, 64),
            asset("Icon.png", 16, 32, 64),
            asset("Ω/Ж.png", 16, 32, 64),
        ];
        let issues = evaluate(&assets, &budgets);
        let pairs: Vec<_> = issues.iter().map(|i| (i.path.as_str(), i.code)).collect();
        assert_eq!(
            pairs,
            [
                ("Folder/item.PNG", "PNG_PATH_ASCII_UPPERCASE"),
                ("Folder/item.PNG", "PNG_PATH_CASE_COLLISION"),
                ("Icon.png", "PNG_PATH_ASCII_UPPERCASE"),
                ("folder/item.png", "PNG_PATH_CASE_COLLISION"),
            ]
        );
        let old = evaluate(&assets, &Budgets::default());
        assert_eq!(
            old,
            issues
                .into_iter()
                .filter(|i| i.code != "PNG_PATH_ASCII_UPPERCASE")
                .collect::<Vec<_>>()
        );
    }

    #[test]
    fn power_of_two_checks_both_axes_once_and_handles_full_u32() {
        let budgets = Budgets {
            max_edge_pixels: u32::MAX,
            power_of_two: true,
            ..Budgets::default()
        };
        let cases = [
            ("one.png", 1, 1),
            ("rectangle.png", 2, 1 << 31),
            ("width.png", 3, 2),
            ("height.png", 4, 5),
            ("both.png", u32::MAX, 7),
        ];
        let assets: Vec<_> = cases
            .iter()
            .map(|&(path, w, h)| asset(path, w, h, 64))
            .collect();
        let observed = evaluate(&assets, &budgets);
        assert_eq!(
            observed
                .iter()
                .map(|i| (i.path.as_str(), i.code))
                .collect::<Vec<_>>(),
            [
                ("both.png", "PNG_DIMENSION_NOT_POWER_OF_TWO"),
                ("height.png", "PNG_DIMENSION_NOT_POWER_OF_TWO"),
                ("width.png", "PNG_DIMENSION_NOT_POWER_OF_TWO"),
            ]
        );
        assert_eq!(observed[0].severity, Severity::Warning);
        assert!(observed[0].message.contains("4294967295 x 7 px"));
        assert!(evaluate(
            &assets,
            &Budgets {
                power_of_two: false,
                ..budgets
            }
        )
        .is_empty());
    }

    #[test]
    fn exact_size_requires_both_ordered_axes_and_warns_once() {
        let budgets = Budgets {
            exact_dimensions: Some(ExactDimensions {
                width: NonZeroU32::new(32).unwrap(),
                height: NonZeroU32::new(16).unwrap(),
            }),
            ..Budgets::default()
        };
        let issues = evaluate(
            &[
                asset("equal.png", 32, 16, 64),
                asset("width.png", 31, 16, 64),
                asset("height.png", 32, 17, 64),
                asset("scaled.png", 64, 32, 64),
                asset("rotated.png", 16, 32, 64),
            ],
            &budgets,
        );
        let rows: Vec<_> = issues.iter().map(|i| (i.path.as_str(), i.code)).collect();
        assert_eq!(
            rows,
            [
                ("height.png", "PNG_DIMENSION_MISMATCH"),
                ("rotated.png", "PNG_DIMENSION_MISMATCH"),
                ("scaled.png", "PNG_DIMENSION_MISMATCH"),
                ("width.png", "PNG_DIMENSION_MISMATCH"),
            ]
        );
        assert!(issues
            .iter()
            .all(|i| i.message.contains("requested 32 x 16 px size")));
    }

    #[test]
    fn minimum_and_maximum_sides_are_inclusive_and_each_asset_warns_once_per_rule() {
        let budgets = Budgets {
            min_edge_pixels: Some(16),
            max_edge_pixels: 32,
            ..Budgets::default()
        };
        let issues = evaluate(
            &[
                asset("equal.png", 16, 32, 64),
                asset("small.png", 15, 15, 64),
                asset("narrow.png", 15, 32, 64),
                asset("opposite.png", 8, 64, 64),
                asset("large.png", 16, 33, 64),
            ],
            &budgets,
        );
        let observed: Vec<_> = issues.iter().map(|i| (i.path.as_str(), i.code)).collect();
        assert_eq!(
            observed,
            [
                ("large.png", "PNG_DIMENSION_LARGE"),
                ("narrow.png", "PNG_DIMENSION_SMALL"),
                ("opposite.png", "PNG_DIMENSION_LARGE"),
                ("opposite.png", "PNG_DIMENSION_SMALL"),
                ("small.png", "PNG_DIMENSION_SMALL"),
            ]
        );
    }

    #[test]
    fn aspect_ratio_exact_cross_products_and_unreduced_terms() {
        let ratio = |width, height| AspectRatio {
            width: NonZeroU32::new(width).unwrap(),
            height: NonZeroU32::new(height).unwrap(),
        };
        assert!(ratio(32, 18).matches(16, 9));
        assert!(ratio(32, 18).matches(1280, 720));
        assert!(!ratio(16, 9).matches(32, 9));
        assert!(!ratio(16, 9).matches(9, 16));
        assert!(ratio(u32::MAX, u32::MAX - 1).matches(u32::MAX, u32::MAX - 1));
        assert!(!ratio(u32::MAX, u32::MAX - 1).matches(u32::MAX - 1, u32::MAX - 2));
        assert!(ratio(u32::MAX, u32::MAX).matches(1, 1));
    }

    #[test]
    fn minimum_inventory_counts_successful_paths_only_when_complete() {
        let budgets = Budgets {
            min_assets: Some(2),
            ..Budgets::default()
        };
        let mut report = ScanReport {
            include_jpeg: true,
            include_webp: true,
            ..ScanReport::default()
        };
        let issue = evaluate_min_assets(&report, &budgets).unwrap();
        assert_eq!(
            (issue.code, issue.path.as_str(), issue.severity),
            ("ASSET_INVENTORY_SMALL", "", Severity::Warning)
        );
        assert!(issue.message.contains(
            "Inventoried 0 PNG/JPEG/WebP metadata record(s), below the project minimum of 2."
        ));
        report.assets.push(asset("a.png", 16, 32, 64));
        assert!(evaluate_min_assets(&report, &budgets)
            .unwrap()
            .message
            .contains("Inventoried 1"));
        report.complete = false;
        assert!(evaluate_min_assets(&report, &budgets).is_none());
        report.complete = true;
        report.assets.push(asset("b.png", 16, 32, 64));
        assert!(evaluate_min_assets(&report, &budgets).is_none());
        report.assets.push(asset("c.png", 16, 32, 64));
        assert!(evaluate_min_assets(&report, &budgets).is_none());
        report.assets.clear();
        assert!(evaluate_min_assets(&report, &Budgets::default()).is_none());
    }

    #[test]
    fn maximum_inventory_counts_paths_only_when_complete_strictly_above() {
        let budgets = Budgets {
            max_assets: Some(2),
            ..Budgets::default()
        };
        let mut report = ScanReport {
            include_jpeg: true,
            include_webp: true,
            ..ScanReport::default()
        };
        assert!(evaluate_max_assets(&report, &budgets).is_none());
        report.assets.push(asset("a.png", 16, 32, 64));
        assert!(evaluate_max_assets(&report, &budgets).is_none());
        report.assets.push(asset("b.png", 16, 32, 64));
        assert!(evaluate_max_assets(&report, &budgets).is_none());
        report.assets.push(asset("c.png", 16, 32, 64));
        let issue = evaluate_max_assets(&report, &budgets).unwrap();
        assert_eq!(
            (issue.code, issue.path.as_str(), issue.severity),
            ("ASSET_INVENTORY_LARGE", "", Severity::Warning)
        );
        assert!(issue.message.contains(
            "Inventoried 3 PNG/JPEG/WebP metadata record(s), above the project maximum of 2."
        ));
        assert!(evaluate_max_assets(&report, &Budgets::default()).is_none());
        report.complete = false;
        assert!(evaluate_max_assets(&report, &budgets).is_none());
    }

    #[test]
    fn required_format_needs_one_selected_metadata_record_and_completed_scan() {
        for required in [ImageFormat::Png, ImageFormat::Jpeg, ImageFormat::Webp] {
            let budgets = Budgets {
                required_format: Some(required),
                ..Budgets::default()
            };
            let mut report = ScanReport {
                include_jpeg: true,
                include_webp: true,
                ..ScanReport::default()
            };
            let mut other = asset("other.png", 16, 32, 64);
            if required == ImageFormat::Png {
                other.format = ImageFormat::Jpeg;
            }
            report.assets.push(other);
            let issue = evaluate_required_format(&report, &budgets).unwrap();
            assert_eq!(
                (issue.code, issue.path.as_str(), issue.severity),
                ("ASSET_REQUIRED_FORMAT_MISSING", "", Severity::Warning)
            );
            assert!(issue.message.contains(required.label()));
            assert!(evaluate_required_format(&report, &Budgets::default()).is_none());
            report.complete = false;
            assert!(evaluate_required_format(&report, &budgets).is_none());
            report.complete = true;
            let mut matching = asset("required", 16, 32, 64);
            matching.format = required;
            report.assets.push(matching);
            assert!(evaluate_required_format(&report, &budgets).is_none());
        }
        let budgets = Budgets {
            required_format: Some(ImageFormat::Jpeg),
            ..Budgets::default()
        };
        assert!(evaluate_required_format(&ScanReport::default(), &budgets).is_none());
    }

    #[test]
    fn selected_format_total_uses_widened_bytes_and_only_completed_selected_reports() {
        for format in [ImageFormat::Png, ImageFormat::Jpeg, ImageFormat::Webp] {
            let budgets = Budgets {
                max_format_total_file_bytes: Some(FormatFileBudget {
                    format,
                    maximum: NonZeroU64::new(u64::MAX).unwrap(),
                }),
                ..Budgets::default()
            };
            let mut report = ScanReport {
                include_jpeg: true,
                include_webp: true,
                ..ScanReport::default()
            };
            let mut other = asset("other", 1, 1, u64::MAX);
            other.format = if format == ImageFormat::Png {
                ImageFormat::Jpeg
            } else {
                ImageFormat::Png
            };
            report.assets.push(other);
            assert_eq!(observed_format_total_file_bytes(&report.assets, format), 0);
            assert!(evaluate_format_total_file_bytes(&report, &budgets).is_none());

            let mut selected = asset("selected-a", 1, 1, u64::MAX);
            selected.format = format;
            report.assets.push(selected.clone());
            assert_eq!(
                observed_format_total_file_bytes(&report.assets, format),
                u128::from(u64::MAX)
            );
            assert!(evaluate_format_total_file_bytes(&report, &budgets).is_none());
            selected.path = "selected-b".into();
            report.assets.push(selected);
            let total = 2 * u128::from(u64::MAX);
            assert_eq!(
                observed_format_total_file_bytes(&report.assets, format),
                total
            );
            let issue = evaluate_format_total_file_bytes(&report, &budgets).unwrap();
            assert_eq!(
                (issue.severity, issue.code, issue.path.as_str()),
                (Severity::Warning, "ASSET_FORMAT_TOTAL_FILE_BYTES_LARGE", "")
            );
            assert!(issue.message.contains(&format!(
                "{} file sizes total {total} bytes",
                format.label()
            )));
            assert!(evaluate_format_total_file_bytes(&report, &Budgets::default()).is_none());
            report.complete = false;
            assert!(evaluate_format_total_file_bytes(&report, &budgets).is_none());
            assert_eq!(
                observed_format_total_file_bytes(&report.assets, format),
                total
            );
            if format != ImageFormat::Png {
                report.complete = true;
                report.include_jpeg = false;
                report.include_webp = false;
                assert!(evaluate_format_total_file_bytes(&report, &budgets).is_none());
            }
        }
    }

    #[test]
    fn total_inventory_budget_uses_exact_widened_bytes_and_only_completed_reports() {
        let budgets = Budgets {
            max_total_file_bytes: Some(u64::MAX),
            ..Budgets::default()
        };
        let mut report = ScanReport {
            assets: vec![asset("a.png", 1, 1, u64::MAX)],
            ..ScanReport::default()
        };
        assert_eq!(
            observed_total_file_bytes(&report.assets),
            u128::from(u64::MAX)
        );
        assert!(evaluate_total_file_bytes(&report, &budgets).is_none());
        report.assets.push(asset("b.png", 1, 1, 1));
        assert_eq!(
            observed_total_file_bytes(&report.assets),
            u128::from(u64::MAX) + 1
        );
        let over = evaluate_total_file_bytes(&report, &budgets).unwrap();
        assert_eq!(
            (over.severity, over.code, over.path.as_str()),
            (Severity::Warning, "ASSET_TOTAL_FILE_BYTES_LARGE", "")
        );
        assert!(over.message.contains("18446744073709551616 bytes on disk"));
        report.assets[1].bytes = u64::MAX;
        assert!(evaluate_total_file_bytes(&report, &budgets)
            .unwrap()
            .message
            .contains("36893488147419103230 bytes on disk"));
        report.complete = false;
        assert_eq!(
            observed_total_file_bytes(&report.assets),
            2 * u128::from(u64::MAX)
        );
        assert!(evaluate_total_file_bytes(&report, &budgets).is_none());
        report.complete = true;
        assert!(evaluate_total_file_bytes(&report, &Budgets::default()).is_none());
        report.assets.clear();
        assert_eq!(observed_total_file_bytes(&report.assets), 0);
        assert!(evaluate_total_file_bytes(&report, &budgets).is_none());
    }

    #[test]
    fn total_encoded_pixels_use_widened_products_and_sum_only_when_complete() {
        let budgets = Budgets {
            max_total_image_pixels: Some(u64::MAX),
            ..Budgets::default()
        };
        let mut report = ScanReport {
            assets: vec![asset("a.png", u32::MAX, u32::MAX, 1)],
            ..ScanReport::default()
        };
        assert!(evaluate_total_image_pixels(&report, &budgets).is_none());
        // This second product makes the sum exactly u64::MAX.
        report.assets.push(asset("b.png", u32::MAX, 2, 1));
        assert_eq!(
            observed_total_image_pixels(&report.assets),
            u128::from(u64::MAX)
        );
        assert!(evaluate_total_image_pixels(&report, &budgets).is_none());
        report.assets.push(asset("c.png", 1, 1, 1));
        let over = evaluate_total_image_pixels(&report, &budgets).unwrap();
        assert_eq!(
            (over.severity, over.code, over.path.as_str()),
            (Severity::Warning, "ASSET_TOTAL_IMAGE_PIXELS_LARGE", "")
        );
        assert!(over.message.contains("18446744073709551616 encoded pixels"));
        report.complete = false;
        assert_eq!(
            observed_total_image_pixels(&report.assets),
            u128::from(u64::MAX) + 1
        );
        assert!(evaluate_total_image_pixels(&report, &budgets).is_none());
        report.complete = true;
        assert!(evaluate_total_image_pixels(&report, &Budgets::default()).is_none());
        report.assets.clear();
        assert_eq!(observed_total_image_pixels(&report.assets), 0);
        assert!(evaluate_total_image_pixels(&report, &budgets).is_none());
    }

    #[test]
    fn budgets_are_strictly_greater_and_accept_non_square_non_power_of_two() {
        let issues = evaluate(
            &[
                asset("a.png", 4096, 37, FILE_BUDGET_BYTES),
                asset("b.png", 3, 4095, FILE_BUDGET_BYTES - 1),
                asset("c.png", 4097, 2, 64),
                asset("d.png", 1, 4097, 64),
                asset("e.png", 4097, 4098, FILE_BUDGET_BYTES + 1),
                asset("f.png", 13, 7, FILE_BUDGET_BYTES + 1),
            ],
            &Budgets::default(),
        );
        let pairs: Vec<_> = issues.iter().map(|i| (i.path.as_str(), i.code)).collect();
        assert_eq!(
            pairs,
            [
                ("c.png", "PNG_DIMENSION_LARGE"),
                ("d.png", "PNG_DIMENSION_LARGE"),
                ("e.png", "PNG_DIMENSION_LARGE"),
                ("e.png", "PNG_FILE_LARGE"),
                ("f.png", "PNG_FILE_LARGE"),
            ]
        );
        assert!(issues
            .iter()
            .all(|i| matches!(i.severity, Severity::Warning)));
        assert!(issues[0].message.contains("4097 x 2"));
        assert!(issues[3].message.contains("8388609 bytes on disk"));
    }

    #[test]
    fn ascii_fold_uses_the_entire_path_and_warns_each_distinct_spelling_once() {
        let inputs = [
            "UI/Hero.png",
            "ui/hero.PNG",
            "UI/Hero.png",
            "uI/HERO.png",
            "map/hero.png",
            "other/hero.png",
            "UI/map.png",
            "ui/portrait.png",
            "É.png",
            "é.png",
            "e\u{301}.png",
            "한글/hero.png",
        ];
        let mut assets: Vec<_> = inputs.iter().map(|p| asset(p, 96, 31, 96)).collect();
        let before = evaluate(&assets, &Budgets::default());
        assets.reverse();
        let after = evaluate(&assets, &Budgets::default());
        let rows = |items: &[Issue]| -> Vec<(String, &'static str, String)> {
            items
                .iter()
                .map(|i| (i.path.clone(), i.code, i.message.clone()))
                .collect()
        };
        assert_eq!(rows(&before), rows(&after));
        assert_eq!(
            before.iter().map(|i| i.path.as_str()).collect::<Vec<_>>(),
            ["UI/Hero.png", "uI/HERO.png", "ui/hero.PNG"]
        );
        assert!(before.iter().all(|i| i.code == "PNG_PATH_CASE_COLLISION"
            && i.message.starts_with("3 relative PNG paths")));
        let peers = ["uI/HERO.png", "UI/Hero.png", "UI/Hero.png"];
        for (issue, peer) in before.iter().zip(peers) {
            assert_ne!(issue.path, peer);
            assert!(issue
                .message
                .contains(&format!("One matching path is {peer:?}.")));
            assert!(!issue.message.contains(&format!("{:?}", issue.path)));
        }
    }

    #[test]
    fn many_case_variants_generate_linear_not_pairwise_output() {
        let make_name = |bits: usize| {
            let mut s: String = (0..10)
                .map(|i| if bits & (1 << i) == 0 { 'A' } else { 'a' })
                .collect();
            s.push_str(".png");
            s
        };
        let assets: Vec<_> = (0..1024)
            .rev()
            .map(|n| asset(&make_name(n), 1, 1, 67))
            .collect();
        let issues = evaluate(&assets, &Budgets::default());
        assert_eq!(issues.len(), assets.len());
        assert!(issues
            .iter()
            .all(|i| i.message.starts_with("1024 relative PNG paths") && i.message.len() < 200));
        assert_eq!(issues.first().unwrap().path, "AAAAAAAAAA.png");
        assert_eq!(issues.last().unwrap().path, "aaaaaaaaaa.png");
    }

    #[test]
    fn peer_names_with_control_characters_are_quoted_on_a_single_line() {
        let assets = [
            asset("art/\"A\nB.png", 1, 1, 67),
            asset("art/\"a\nb.PNG", 1, 1, 67),
        ];
        let issues = evaluate(&assets, &Budgets::default());
        assert_eq!(issues.len(), 2);
        for (issue, peer) in issues.iter().zip(assets.iter().rev()) {
            assert!(issue.message.contains(&format!("{:?}", peer.path)));
            assert!(!issue.message.contains('\n'));
        }
    }

    #[test]
    fn empty_input_has_no_issues() {
        assert!(evaluate(&[], &Budgets::default()).is_empty());
    }
}
