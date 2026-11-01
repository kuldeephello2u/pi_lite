use std::path::{Path, PathBuf};
use std::process::Command;
use std::collections::{HashSet, HashMap};
use serde::{Deserialize, Serialize};
use serde_json::json;
use chrono::{NaiveDate, Utc};

fn is_critical_file(path_str: &str) -> bool {
    let lower = path_str.to_lowercase();
    let exclusions = ["/test/", "/tests/", "test_", "_test", "/scripts/", "/docs/", "/.pi_lite/", "/.github/", "/.agents/"];
    if exclusions.iter().any(|&e| lower.contains(e)) {
        return false;
    }
    let valid_exts = [".py", ".rs", ".dart", ".go", ".js", ".ts", ".java", ".cpp", ".h", ".cs"];
    valid_exts.iter().any(|&ext| lower.ends_with(ext))
}

fn get_git_status_classification(workspace: &Path) -> (Vec<String>, Vec<String>, Vec<String>, Vec<String>) {
    let mut all = Vec::new();
    let mut staged = Vec::new();
    let mut unstaged = Vec::new();
    let mut untracked = Vec::new();

    if let Ok(output) = Command::new("git").args(&["status", "--porcelain"]).current_dir(workspace).output() {
        if let Ok(text) = String::from_utf8(output.stdout) {
            for line in text.lines() {
                if line.len() > 3 {
                    let prefix = &line[0..2];
                    let file_path = line[3..].trim().to_string();
                    all.push(file_path.clone());

                    if prefix == "??" {
                        untracked.push(file_path.clone());
                        unstaged.push(file_path);
                    } else {
                        let idx_status = prefix.chars().nth(0).unwrap();
                        let wt_status = prefix.chars().nth(1).unwrap();

                        if idx_status != ' ' && idx_status != '?' {
                            staged.push(file_path.clone());
                        }
                        if wt_status != ' ' && wt_status != '?' {
                            unstaged.push(file_path);
                        }
                    }
                }
            }
        }
    }
    (all, staged, unstaged, untracked)
}

fn get_unpushed_committed_files(workspace: &Path) -> Vec<String> {
    let mut upstream = None;
    if let Ok(out) = Command::new("git").args(&["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"]).current_dir(workspace).output() {
        if out.status.success() {
            if let Ok(text) = String::from_utf8(out.stdout) {
                let trimmed = text.trim().to_string();
                if !trimmed.is_empty() {
                    upstream = Some(trimmed);
                }
            }
        }
    }

    if upstream.is_none() {
        if let Ok(out) = Command::new("git").args(&["rev-parse", "--verify", "origin/main"]).current_dir(workspace).output() {
            if out.status.success() {
                upstream = Some("origin/main".to_string());
            }
        }
    }

    if let Some(up) = upstream {
        let diff_arg = format!("{}..HEAD", up);
        if let Ok(out) = Command::new("git").args(&["diff", "--name-only", &diff_arg]).current_dir(workspace).output() {
            if let Ok(text) = String::from_utf8(out.stdout) {
                return text.lines().map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect();
            }
        }
    }
    Vec::new()
}

fn get_openapi_routes(workspace: &Path) -> HashSet<String> {
    let mut routes = HashSet::new();
    let paths = ["backend/openapi.json", "docs/openapi.json"];
    for p in paths {
        let full = workspace.join(p);
        if full.exists() {
            if let Ok(content) = std::fs::read_to_string(&full) {
                if let Ok(json) = serde_json::from_str::<serde_json::Value>(&content) {
                    if let Some(paths_obj) = json.get("paths").and_then(|p| p.as_object()) {
                        for (path, path_item) in paths_obj {
                            if let Some(methods_obj) = path_item.as_object() {
                                for method in methods_obj.keys() {
                                    let m = method.to_uppercase();
                                    if ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"].contains(&m.as_str()) {
                                        routes.insert(format!("{} {}", m, path));
                                    }
                                }
                            }
                        }
                    }
                }
            }
            break;
        }
    }
    routes
}

fn get_codebase_critical_files(workspace: &Path) -> Vec<String> {
    let mut critical = Vec::new();
    let walker = walkdir::WalkDir::new(workspace).into_iter().filter_entry(|e| {
        let name = e.file_name().to_string_lossy();
        !name.starts_with('.') && !["node_modules", "build", "dist", "tests", "scripts", "docs", "venv", "env", "temp", "tmp", "artifacts", "brain"].contains(&name.as_ref())
    });

    for entry in walker.filter_map(Result::ok) {
        if entry.file_type().is_file() {
            let path = entry.path();
            if let Ok(rel) = path.strip_prefix(workspace) {
                let rel_str = rel.to_string_lossy().replace("\\", "/");
                if is_critical_file(&rel_str) {
                    critical.push(rel_str);
                }
            }
        }
    }
    critical
}

pub fn scan_business_logic(workspace: &Path) -> serde_json::Value {
    let mut version = "unknown".to_string();
    let mut project = "unknown".to_string();
    let mut concepts = Vec::new();

    let paths_to_try = [
        workspace.join(".pi_lite").join("business_logic.yaml"),
        workspace.join(".agents").join("BUSINESS_LOGIC.yaml"),
    ];

    for path in paths_to_try {
        if path.exists() {
            if let Ok(content) = std::fs::read_to_string(&path) {
                if let Ok(data) = serde_yaml::from_str::<serde_json::Value>(&content) {
                    if let Some(v) = data.get("version").and_then(|v| v.as_str()) {
                        version = v.to_string();
                    }
                    if let Some(p) = data.get("project").and_then(|p| p.as_str()) {
                        project = p.to_string();
                    }
                    
                    if let Some(c_list) = data.get("concepts").and_then(|c| c.as_array()) {
                        for c in c_list {
                            if c.is_object() {
                                concepts.push(c.clone());
                            }
                        }
                    } else if let Some(c_map) = data.get("concepts").and_then(|c| c.as_object()) {
                        for (key, c) in c_map {
                            if let Some(c_obj) = c.as_object() {
                                let mut clone = c.clone();
                                if !c_obj.contains_key("title") {
                                    clone["title"] = json!(key);
                                }
                                concepts.push(clone);
                            }
                        }
                    }
                }
            }
        }
    }

    let mut standardized_concepts = Vec::new();
    let mut seen_titles = HashSet::new();

    for c in concepts {
        let title = c.get("title").and_then(|t| t.as_str()).unwrap_or("Untitled Concept").to_string();
        if seen_titles.contains(&title) { continue; }
        seen_titles.insert(title.clone());

        let extract_str_arr = |key: &str| -> Vec<String> {
            if let Some(val) = c.get(key) {
                if let Some(arr) = val.as_array() {
                    arr.iter().filter_map(|i| i.as_str().map(|s| s.to_string())).collect()
                } else if let Some(s) = val.as_str() {
                    vec![s.to_string()]
                } else {
                    vec![]
                }
            } else {
                vec![]
            }
        };

        standardized_concepts.push(json!({
            "title": title,
            "status": c.get("status").and_then(|t| t.as_str()).unwrap_or("unknown"),
            "risk": c.get("risk").and_then(|t| t.as_str()).unwrap_or("low"),
            "description": c.get("description").and_then(|t| t.as_str()).unwrap_or(""),
            "owner": c.get("owner").and_then(|t| t.as_str()).unwrap_or("unknown"),
            "maturity": c.get("maturity").and_then(|t| t.as_str()).unwrap_or("unknown"),
            "last_reviewed": c.get("last_reviewed").and_then(|t| t.as_str()).unwrap_or("unknown"),
            "telemetry_required": c.get("telemetry_required").and_then(|t| t.as_bool()).unwrap_or(false),
            "concept_tags": extract_str_arr("concept_tags"),
            "files": extract_str_arr("files"),
            "routes": extract_str_arr("routes"),
            "schemas": extract_str_arr("schemas"),
            "invariants": extract_str_arr("invariants"),
            "required_checks": extract_str_arr("required_checks"),
            "failure_modes": extract_str_arr("failure_modes"),
            "related_concepts": extract_str_arr("related_concepts")
        }));
    }

    if standardized_concepts.is_empty() {
        return json!({
            "version": version,
            "project": project,
            "concepts": [],
            "warnings": [],
            "drift_state": {
                "state": "clean",
                "changed_files": [],
                "staged_files": [],
                "unstaged_files": [],
                "unmapped_changed_files": [],
                "severity": "info",
                "explanation": "No local changed files or unpushed committed drift."
            },
            "health": {
                "coverage": { "percentage": 0.0, "total_critical_files": 0, "mapped_critical_files": 0, "unmapped_critical_files": [] },
                "drift": { "missing_files_count": 0, "missing_routes_count": 0, "unmapped_changes_count": 0, "drift_warnings": [] },
                "stale_concepts": [],
                "orphan_concepts": [],
                "change_awareness": { "changed_concepts": [], "required_checks": [], "telemetry": "missing" },
                "summary": { "healthy_count": 0, "drifting_count": 0, "deprecated_count": 0 }
            }
        });
    }

    let allowed_owners: HashSet<&str> = ["backend", "frontend", "shared", "telemetry", "agent", "platform"].iter().cloned().collect();
    let allowed_maturities: HashSet<&str> = ["experimental", "active", "stable", "deprecated", "archived"].iter().cloned().collect();

    let openapi_routes = get_openapi_routes(workspace);
    let (all_changed, staged_files, unstaged_files, _) = get_git_status_classification(workspace);
    let unpushed_committed = get_unpushed_committed_files(workspace);
    let critical_files = get_codebase_critical_files(workspace);

    let mut warnings = Vec::new();
    let mut governance_warnings = Vec::new();
    let mut drift_warnings = Vec::new();

    let mut mapped_files_all = HashSet::new();
    for c in &standardized_concepts {
        if let Some(files) = c.get("files").and_then(|f| f.as_array()) {
            for f in files {
                if let Some(s) = f.as_str() {
                    mapped_files_all.insert(s.replace("\\", "/").trim_start_matches('/').to_string());
                }
            }
        }
    }

    let is_mapped = |cf_norm: &str| -> bool {
        for mf in &mapped_files_all {
            if cf_norm == mf || cf_norm.ends_with(&format!("/{}", mf)) || mf.ends_with(&format!("/{}", cf_norm)) {
                return true;
            }
        }
        false
    };

    let mut unmapped_changed_files = Vec::new();
    for cf in &all_changed {
        if is_critical_file(cf) {
            let cf_norm = cf.replace("\\", "/").trim_start_matches('/').to_string();
            if !is_mapped(&cf_norm) { unmapped_changed_files.push(cf.clone()); }
        }
    }

    let mut unmapped_committed_files = Vec::new();
    for cf in &unpushed_committed {
        if is_critical_file(cf) {
            let cf_norm = cf.replace("\\", "/").trim_start_matches('/').to_string();
            if !is_mapped(&cf_norm) { unmapped_committed_files.push(cf.clone()); }
        }
    }

    let mut unmapped_staged = Vec::new();
    for f in &unmapped_changed_files {
        if staged_files.contains(f) { unmapped_staged.push(f.clone()); }
    }

    let drift_state_severity;
    let drift_state_state;
    let drift_state_explanation;
    let mut all_unmapped_changes = unmapped_staged.clone();
    all_unmapped_changes.extend(unmapped_committed_files.clone());
    all_unmapped_changes.sort();
    all_unmapped_changes.dedup();

    if all_changed.is_empty() && unpushed_committed.is_empty() {
        drift_state_state = "clean";
        drift_state_severity = "info";
        drift_state_explanation = "No local changed files or unpushed committed drift.".to_string();
    } else if !unmapped_staged.is_empty() || !unmapped_committed_files.is_empty() {
        drift_state_state = "drift";
        drift_state_severity = "warning";
        drift_state_explanation = format!("Unmapped staged or committed changes exist: {:?}", all_unmapped_changes);
    } else {
        drift_state_state = "workspace_wip";
        drift_state_severity = "info";
        drift_state_explanation = "Local work-in-progress edits detected (drift warnings suppressed).".to_string();
    }

    let today = Utc::now().naive_utc().date();
    
    let mut stale_concepts = Vec::new();
    let mut orphan_concepts = Vec::new();
    let mut changed_concepts_titles = Vec::new();
    let mut required_checks = Vec::new();
    let mut telemetry_required_any_changed = false;
    let mut total_missing_routes_count = 0;
    
    let mut healthy_count = 0;
    let mut drifting_count = 0;
    let mut deprecated_count = 0;

    let mut mapped_files_in_codebase = HashSet::new();

    for c in &standardized_concepts {
        let title = c.get("title").unwrap().as_str().unwrap();
        let owner = c.get("owner").unwrap().as_str().unwrap();
        let maturity = c.get("maturity").unwrap().as_str().unwrap();
        let last_reviewed_str = c.get("last_reviewed").unwrap().as_str().unwrap();
        let telemetry_required = c.get("telemetry_required").unwrap().as_bool().unwrap();

        let mut concept_missing_files = Vec::new();
        let mut concept_missing_routes = Vec::new();
        let mut has_matching_files = false;
        let mut concept_is_orphan = false;
        let mut concept_has_drift = false;

        if owner == "unknown" || !allowed_owners.contains(owner) {
            let msg = format!("ownership validation warning: owner '{}' is not allowed or is missing in concept '{}'", owner, title);
            warnings.push(msg.clone());
            governance_warnings.push(msg);
        }

        if maturity == "unknown" || !allowed_maturities.contains(maturity) {
            let msg = format!("governance warning: maturity '{}' is not allowed or is missing in concept '{}'", maturity, title);
            warnings.push(msg.clone());
            governance_warnings.push(msg);
        }

        let mut days_since_reviewed = 999;
        if last_reviewed_str == "unknown" {
            stale_concepts.push(title.to_string());
            let msg = format!("governance: concept '{}' review is stale (last reviewed: unknown)", title);
            warnings.push(msg.clone());
            governance_warnings.push(msg);
        } else if let Ok(rev_date) = NaiveDate::parse_from_str(last_reviewed_str, "%Y-%m-%d") {
            days_since_reviewed = (today - rev_date).num_days();
            if days_since_reviewed > 90 {
                stale_concepts.push(title.to_string());
                let msg = format!("governance: concept '{}' review is stale (last reviewed: {})", title, last_reviewed_str);
                warnings.push(msg.clone());
                governance_warnings.push(msg);
            }
        } else {
            stale_concepts.push(title.to_string());
            let msg = format!("governance: concept '{}' review is stale (last reviewed: {})", title, last_reviewed_str);
            warnings.push(msg.clone());
            governance_warnings.push(msg);
        }

        let c_files = c.get("files").unwrap().as_array().unwrap();
        for f in c_files {
            let f_str = f.as_str().unwrap();
            let f_norm = f_str.replace("\\", "/").trim_start_matches('/').to_string();
            let f_abs = workspace.join(f_str);
            if !f_abs.exists() {
                concept_missing_files.push(f_str.to_string());
                warnings.push(format!("mapped file missing: '{}' in concept '{}'", f_str, title));
            } else {
                has_matching_files = true;
                for cf in &critical_files {
                    if cf == &f_norm || cf.ends_with(&format!("/{}", f_norm)) || f_norm.ends_with(&format!("/{}", cf)) {
                        mapped_files_in_codebase.insert(cf.clone());
                    }
                }
            }
        }

        if !openapi_routes.is_empty() {
            let c_routes = c.get("routes").unwrap().as_array().unwrap();
            for r in c_routes {
                let r_str = r.as_str().unwrap();
                let parts: Vec<&str> = r_str.splitn(2, ' ').collect();
                let (method, path) = if parts.len() == 2 {
                    (Some(parts[0].to_uppercase()), parts[1].trim_start_matches('/'))
                } else {
                    (None, r_str.trim_start_matches('/'))
                };

                let mut found = false;
                for opapi_route in &openapi_routes {
                    let oparts: Vec<&str> = opapi_route.splitn(2, ' ').collect();
                    let (omethod, opath) = if oparts.len() == 2 {
                        (Some(oparts[0].to_uppercase()), oparts[1].trim_start_matches('/'))
                    } else {
                        (None, opapi_route.trim_start_matches('/'))
                    };

                    if let Some(m) = &method {
                        if Some(m.clone()) == omethod && path == opath {
                            found = true; break;
                        }
                    } else if path == opath {
                        found = true; break;
                    }
                }

                if !found {
                    concept_missing_routes.push(r_str.to_string());
                    total_missing_routes_count += 1;
                    warnings.push(format!("mapped route missing from OpenAPI: '{}' in concept '{}'", r_str, title));
                }
            }
        }

        let mut missing_checks = Vec::new();
        let c_checks = c.get("required_checks").unwrap().as_array().unwrap();
        for check in c_checks {
            let chk_str = check.as_str().unwrap();
            let mut has_file_ref = false;
            let mut file_exists = false;
            for word in chk_str.split_whitespace() {
                let w = word.trim_matches(|c| "'\"(),;".contains(c));
                let exts = [".py", ".sh", ".js", ".ts", ".dart", ".go", ".rs"];
                if w.contains('/') || w.contains('\\') || exts.iter().any(|&e| w.ends_with(e)) {
                    has_file_ref = true;
                    if workspace.join(w).exists() || Path::new(w).exists() {
                        file_exists = true;
                    }
                }
            }
            if has_file_ref && !file_exists {
                missing_checks.push(chk_str.to_string());
                warnings.push(format!("required check command/path missing: '{}' in concept '{}'", chk_str, title));
            }
        }

        let c_schemas = c.get("schemas").unwrap().as_array().unwrap();
        let c_routes_empty = c.get("routes").unwrap().as_array().unwrap().is_empty();
        if !has_matching_files && c_routes_empty && c_schemas.is_empty() {
            orphan_concepts.push(title.to_string());
            concept_is_orphan = true;
            warnings.push(format!("dead concept detection: concept '{}' is a candidate for archive (no matching files, telemetry, or tests)", title));
            drift_warnings.push(format!("dead concept: concept '{}' has no active files, routes, or schemas", title));
        }

        let mut changed_mapped_files = Vec::new();
        for f in c_files {
            let f_norm = f.as_str().unwrap().replace("\\", "/").trim_start_matches('/').to_string();
            for cf in &all_changed {
                let cf_norm = cf.replace("\\", "/").trim_start_matches('/').to_string();
                if cf_norm == f_norm || cf_norm.ends_with(&format!("/{}", f_norm)) || f_norm.ends_with(&format!("/{}", cf_norm)) {
                    changed_mapped_files.push(cf.clone());
                }
            }
        }

        if !changed_mapped_files.is_empty() {
            changed_concepts_titles.push(title.to_string());
            for chk in c_checks {
                let chk_str = chk.as_str().unwrap().to_string();
                if !required_checks.contains(&chk_str) {
                    required_checks.push(chk_str);
                }
            }
            if telemetry_required { telemetry_required_any_changed = true; }

            let mut concept_staged = Vec::new();
            for cf in &changed_mapped_files {
                if staged_files.contains(cf) { concept_staged.push(cf.clone()); }
            }

            let mut concept_committed = Vec::new();
            for f in c_files {
                let f_norm = f.as_str().unwrap().replace("\\", "/").trim_start_matches('/').to_string();
                for ucf in &unpushed_committed {
                    let ucf_norm = ucf.replace("\\", "/").trim_start_matches('/').to_string();
                    if ucf_norm == f_norm || ucf_norm.ends_with(&format!("/{}", f_norm)) || f_norm.ends_with(&format!("/{}", ucf_norm)) {
                        concept_committed.push(ucf.clone());
                    }
                }
            }

            if days_since_reviewed > 14 {
                if !concept_staged.is_empty() || !concept_committed.is_empty() {
                    concept_has_drift = true;
                    warnings.push(format!("drift warning: concept '{}' has {} changed files but has not been reviewed in {} days. Suggestion: Review concept definition", title, changed_mapped_files.len(), days_since_reviewed));
                    drift_warnings.push(format!("untouched: concept '{}' has changes but registry was untouched for {} days", title, days_since_reviewed));
                } else {
                    drift_warnings.push(format!("workspace_wip: concept '{}' has local unstaged changes but was untouched", title));
                }
            }
        }

        if maturity == "deprecated" { deprecated_count += 1; }

        if !concept_missing_files.is_empty() || !concept_missing_routes.is_empty() || !missing_checks.is_empty() || concept_has_drift {
            drifting_count += 1;
        } else if !concept_is_orphan && maturity != "deprecated" {
            healthy_count += 1;
        }
    }

    for cf in &unmapped_staged {
        warnings.push(format!("changed critical file not mapped to any concept: '{}'", cf));
    }
    for cf in &unmapped_committed_files {
        warnings.push(format!("committed critical file not mapped to any concept: '{}'", cf));
    }

    let unmapped_changed_count = unmapped_staged.len() + unmapped_committed_files.len();

    let total_cf_count = critical_files.len();
    let mapped_cf_count = mapped_files_in_codebase.len();
    let coverage_pct = if total_cf_count > 0 {
        (mapped_cf_count as f64 / total_cf_count as f64 * 100.0).round()
    } else { 0.0 };

    let mut unmapped_critical_files: Vec<String> = critical_files.into_iter().filter(|cf| !mapped_files_in_codebase.contains(cf)).collect();
    unmapped_critical_files.sort();

    let telemetry_status = if telemetry_required_any_changed { "missing" } else { "not required" };
    let missing_files_count: usize = standardized_concepts.iter().map(|c| {
        let files = c.get("files").unwrap().as_array().unwrap();
        files.iter().filter(|f| !workspace.join(f.as_str().unwrap()).exists()).count()
    }).sum();

    json!({
        "version": version,
        "project": project,
        "concepts": standardized_concepts,
        "warnings": warnings,
        "drift_state": {
            "state": drift_state_state,
            "changed_files": all_changed,
            "staged_files": staged_files,
            "unstaged_files": unstaged_files,
            "unmapped_changed_files": all_unmapped_changes,
            "severity": drift_state_severity,
            "explanation": drift_state_explanation
        },
        "health": {
            "coverage": {
                "percentage": coverage_pct,
                "total_critical_files": total_cf_count,
                "mapped_critical_files": mapped_cf_count,
                "unmapped_critical_files": unmapped_critical_files
            },
            "drift": {
                "missing_files_count": missing_files_count,
                "missing_routes_count": total_missing_routes_count,
                "unmapped_changes_count": unmapped_changed_count,
                "drift_warnings": drift_warnings
            },
            "stale_concepts": stale_concepts,
            "orphan_concepts": orphan_concepts,
            "change_awareness": {
                "changed_concepts": changed_concepts_titles,
                "required_checks": required_checks,
                "telemetry": telemetry_status
            },
            "summary": {
                "healthy_count": healthy_count,
                "drifting_count": drifting_count,
                "deprecated_count": deprecated_count
            }
        }
    })
}
