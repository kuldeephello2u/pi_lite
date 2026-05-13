use serde::{Deserialize, Serialize};
use std::process::Command;
use std::path::Path;
use chrono::{DateTime, Utc};
use uuid::Uuid;

#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct TelemetryContext {
    pub project_name: String,
    pub repo_root: String,
    pub git_branch: String,
    pub git_commit: String,
    pub session_id: String,
    pub started_at: String,
}

impl TelemetryContext {
    pub fn detect(root_hint: &str) -> Self {
        let repo_root = Self::get_repo_root(root_hint);
        let project_name = Path::new(&repo_root)
            .file_name()
            .and_then(|s| s.to_str())
            .unwrap_or("unknown-project")
            .to_string();
        
        let git_branch = Self::run_git(&repo_root, &["rev-parse", "--abbrev-ref", "HEAD"]);
        let git_commit = Self::run_git(&repo_root, &["rev-parse", "HEAD"]);
        
        Self {
            project_name,
            repo_root,
            git_branch,
            git_commit,
            session_id: Uuid::new_v4().to_string(),
            started_at: Utc::now().to_rfc3339(),
        }
    }

    fn get_repo_root(hint: &str) -> String {
        let output = Command::new("git")
            .args(&["rev-parse", "--show-toplevel"])
            .current_dir(hint)
            .output();
        
        match output {
            Ok(out) if out.status.success() => {
                String::from_utf8_lossy(&out.stdout).trim().to_string()
            }
            _ => hint.to_string(),
        }
    }

    fn run_git(dir: &str, args: &[&str]) -> String {
        let output = Command::new("git")
            .args(args)
            .current_dir(dir)
            .output();
        
        match output {
            Ok(out) if out.status.success() => {
                String::from_utf8_lossy(&out.stdout).trim().to_string()
            }
            _ => "unknown".to_string(),
        }
    }

    pub fn get_telemetry_path(&self, base_data_dir: &str) -> std::path::PathBuf {
        let date = Utc::now().format("%Y-%m-%d").to_string();
        std::path::Path::new(base_data_dir)
            .join("telemetry")
            .join(&self.project_name)
            .join(date)
            .join(&self.session_id)
    }
}
