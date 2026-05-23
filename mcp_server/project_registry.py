import os
import json
import subprocess
from pathlib import Path

class ProjectRegistry:
    def __init__(self, workspace_root: Path | None = None):
        # Determine the initial workspace root path
        env_root = os.environ.get("PI_LITE_ROOT")
        if env_root:
            self.workspace_root = Path(env_root).resolve()
        else:
            self.workspace_root = Path(workspace_root or Path.cwd()).resolve()
            
        self.project_name = "Pi-Lite Project"
        self.primary_repo = None
        self.repos = {}
        self.is_multi_repo = False
        self._load_config()

    def _load_config(self):
        # 1. Search for project config
        config_path = self._find_config_file()
        if not config_path:
            # Fallback to single-repo mode
            self._setup_single_repo()
            return

        # 2. Parse config file
        try:
            content = config_path.read_text(encoding="utf-8")
            if config_path.suffix in (".yaml", ".yml"):
                try:
                    import yaml
                    data = yaml.safe_load(content)
                except ImportError:
                    # Basic manual YAML parsing fallback
                    data = self._manual_yaml_parse(content)
            else:
                data = json.loads(content)
            
            project_data = data.get("project", {})
            self.project_name = project_data.get("name", "Pi-Lite Project")
            self.primary_repo = project_data.get("primary_repo")
            
            repos_conf = project_data.get("repos", {})
            config_dir = config_path.parent
            
            for r_id, r_info in repos_conf.items():
                r_path = r_info.get("path")
                if not r_path:
                    continue
                # Resolve relative paths relative to config file directory
                resolved_path = Path(r_path)
                if not resolved_path.is_absolute():
                    resolved_path = (config_dir / resolved_path).resolve()
                
                # We validate path existence to avoid scanning missing folders
                if resolved_path.exists():
                    self.repos[r_id] = {
                        "id": r_id,
                        "path": resolved_path,
                        "role": r_info.get("role", "unknown"),
                        "name": r_id
                    }
            
            if self.repos:
                self.is_multi_repo = True
                # If primary repo is missing or invalid, pick the first one
                if not self.primary_repo or self.primary_repo not in self.repos:
                    self.primary_repo = list(self.repos.keys())[0]
            else:
                self._setup_single_repo()
        except Exception:
            self._setup_single_repo()

    def _find_config_file(self):
        # A. Check PI_LITE_PROJECT_CONFIG env
        env_val = os.environ.get("PI_LITE_PROJECT_CONFIG")
        if env_val:
            p = Path(env_val).resolve()
            if p.is_file():
                return p
            elif p.is_dir():
                for name in (".pi_lite_project.yaml", ".pi_lite_project.yml", "metadata.json"):
                    if (p / name).is_file():
                        return p / name
        
        # B. Check workspace root and parents
        check_dirs = [self.workspace_root] + list(self.workspace_root.parents)
        for d in check_dirs:
            for name in (".pi_lite_project.yaml", ".pi_lite_project.yml", "metadata.json"):
                if (d / name).is_file():
                    return d / name
        return None

    def _setup_single_repo(self):
        # Default single-repo setup mirroring workspace root
        repo_id = self.workspace_root.name or "active-repo"
        self.repos[repo_id] = {
            "id": repo_id,
            "path": self.workspace_root,
            "role": "application",
            "name": repo_id
        }
        self.primary_repo = repo_id
        self.project_name = repo_id
        self.is_multi_repo = False

    def _manual_yaml_parse(self, content: str) -> dict:
        # Extremely basic manual parser in case PyYAML is not present
        # Supports simple nested structures matching the schema
        res = {"project": {"repos": {}}}
        curr_repo = None
        for line in content.splitlines():
            line_strip = line.strip()
            if not line_strip or line_strip.startswith("#"):
                continue
            if line_strip.startswith("project:"):
                continue
            if line_strip.startswith("name:"):
                res["project"]["name"] = line_strip.split(":", 1)[1].strip()
            elif line_strip.startswith("primary_repo:"):
                res["project"]["primary_repo"] = line_strip.split(":", 1)[1].strip()
            elif line_strip.startswith("repos:"):
                continue
            elif line_strip.endswith(":"):
                # Potential repo name, check indent
                if line.startswith("    ") or line.startswith("\t"):
                    curr_repo = line_strip[:-1].strip()
                    res["project"]["repos"][curr_repo] = {}
            elif ":" in line_strip:
                k, v = [x.strip() for x in line_strip.split(":", 1)]
                if curr_repo and (line.startswith("      ") or line.startswith("    \t")):
                    # Strip quotes if present
                    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                        v = v[1:-1]
                    res["project"]["repos"][curr_repo][k] = v
        return res

    def get_git_info(self, repo_path: Path) -> dict:
        info = {"branch": "unknown", "sha": "unknown", "dirty": False}
        if not (repo_path / ".git").exists():
            return info
        try:
            # Get branch
            proc_b = subprocess.run(
                ["git", "-C", str(repo_path), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=2
            )
            if proc_b.returncode == 0:
                info["branch"] = proc_b.stdout.strip()
            
            # Get SHA
            proc_s = subprocess.run(
                ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
                capture_output=True, text=True, timeout=2
            )
            if proc_s.returncode == 0:
                info["sha"] = proc_s.stdout.strip()[:8]
                
            # Get Dirty Status
            proc_d = subprocess.run(
                ["git", "-C", str(repo_path), "status", "--porcelain"],
                capture_output=True, text=True, timeout=2
            )
            if proc_d.returncode == 0:
                info["dirty"] = len(proc_d.stdout.strip()) > 0
        except Exception:
            pass
        return info

    def get_project_summary(self, active_repo_id: str | None = None) -> dict:
        summary = {
            "project_name": self.project_name,
            "primary_repo": self.primary_repo,
            "is_multi_repo": self.is_multi_repo,
            "repos": []
        }
        for r_id, r_info in self.repos.items():
            git_info = self.get_git_info(r_info["path"])
            summary["repos"].append({
                "id": r_id,
                "name": r_info["name"],
                "path": str(r_info["path"]),
                "role": r_info["role"],
                "branch": git_info["branch"],
                "sha": git_info["sha"],
                "dirty": git_info["dirty"],
                "is_active": (r_id == active_repo_id) or (active_repo_id is None and r_id == self.primary_repo)
            })
        return summary
