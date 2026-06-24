use regex::Regex;
use serde::Serialize;
use std::path::{Path, PathBuf};
use walkdir::WalkDir;
use rayon::prelude::*;

#[derive(Serialize)]
pub struct MatchResult {
    pub rule_id: String,
    pub filepath: String,
    pub start_line: usize,
    pub end_line: usize,
    pub matched_text: String,
    pub why_it_matched: String,
    pub severity: String,
    pub suggested_next_action: String,
}

pub struct Rule {
    pub rule_id: &'static str,
    pub pattern: Regex,
    pub description: &'static str,
    pub severity: &'static str,
    pub suggested_action: &'static str,
}

impl Rule {
    pub fn new(rule_id: &'static str, pattern_str: &str, description: &'static str, severity: &'static str, suggested_action: &'static str) -> Self {
        // We compile all rules with dotall equivalent implicitly if we just run them over full files,
        // wait, the Python code used DOTALL for multiline.
        // In Rust regex, `(?s)` turns on dot matching newline.
        let full_pattern = format!("(?s){}", pattern_str);
        Self {
            rule_id,
            pattern: Regex::new(&full_pattern).expect("Failed to compile regex rule"),
            description,
            severity,
            suggested_action,
        }
    }
}

pub fn get_default_rules() -> Vec<Rule> {
    vec![
        Rule::new(
            "fastapi_multiline_decorator",
            r#"@app\.(get|post|put|delete|patch|websocket)\(\s*["']/[^"']*["']\s*(?:,[^)]+)?response_model\s*=\s*[a-zA-Z0-9_]+[^)]*\)"#,
            "Multi-line FastAPI route decorator matches potential API boundaries.",
            "medium",
            "Verify model schemas match frontend consumer code to prevent type drift.",
        ),
        Rule::new(
            "dart_multiline_constructor",
            r#"[a-zA-Z0-9_]+\.from[a-zA-Z0-9_]+\(\s*(?:[^)]+,\s*)?[a-zA-Z0-9_]+:\s*[^)]+\)"#,
            "Multi-line Dart model deserializer/factory constructor signature matched.",
            "low",
            "Validate parameter mappings against backend schema invariants.",
        ),
        Rule::new(
            "multiline_binary_contract_constant",
            r#"(?:const|final)\s+(?:[a-zA-Z0-9_<>]+\s+)?[a-zA-Z0-9_]+\s*=\s*\[\s*(?:['"][a-zA-Z0-9_]+['"]\s*,?\s*\n?\s*){3,}\]"#,
            "Multi-line binary contract array constant declaration observed.",
            "high",
            "Confirm columns and field counts match database column boundaries.",
        ),
    ]
}

pub fn scan_directory(target: &Path) -> Vec<MatchResult> {
    let rules = get_default_rules();
    
    // Collect all text files first
    let mut files_to_scan = Vec::new();
    if target.is_file() {
        files_to_scan.push(target.to_path_buf());
    } else if target.is_dir() {
        for entry in WalkDir::new(target).into_iter().filter_map(Result::ok) {
            let path = entry.path();
            if path.is_file() {
                if let Some(ext) = path.extension().and_then(|s| s.to_str()) {
                    if ["py", "dart", "rs", "js", "ts", "json", "yaml"].contains(&ext) {
                        files_to_scan.push(path.to_path_buf());
                    }
                }
            }
        }
    }

    // Process files in parallel
    files_to_scan.par_iter().flat_map(|path| {
        let mut results = Vec::new();
        if let Ok(content) = std::fs::read_to_string(path) {
            for rule in &rules {
                for cap in rule.pattern.captures_iter(&content) {
                    if let Some(m) = cap.get(0) {
                        let match_start = m.start();
                        let matched_text = m.as_str().to_string();
                        
                        // Calculate lines
                        let before_match = &content[..match_start];
                        let start_line = before_match.lines().count() + 1;
                        let line_count = matched_text.lines().count();
                        let end_line = if line_count > 0 { start_line + line_count - 1 } else { start_line };
                        
                        results.push(MatchResult {
                            rule_id: rule.rule_id.to_string(),
                            filepath: path.to_string_lossy().into_owned(),
                            start_line,
                            end_line,
                            matched_text: matched_text.trim().to_string(),
                            why_it_matched: rule.description.to_string(),
                            severity: rule.severity.to_string(),
                            suggested_next_action: rule.suggested_action.to_string(),
                        });
                    }
                }
            }
        }
        results
    }).collect()
}
