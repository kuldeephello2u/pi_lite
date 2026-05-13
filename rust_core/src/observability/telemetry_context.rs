use serde::{Deserialize, Serialize};
use std::path::Path;
use uuid::Uuid;
use chrono::{DateTime, Utc};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TelemetryContext {
    pub project_name: String,
    pub repo_root: String,
    pub git_branch: String,
    pub git_commit: String,
    pub session_id: String,
    pub started_at: DateTime<Utc>,
}

impl TelemetryContext {
    pub fn detect(root: &str) -> Self {
        let root_path = Path::new(root);
        let project_name = root_path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("unknown")
            .to_string();

        let mut branch = "unknown".to_string();
        let mut commit = "unknown".to_string();

        // Simple git detection via command line
        if let Ok(output) = std::process::Command::new("git")
            .args(["rev-parse", "--abbrev-ref", "HEAD"])
            .current_dir(root_path)
            .output()
        {
            if output.status.success() {
                branch = String::from_utf8_lossy(&output.stdout).trim().to_string();
            }
        }

        if let Ok(output) = std::process::Command::new("git")
            .args(["rev-parse", "HEAD"])
            .current_dir(root_path)
            .output()
        {
            if output.status.success() {
                commit = String::from_utf8_lossy(&output.stdout).trim().to_string();
            }
        }

        Self {
            project_name,
            repo_root: root.to_string(),
            git_branch: branch,
            git_commit: commit,
            session_id: Uuid::new_v4().to_string(),
            started_at: Utc::now(),
        }
    }
}
