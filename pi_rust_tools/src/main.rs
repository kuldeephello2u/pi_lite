use clap::{Parser, Subcommand};
use std::path::PathBuf;
use walkdir::WalkDir;
use serde_json;

mod analyzer;
mod rule_expert;
mod business_logic;

#[derive(Parser)]
#[command(author, version, about, long_about = None)]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Scan state models for sync omissions
    ScanState {
        /// Target directory or file to scan
        #[arg(short, long)]
        target: PathBuf,
    },
    /// Scan codebase for multi-line invariant rules
    ScanRules {
        /// Target directory or file to scan
        #[arg(short, long)]
        target: PathBuf,
    },
    /// Scan codebase for business logic registry and drift
    ScanBusinessLogic {
        /// Target workspace to scan
        #[arg(short, long)]
        target: PathBuf,
    },
}

fn main() {
    let cli = Cli::parse();

    match cli.command {
        Commands::ScanState { target } => {
            let mut all_issues = Vec::new();
            
            let walker = WalkDir::new(target).into_iter();
            for entry in walker.filter_map(Result::ok) {
                if entry.file_type().is_file() {
                    let path = entry.path();
                    if let Some(ext) = path.extension() {
                        if ext == "dart" {
                            if let Ok(content) = std::fs::read_to_string(path) {
                                let issues = analyzer::analyze_dart_file(&content);
                                for issue in issues {
                                    all_issues.push(format!("File '{}': {}", path.display(), issue));
                                }
                            }
                        }
                    }
                }
            }

            let output = serde_json::json!({
                "status": if all_issues.is_empty() { "ok" } else { "issues_found" },
                "issues": all_issues
            });
            
            println!("{}", serde_json::to_string_pretty(&output).unwrap());
        }
        Commands::ScanRules { target } => {
            let results = rule_expert::scan_directory(&target);
            let output = serde_json::json!(results);
            println!("{}", serde_json::to_string_pretty(&output).unwrap());
        }
        Commands::ScanBusinessLogic { target } => {
            let results = business_logic::scan_business_logic(&target);
            println!("{}", serde_json::to_string_pretty(&results).unwrap());
        }
    }
}
