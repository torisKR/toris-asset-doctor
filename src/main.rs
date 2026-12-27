#![forbid(unsafe_code)]

mod cli;
mod jpeg;
mod model;
mod policy;
mod report_dimensions;
mod report_html;
mod scan;
mod webp;

fn main() -> std::process::ExitCode {
    std::process::ExitCode::from(cli::run())
}
