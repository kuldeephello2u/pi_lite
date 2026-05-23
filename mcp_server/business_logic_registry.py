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
                "files": c.get("files") or [],
                "routes": c.get("routes") or [],
                "schemas": c.get("schemas") or [],
                "invariants": c.get("invariants") or [],
                "required_checks": c.get("required_checks") or [],
                "failure_modes": c.get("failure_modes") or [],
                "related_concepts": c.get("related_concepts") or [],
            }
            
            # Ensure lists are lists
            for field in ["files", "routes", "schemas", "invariants", "required_checks", "failure_modes", "related_concepts"]:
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

    def get_git_changed_files(self) -> List[str]:
        try:
            res = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=self.workspace,
                capture_output=True,
                text=True,
                check=True
            )
            files = []
            for line in res.stdout.splitlines():
                if len(line) > 3:
                    # e.g., " M backend/main.py" -> "backend/main.py"
                    files.append(line[3:].strip())
            return files
        except Exception:
            return []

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

    def scan_business_logic(self) -> Dict[str, Any]:
        warnings = []
        
        # Only perform scans and issue warnings if we have concepts loaded
        if not self.concepts:
            return {
                "version": self.version,
                "project": self.project,
                "concepts": [],
                "warnings": []
            }
            
        openapi_routes = self.get_openapi_routes()
        changed_files = self.get_git_changed_files()
        
        mapped_files_all = set()
        
        for concept in self.concepts:
            title = concept["title"]
            
            # 1. Warning: mapped file missing
            for f in concept["files"]:
                f_abs = os.path.join(self.workspace, f)
                if not os.path.exists(f_abs):
                    warnings.append(f"mapped file missing: '{f}' in concept '{title}'")
                else:
                    mapped_files_all.add(f.replace("\\", "/").strip("/"))
            
            # 2. Warning: mapped route missing from OpenAPI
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
                        warnings.append(f"mapped route missing from OpenAPI: '{r}' in concept '{title}'")
            
            # 3. Warning: required check command/path missing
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
                    warnings.append(f"required check command/path missing: '{check}' in concept '{title}'")
                    
        # 4. Warning: changed critical file not mapped to any concept
        for cf in changed_files:
            if is_critical_file(cf):
                cf_norm = cf.replace("\\", "/").strip("/")
                # Check ifcf_norm matches or is a prefix/suffix of any mapped file in any concept
                mapped = False
                for mf in mapped_files_all:
                    if cf_norm == mf or cf_norm.endswith("/" + mf) or mf.endswith("/" + cf_norm):
                        mapped = True
                        break
                if not mapped:
                    warnings.append(f"changed critical file not mapped to any concept: '{cf}'")
                    
        return {
            "version": self.version,
            "project": self.project,
            "concepts": self.concepts,
            "warnings": warnings
        }
