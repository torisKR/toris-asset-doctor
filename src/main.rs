#![forbid(unsafe_code)]

mod cli;
mod model;
mod policy;
mod scan;

fn main() -> std::process::ExitCode {
    std::process::ExitCode::from(cli::run())
}
