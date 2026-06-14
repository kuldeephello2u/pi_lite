use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Deserialize)]
pub struct TierConfig {
    pub base_risk: String,
    pub approval_strategy: String,
    pub paths: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct PolicyConfig {
    pub blast_radius: Option<HashMap<String, TierConfig>>,
}

pub struct PolicyEngine {
    config: PolicyConfig,
}

impl PolicyEngine {
    pub fn new(root_dir: &Path) -> Self {
        let mut config = PolicyConfig { blast_radius: None };

        let paths = vec![
            root_dir.join("pi_lite.policy.yaml"),
            PathBuf::from("/home/kuldeep/Desktop/code/pi_lite/pi_lite.policy.yaml"), // Fallback to engine root
        ];

        for p in paths {
            if p.exists() {
                if let Ok(content) = fs::read_to_string(&p) {
                    if let Ok(parsed) = serde_yaml::from_str::<PolicyConfig>(&content) {
                        config = parsed;
                        break;
                    }
                }
            }
        }

        Self { config }
    }

    pub fn evaluate_blast_radius(&self, file_path: &str) -> serde_json::Value {
        let norm_path = file_path.replace("\\", "/");

        if let Some(blast_config) = &self.config.blast_radius {
            for (tier, cfg) in blast_config {
                for pattern in &cfg.paths {
                    // Simple glob match: checking if pattern matches using `glob` crate Pattern
                    let glob_pattern = if pattern.starts_with("*") {
                        pattern.clone()
                    } else {
                        format!("**/{}", pattern)
                    };
                    
                    if let Ok(compiled) = glob::Pattern::new(&glob_pattern) {
                        if compiled.matches(&norm_path) {
                            return json!({
                                "isolation": tier,
                                "base_risk": cfg.base_risk,
                                "approval_strategy": cfg.approval_strategy,
                                "confidence": 0.92,
                                "classification_reason": [format!("Matched path rule: {}", pattern)]
                            });
                        }
                    } else if norm_path.contains(pattern) {
                        return json!({
                            "isolation": tier,
                            "base_risk": cfg.base_risk,
                            "approval_strategy": cfg.approval_strategy,
                            "confidence": 0.92,
                            "classification_reason": [format!("Matched substring rule: {}", pattern)]
                        });
                    }
                }
            }
        }

        json!({
            "isolation": "unknown",
            "base_risk": "medium",
            "approval_strategy": "manual_approval_required",
            "confidence": 0.5,
            "classification_reason": ["No matching path rule found in pi_lite.policy.yaml"]
        })
    }
}
