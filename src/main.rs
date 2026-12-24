#![forbid(unsafe_code)]

mod cli;
mod duplicate_files;
mod duplicates;
mod model;
mod policy;
mod scan;

fn main() -> std::process::ExitCode {
    std::process::ExitCode::from(cli::run())
}
