import os
import yaml
import logging
import json
import subprocess
from pathlib import Path
from typing import Dict, Any, List, Set, Tuple

logger = logging.getLogger("pi_lite.business_logic_registry")

def root_dir() -> str:
    return os.environ.get("PI_LITE_ROOT", os.getcwd())

def is_critical_file(path: str) -> bool:
    # Normalize to forward slash
    path = path.replace("\\", "/").lower()
    
    # Exclude tests, scripts, docs, configs, hidden files/dirs, etc.
    if any(p in path for p in ["/test/", "/tests/", "test_", "_test", "/scripts/", "/docs/", "/.pi_lite/", "/.github/", "/.agents/"]):
        return False
        
    # Check extensions
    ext = os.path.splitext(path)[1]
    return ext in [".py", ".rs", ".dart", ".go", ".js", ".ts", ".java", ".cpp", ".h", ".cs"]

def parse_route_string(r_str: str) -> Tuple[str | None, str]:
    r_str = r_str.strip()
    parts = r_str.split(None, 1)
    if len(parts) == 2:
        method = parts[0].upper()
        path = parts[1]
        if method in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
            return method, path
    return None, r_str

class BusinessLogicRegistry:
    def __init__(self, workspace: str | None = None):
        self.workspace = workspace or root_dir()
        self.version = "unknown"
        self.project = "unknown"
        self.concepts: List[Dict[str, Any]] = []
        self._load_registry()

    def _load_registry(self):
        # Look for YAML configuration files
        paths_to_try = [
            os.path.join(self.workspace, ".pi_lite", "business_logic.yaml"),
            os.path.join(self.workspace, ".agents", "BUSINESS_LOGIC.yaml")
        ]
        
        loaded_concepts = []
        for path in paths_to_try:
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                if not data:
                    continue
                
                # Retrieve top-level version/project if not already set
                if self.version == "unknown" and "version" in data:
                    self.version = str(data["version"])
                if self.project == "unknown" and "project" in data:
                    self.project = str(data["project"])
                
                concepts_data = data.get("concepts")
                if isinstance(concepts_data, list):
                    for c in concepts_data:
                        if isinstance(c, dict):
                            loaded_concepts.append(c)
                elif isinstance(concepts_data, dict):
                    for key, c in concepts_data.items():
                        if isinstance(c, dict):
                            if "title" not in c:
                                c["title"] = key
                            loaded_concepts.append(c)
            except Exception as e:
                logger.warning(f"Failed to load business logic registry from {path}: {e}")

        # Standardize loaded concepts
        seen_titles = set()
        for c in loaded_concepts:
            title = c.get("title") or "Untitled Concept"
            if title in seen_titles:
                continue
            seen_titles.add(title)
            
            concept = {
                "title": title,
                "status": c.get("status") or "unknown",
                "risk": c.get("risk") or "low",
                "description": c.get("description") or "",
                "owner": c.get("owner") or "unknown",
                "maturity": c.get("maturity") or "unknown",
                "last_reviewed": c.get("last_reviewed") or "unknown",
                "telemetry_required": bool(c.get("telemetry_required")) if "telemetry_required" in c else False,
                "concept_tags": c.get("concept_tags") or [],
                "files": c.get("files") or [],
                "routes": c.get("routes") or [],
                "schemas": c.get("schemas") or [],
                "invariants": c.get("invariants") or [],
                "required_checks": c.get("required_checks") or [],
                "failure_modes": c.get("failure_modes") or [],
                "related_concepts": c.get("related_concepts") or [],
            }
            
            # Ensure lists are lists
            for field in ["files", "routes", "schemas", "invariants", "required_checks", "failure_modes", "related_concepts", "concept_tags"]:
                val = concept[field]
                if not isinstance(val, list):
                    concept[field] = [val] if val is not None else []
                    
            self.concepts.append(concept)

    def get_affected_concepts(self, file_path: str) -> List[Dict[str, Any]]:
        if not file_path:
            return []
        
        # Normalize inspected file_path relative to workspace
        if os.path.isabs(file_path):
            try:
                rel_path = os.path.relpath(file_path, self.workspace)
            except ValueError:
                rel_path = file_path
        else:
            rel_path = file_path
            
        rel_path = rel_path.replace("\\", "/").strip("/")
        
        affected = []
        for concept in self.concepts:
            matched = False
            for f in concept["files"]:
                f_norm = f.replace("\\", "/").strip("/")
                # Direct match, or inspected file ends with mapped file, or vice versa
                if rel_path == f_norm or rel_path.endswith("/" + f_norm) or f_norm.endswith("/" + rel_path):
                    matched = True
                    break
            if matched:
                affected.append(concept)
        return affected

    def get_affected_concepts_for_symbol_impact(self, impact_res: Dict[str, Any]) -> List[Dict[str, Any]]:
        affected_set = {}
        
        # 1. Check current symbol's file_path if available
        if isinstance(impact_res, dict):
            file_path = impact_res.get("file_path")
            if file_path:
                for c in self.get_affected_concepts(file_path):
                    affected_set[c["title"]] = c
            
            # 2. Check all impacted nodes
            nodes = impact_res.get("impacted_nodes") or impact_res.get("nodes") or impact_res.get("impact_nodes") or []
            if isinstance(nodes, list):
                for node in nodes:
                    if isinstance(node, dict):
                        f_path = node.get("file_path")
                        if f_path:
                            for c in self.get_affected_concepts(f_path):
                                affected_set[c["title"]] = c
                                
        return list(affected_set.values())

    def get_git_status_classification(self) -> Dict[str, List[str]]:
        """Classify git changed files into staged, unstaged, untracked, and all."""
        staged = []
        unstaged = []
        untracked = []
        all_changed = []
        try:
            res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=self.workspace,
                capture_output=True,
                text=True,
                check=True
            )
            for line in res.stdout.splitlines():
                if len(line) > 3:
                    prefix = line[:2]
                    file_path = line[3:].strip()
                    all_changed.append(file_path)
                    
                    if prefix == "??":
                        untracked.append(file_path)
                        unstaged.append(file_path)
                    else:
                        idx_status = line[0]
                        wt_status = line[1]
                        
                        if idx_status != " " and idx_status != "?":
                            staged.append(file_path)
                        if wt_status != " " and wt_status != "?":
                            unstaged.append(file_path)
        except Exception as e:
            logger.error(f"Error executing git status: {e}")
            
        return {
            "all": all_changed,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked
        }

    def get_unpushed_committed_files(self) -> List[str]:
        """Fetch files changed in local commits ahead of the dynamic upstream branch."""
        try:
            # 1. First try: get dynamic upstream branch name using rev-parse @{u}
            upstream_res = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
                cwd=self.workspace,
                capture_output=True,
                text=True
            )
            upstream = None
            if upstream_res.returncode == 0:
                upstream = upstream_res.stdout.strip()
                
            if not upstream:
                # 2. Fallback: Check if origin/main exists
                check_ref = subprocess.run(
                    ["git", "rev-parse", "--verify", "origin/main"],
                    cwd=self.workspace,
                    capture_output=True,
                    text=True
                )
                if check_ref.returncode == 0:
                    upstream = "origin/main"
                    
            if not upstream:
                return []
                
            # 3. Perform diff using the determined upstream
            res = subprocess.run(
                ["git", "diff", "--name-only", f"{upstream}..HEAD"],
                cwd=self.workspace,
                capture_output=True,
                text=True,
                check=True
            )
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
        except Exception:
            return []

    def get_git_changed_files(self) -> List[str]:
        return self.get_git_status_classification()["all"]

    def get_openapi_routes(self) -> Set[str]:
        routes = set()
        committed_path = None
        for p in ["backend/openapi.json", "docs/openapi.json"]:
            p_abs = os.path.join(self.workspace, p)
            if os.path.exists(p_abs):
                committed_path = p_abs
                break
        
        if committed_path:
            try:
                with open(committed_path, "r", encoding="utf-8") as f:
                    schema = json.load(f)
                paths = schema.get("paths", {})
                for path, path_item in paths.items():
                    for method in path_item.keys():
                        if method.upper() in ["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"]:
                            routes.add(f"{method.upper()} {path}")
            except Exception as e:
                logger.warning(f"Failed to load committed OpenAPI schema: {e}")
                
        return routes

    def get_codebase_critical_files(self) -> List[str]:
        critical_files = []
        for root, dirs, files in os.walk(self.workspace):
            # Prune directories to keep walk fast
            dirs[:] = [d for d in dirs if not d.startswith('.') and d not in ["node_modules", "build", "dist", "tests", "scripts", "docs", "venv", ".venv", "env", ".env", "temp", "tmp", "artifacts", "brain"]]
            for file in files:
                full_path = os.path.join(root, file)
                try:
                    rel_path = os.path.relpath(full_path, self.workspace)
                except ValueError:
                    rel_path = full_path
                # Normalize path to forward slashes
                rel_path_norm = rel_path.replace("\\", "/")
                if is_critical_file(rel_path_norm):
                    critical_files.append(rel_path_norm)
        return critical_files

    def scan_business_logic(self) -> Dict[str, Any]:
        warnings = []
        
        # Only perform scans and issue warnings if we have concepts loaded
        if not self.concepts:
            return {
                "version": self.version,
                "project": self.project,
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
                    "coverage": {
                        "percentage": 0.0,
                        "total_critical_files": 0,
                        "mapped_critical_files": 0,
                        "unmapped_critical_files": []
                    },
                    "drift": {
                        "missing_files_count": 0,
                        "missing_routes_count": 0,
                        "unmapped_changes_count": 0,
                        "drift_warnings": []
                    },
                    "stale_concepts": [],
                    "orphan_concepts": [],
                    "change_awareness": {
                        "changed_concepts": [],
                        "required_checks": [],
                        "telemetry": "missing"
                    },
                    "summary": {
                        "healthy_count": 0,
                        "drifting_count": 0,
                        "deprecated_count": 0
                    }
                }
            }
            
        import datetime
        
        allowed_owners = {"backend", "frontend", "shared", "telemetry", "agent", "platform"}
        allowed_maturities = {"experimental", "active", "stable", "deprecated", "archived"}
        
        openapi_routes = self.get_openapi_routes()
        
        # Load Git status classification and unpushed committed files
        git_status = self.get_git_status_classification()
        changed_files = git_status["all"]
        staged_files = git_status["staged"]
        unstaged_files = git_status["unstaged"]
        
        unpushed_committed = self.get_unpushed_committed_files()
        
        # Gather all codebase files
        critical_files = self.get_codebase_critical_files()
        mapped_files_in_codebase = set()
        
        stale_concepts = []
        orphan_concepts = []
        changed_concepts_titles = []
        required_checks = []
        telemetry_required_any_changed = False
        
        today = datetime.date.today()
        
        healthy_count = 0
        drifting_count = 0
        deprecated_count = 0
        
        drift_warnings = []
        governance_warnings = []
        
        mapped_files_all = set()
        
        # Populate mapped_files_all first so we can check unmapped files in concept iteration if needed
        for concept in self.concepts:
            for f in concept.get("files", []):
                mapped_files_all.add(f.replace("\\", "/").strip("/"))
        
        # Calculate unmapped critical changed files (porcelain changes)
        unmapped_changed_files = []
        for cf in changed_files:
            if is_critical_file(cf):
                cf_norm = cf.replace("\\", "/").strip("/")
                mapped = False
                for mf in mapped_files_all:
                    if cf_norm == mf or cf_norm.endswith("/" + mf) or mf.endswith("/" + cf_norm):
                        mapped = True
                        break
                if not mapped:
                    unmapped_changed_files.append(cf)
                    
        # Calculate unmapped committed changes (ahead of origin/main)
        unmapped_committed_files = []
        for cf in unpushed_committed:
            if is_critical_file(cf):
                cf_norm = cf.replace("\\", "/").strip("/")
                mapped = False
                for mf in mapped_files_all:
                    if cf_norm == mf or cf_norm.endswith("/" + mf) or mf.endswith("/" + cf_norm):
                        mapped = True
                        break
                if not mapped:
                    unmapped_committed_files.append(cf)
                    
        # Classify staged vs unstaged unmapped files
        unmapped_staged = [f for f in unmapped_changed_files if f in staged_files]
        
        # Determine structured drift state
        if not changed_files and not unpushed_committed:
            drift_state = {
                "state": "clean",
                "changed_files": [],
                "staged_files": [],
                "unstaged_files": [],
                "unmapped_changed_files": [],
                "severity": "info",
                "explanation": "No local changed files or unpushed committed drift."
            }
        elif unmapped_staged or unmapped_committed_files:
            drift_state = {
                "state": "drift",
                "changed_files": changed_files,
                "staged_files": staged_files,
                "unstaged_files": unstaged_files,
                "unmapped_changed_files": sorted(list(set(unmapped_staged + unmapped_committed_files))),
                "severity": "warning",
                "explanation": f"Unmapped staged or committed changes exist: {sorted(list(set(unmapped_staged + unmapped_committed_files)))}"
            }
        else:
            drift_state = {
                "state": "workspace_wip",
                "changed_files": changed_files,
                "staged_files": staged_files,
                "unstaged_files": unstaged_files,
                "unmapped_changed_files": sorted(unmapped_changed_files),
                "severity": "info",
                "explanation": "Local work-in-progress edits detected (drift warnings suppressed)."
            }
            
        total_missing_routes_count = 0
        
        # Iterate concepts to perform detailed governance and active mapping checks
        for concept in self.concepts:
            title = concept["title"]
            owner = concept["owner"]
            maturity = concept["maturity"]
            last_reviewed_str = concept["last_reviewed"]
            telemetry_required = concept["telemetry_required"]
            
            concept_has_drift = False
            concept_is_orphan = False
            concept_missing_files = []
            concept_missing_routes = []
            
            # 1. Owner validation
            if owner == "unknown" or owner not in allowed_owners:
                w_msg = f"ownership validation warning: owner '{owner}' is not allowed or is missing in concept '{title}'"
                warnings.append(w_msg)
                governance_warnings.append(w_msg)
                
            # 2. Maturity validation
            if maturity == "unknown" or maturity not in allowed_maturities:
                w_msg = f"governance warning: maturity '{maturity}' is not allowed or is missing in concept '{title}'"
                warnings.append(w_msg)
                governance_warnings.append(w_msg)
                
            # 3. Last Reviewed / Stale concepts check
            days_since_reviewed = 999
            if not last_reviewed_str or last_reviewed_str == "unknown":
                stale_concepts.append(title)
                w_msg = f"governance: concept '{title}' review is stale (last reviewed: unknown)"
                warnings.append(w_msg)
                governance_warnings.append(w_msg)
            else:
                try:
                    rev_date = datetime.datetime.strptime(last_reviewed_str, "%Y-%m-%d").date()
                    days_since_reviewed = (today - rev_date).days
                    if days_since_reviewed > 90:
                        stale_concepts.append(title)
                        w_msg = f"governance: concept '{title}' review is stale (last reviewed: {last_reviewed_str})"
                        warnings.append(w_msg)
                        governance_warnings.append(w_msg)
                except ValueError:
                    stale_concepts.append(title)
                    w_msg = f"governance: concept '{title}' review is stale (last reviewed: {last_reviewed_str})"
                    warnings.append(w_msg)
                    governance_warnings.append(w_msg)
            
            # 4. Mapped file missing check
            has_matching_files = False
            for f in concept["files"]:
                f_norm = f.replace("\\", "/").strip("/")
                f_abs = os.path.join(self.workspace, f)
                if not os.path.exists(f_abs):
                    concept_missing_files.append(f)
                    warnings.append(f"mapped file missing: '{f}' in concept '{title}'")
                else:
                    has_matching_files = True
                    # Match against codebase critical files
                    for cf in critical_files:
                        if cf == f_norm or cf.endswith("/" + f_norm) or f_norm.endswith("/" + cf):
                            mapped_files_in_codebase.add(cf)
            
            # 5. OpenAPI route check
            if openapi_routes:
                for r in concept["routes"]:
                    method, path = parse_route_string(r)
                    path_norm = "/" + path.strip("/")
                    
                    found = False
                    for opapi_route in openapi_routes:
                        omethod, opath = parse_route_string(opapi_route)
                        opath_norm = "/" + opath.strip("/")
                        if method:
                            if omethod == method and opath_norm == path_norm:
                                found = True
                                break
                        else:
                            if opath_norm == path_norm:
                                found = True
                                break
                    if not found:
                        concept_missing_routes.append(r)
                        total_missing_routes_count += 1
                        warnings.append(f"mapped route missing from OpenAPI: '{r}' in concept '{title}'")
            
            # 6. Required checks path check
            missing_checks = []
            for check in concept["required_checks"]:
                words = check.split()
                has_file_ref = False
                file_exists = False
                for word in words:
                    w = word.strip("'\"(),;")
                    if "/" in w or "\\" in w or any(w.endswith(ext) for ext in [".py", ".sh", ".js", ".ts", ".dart", ".go", ".rs"]):
                        has_file_ref = True
                        p_rel = os.path.join(self.workspace, w)
                        if os.path.exists(p_rel) or os.path.exists(w):
                            file_exists = True
                            
                if has_file_ref and not file_exists:
                     missing_checks.append(check)
                     warnings.append(f"required check command/path missing: '{check}' in concept '{title}'")
            
            # 7. Dead concept check
            if not has_matching_files and not concept["routes"] and not concept["schemas"]:
                orphan_concepts.append(title)
                concept_is_orphan = True
                warnings.append(f"dead concept detection: concept '{title}' is a candidate for archive (no matching files, telemetry, or tests)")
                drift_warnings.append(f"dead concept: concept '{title}' has no active files, routes, or schemas")
            
            # 8. Concept untouched but files changed (Drift)
            changed_mapped_files = []
            for f in concept["files"]:
                f_norm = f.replace("\\", "/").strip("/")
                for cf in changed_files:
                    cf_norm = cf.replace("\\", "/").strip("/")
                    if cf_norm == f_norm or cf_norm.endswith("/" + f_norm) or f_norm.endswith("/" + cf_norm):
                        changed_mapped_files.append(cf)
                        
            if changed_mapped_files:
                changed_concepts_titles.append(title)
                for chk in concept["required_checks"]:
                    if chk not in required_checks:
                        required_checks.append(chk)
                if telemetry_required:
                    telemetry_required_any_changed = True
                    
                # Classify staged/committed vs unstaged
                concept_staged = [cf for cf in changed_mapped_files if cf in staged_files]
                concept_committed = []
                for f in concept["files"]:
                    f_norm = f.replace("\\", "/").strip("/")
                    for ucf in unpushed_committed:
                        ucf_norm = ucf.replace("\\", "/").strip("/")
                        if ucf_norm == f_norm or ucf_norm.endswith("/" + f_norm) or f_norm.endswith("/" + ucf_norm):
                            concept_committed.append(ucf)
                            
                # Drift warning ONLY raised for staged or committed changes
                if days_since_reviewed > 14:
                    if concept_staged or concept_committed:
                        concept_has_drift = True
                        warnings.append(f"drift warning: concept '{title}' has {len(changed_mapped_files)} changed files but has not been reviewed in {days_since_reviewed} days. Suggestion: Review concept definition")
                        drift_warnings.append(f"untouched: concept '{title}' has changes but registry was untouched for {days_since_reviewed} days")
                    else:
                        # Workspace WIP changes - log to drift_warnings only (informational)
                        drift_warnings.append(f"workspace_wip: concept '{title}' has local unstaged changes but was untouched")
            
            # Calculate counts
            if maturity == "deprecated":
                deprecated_count += 1
            
            if concept_missing_files or concept_missing_routes or missing_checks or concept_has_drift:
                drifting_count += 1
            elif not concept_is_orphan and maturity != "deprecated":
                healthy_count += 1
                
        # 9. Staged or committed unmapped critical changes raise drift warnings
        # Unstaged unmapped changes do not raise severe warnings on scan (informational workspace_wip)
        for cf in unmapped_staged:
            warnings.append(f"changed critical file not mapped to any concept: '{cf}'")
        for cf in unmapped_committed_files:
            warnings.append(f"committed critical file not mapped to any concept: '{cf}'")
            
        unmapped_changed_count = len(unmapped_staged) + len(unmapped_committed_files)
        
        # Compute coverage score
        total_cf_count = len(critical_files)
        mapped_cf_count = len(mapped_files_in_codebase)
        coverage_pct = round((mapped_cf_count / total_cf_count * 100), 1) if total_cf_count > 0 else 0.0
        
        unmapped_critical_files = sorted(list(set(critical_files) - mapped_files_in_codebase))
        
        telemetry_status = "missing" if telemetry_required_any_changed else "not required"
        
        health_data = {
            "coverage": {
                "percentage": coverage_pct,
                "total_critical_files": total_cf_count,
                "mapped_critical_files": mapped_cf_count,
                "unmapped_critical_files": unmapped_critical_files
            },
            "drift": {
                "missing_files_count": sum(len(c.get("files", [])) for c in self.concepts if any(not os.path.exists(os.path.join(self.workspace, f)) for f in c.get("files", []))),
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
        
        return {
            "version": self.version,
            "project": self.project,
            "concepts": self.concepts,
            "warnings": warnings,
            "drift_state": drift_state,
            "health": health_data
        }
