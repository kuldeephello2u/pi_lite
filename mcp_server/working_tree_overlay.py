"""
Working-Tree Symbol Graph Overlay for Pi Lite (P2)

Maintains three distinguishable source layers:
1. Git HEAD baseline (committed)
2. Git index / staging overlay
3. Active working-tree overlay

Produces an effective development graph where the active working-tree source
takes precedence over stale committed index data.
"""

import ast
import logging
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Sequence

logger = logging.getLogger("pi_lite.working_tree_overlay")

# Standard directories and patterns excluded from symbol indexing
STANDARD_EXCLUDED_DIRS = {
    ".git",
    ".pi_lite",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "target",
    ".pytest_cache",
    "dist",
    "build",
    ".eggs",
}


@dataclass
class WorkingTreeFileState:
    """State and provenance of a single file across git layers."""
    rel_path: str
    abs_path: str
    index_code: str = " "
    worktree_code: str = " "
    orig_path: Optional[str] = None
    status: str = "COMMITTED"  # COMMITTED, STAGED, MODIFIED, STAGED_AND_MODIFIED, UNTRACKED, DELETED, RENAMED, IGNORED
    source_layer: str = "committed"  # committed, staged, working_tree
    is_deleted: bool = False
    is_python: bool = False


@dataclass
class ExtractedSymbol:
    """A symbol discovered in source code with layer provenance."""
    name: str
    qualified_name: str
    kind: str  # function, async_function, class, method
    line_number: int = 1
    source_layer: str = "working_tree"
    status: str = "COMMITTED"


class WorkingTreeOverlay:
    """
    Discovers, inspects, and produces effective symbol overlays for working-tree files.
    Ensures modified, untracked, and deleted files are properly reflected in impact analysis.
    """

    def __init__(self, repo_root: Path | str):
        self.repo_root = Path(repo_root).resolve()
        self._piignore_patterns: list[str] = self._load_piignore()

    def _load_piignore(self) -> list[str]:
        piignore_file = self.repo_root / ".piignore"
        patterns: list[str] = []
        if piignore_file.is_file():
            try:
                for line in piignore_file.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        patterns.append(line)
            except Exception as e:
                logger.warning(f"Error reading .piignore: {e}")
        return patterns

    def is_path_safe_and_eligible(self, path: Path | str) -> tuple[bool, str]:
        """
        Validates path safety and eligibility.
        Guarantees:
        - Must reside strictly inside repo_root (no symlink escapes).
        - Must not match standard exclusion directories.
        - Must not match .piignore rules.
        """
        try:
            target = Path(path)
            if not target.is_absolute():
                target = (self.repo_root / target)
            
            # Check symlink target safety
            resolved = target.resolve()
            try:
                resolved.relative_to(self.repo_root)
            except ValueError:
                return False, f"Symlink escape: path '{target}' resolves outside repository root '{self.repo_root}'"

            # Check standard excluded directories
            rel = resolved.relative_to(self.repo_root)
            for part in rel.parts:
                if part in STANDARD_EXCLUDED_DIRS or part.endswith(".egg-info"):
                    return False, f"Path component '{part}' is in excluded list"

            # Check .piignore patterns
            rel_str = str(rel).replace("\\", "/")
            for pat in self._piignore_patterns:
                pat_clean = pat.rstrip("/")
                if rel_str == pat_clean or rel_str.startswith(pat_clean + "/"):
                    return False, f"Path matched .piignore pattern '{pat}'"

            return True, "OK"
        except Exception as e:
            return False, f"Path validation error: {e}"

    def get_git_status_map(self) -> dict[str, WorkingTreeFileState]:
        """
        Runs machine-readable 'git status --porcelain=v1 -uall' to capture
        working tree, staged, and untracked file states without mutating git state.
        """
        status_map: dict[str, WorkingTreeFileState] = {}
        try:
            res = subprocess.run(
                ["git", "status", "--porcelain=v1", "-uall"],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if res.returncode != 0:
                logger.warning(f"git status exited with code {res.returncode}: {res.stderr}")
                return status_map

            for line in res.stdout.splitlines():
                if len(line) < 3:
                    continue
                index_code = line[0]
                worktree_code = line[1]
                path_part = line[3:].strip()

                orig_path = None
                if " -> " in path_part:
                    parts = path_part.split(" -> ")
                    orig_path = parts[0].strip().strip('"')
                    path_part = parts[1].strip().strip('"')
                else:
                    path_part = path_part.strip('"')

                rel_norm = path_part.replace("\\", "/")
                abs_path = str(self.repo_root / rel_norm)
                is_py = rel_norm.endswith(".py")

                # Classify status & source layer
                is_del = False
                if index_code == "D" or worktree_code == "D" or not os.path.exists(abs_path):
                    status = "DELETED"
                    source_layer = "working_tree"
                    is_del = True
                elif index_code == "?" and worktree_code == "?":
                    status = "UNTRACKED"
                    source_layer = "working_tree"
                elif index_code in ("M", "A", "R") and worktree_code == "M":
                    status = "STAGED_AND_MODIFIED"
                    source_layer = "working_tree"
                elif index_code in ("M", "A", "R") and worktree_code == " ":
                    status = "STAGED"
                    source_layer = "staged"
                elif index_code == " " and worktree_code == "M":
                    status = "MODIFIED"
                    source_layer = "working_tree"
                elif orig_path:
                    status = "RENAMED"
                    source_layer = "working_tree"
                else:
                    status = "MODIFIED"
                    source_layer = "working_tree"

                status_map[rel_norm] = WorkingTreeFileState(
                    rel_path=rel_norm,
                    abs_path=abs_path,
                    index_code=index_code,
                    worktree_code=worktree_code,
                    orig_path=orig_path,
                    status=status,
                    source_layer=source_layer,
                    is_deleted=is_del,
                    is_python=is_py,
                )
        except Exception as e:
            logger.warning(f"Error collecting git status in {self.repo_root}: {e}")

        return status_map

    def parse_python_file(self, abs_path: str, rel_path: str, status: str, layer: str) -> dict[str, Any]:
        """
        Parses an active Python file from disk to extract symbols and outgoing calls.
        Fails closed with parse_error details if syntax is invalid.
        """
        if not os.path.isfile(abs_path):
            return {
                "symbols": [],
                "outgoing_calls": [],
                "parse_error": f"File not found on disk: {abs_path}",
                "is_valid": False,
            }

        try:
            with open(abs_path, "r", encoding="utf-8") as f:
                code = f.read()
            tree = ast.parse(code, filename=abs_path)
        except SyntaxError as se:
            logger.warning(f"Syntax error parsing {abs_path}: {se}")
            return {
                "symbols": [],
                "outgoing_calls": [],
                "parse_error": f"SyntaxError at line {se.lineno}: {se.msg}",
                "is_valid": False,
            }
        except Exception as e:
            logger.warning(f"Error reading/parsing {abs_path}: {e}")
            return {
                "symbols": [],
                "outgoing_calls": [],
                "parse_error": str(e),
                "is_valid": False,
            }

        # Module qualified prefix (e.g. catalog/domain_lite/drift.py -> catalog.domain_lite.drift)
        mod_prefix = rel_path
        if mod_prefix.endswith(".py"):
            mod_prefix = mod_prefix[:-3]
        mod_prefix = mod_prefix.replace("/", ".").replace("\\", ".")

        discovered_symbols: list[dict[str, Any]] = []
        outgoing_calls: list[str] = []

        for node in ast.iter_child_nodes(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sym_name = node.name
                qname = f"{mod_prefix}.{sym_name}"
                discovered_symbols.append({
                    "name": sym_name,
                    "qualified_name": qname,
                    "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                    "line": node.lineno,
                    "source_layer": layer,
                    "status": status,
                })
            elif isinstance(node, ast.ClassDef):
                cls_name = node.name
                qname = f"{mod_prefix}.{cls_name}"
                discovered_symbols.append({
                    "name": cls_name,
                    "qualified_name": qname,
                    "kind": "class",
                    "line": node.lineno,
                    "source_layer": layer,
                    "status": status,
                })
                # Methods within class
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        method_name = child.name
                        method_qname = f"{qname}.{method_name}"
                        discovered_symbols.append({
                            "name": f"{cls_name}.{method_name}",
                            "qualified_name": method_qname,
                            "kind": "method",
                            "line": child.lineno,
                            "source_layer": layer,
                            "status": status,
                        })

        # Discover outgoing calls
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_name = None
                if isinstance(node.func, ast.Name):
                    call_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    call_name = node.func.attr
                if call_name and call_name not in outgoing_calls:
                    outgoing_calls.append(call_name)

        return {
            "symbols": discovered_symbols,
            "outgoing_calls": outgoing_calls,
            "parse_error": None,
            "is_valid": True,
        }

    def get_effective_file_analysis(
        self,
        raw_path: str,
        cbm_symbols: Optional[list[str]] = None,
        cbm_calls: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Combines committed CBM symbols with the working-tree overlay.
        Active working-tree changes take precedence over stale committed symbols.
        """
        # Normalize relative path to repo root
        rel_path = raw_path
        if os.path.isabs(rel_path):
            try:
                rel_path = str(Path(rel_path).resolve().relative_to(self.repo_root))
            except ValueError:
                # Path is outside repo root
                return {
                    "rel_path": raw_path,
                    "symbols": [],
                    "outgoing_calls": [],
                    "status": "EXCLUDED",
                    "source_layer": "none",
                    "error": f"Path '{raw_path}' is outside repository root '{self.repo_root}'",
                    "is_deleted": False,
                }
        rel_path = rel_path.replace("\\", "/").lstrip("./")
        abs_path = str(self.repo_root / rel_path)

        # Check path eligibility (exclusions, symlinks)
        safe, reason = self.is_path_safe_and_eligible(abs_path)
        if not safe:
            return {
                "rel_path": rel_path,
                "symbols": [],
                "outgoing_calls": [],
                "status": "IGNORED",
                "source_layer": "none",
                "error": reason,
                "is_deleted": False,
            }

        # Check git status for working tree state
        status_map = self.get_git_status_map()
        file_state = status_map.get(rel_path)

        # Check if deleted on disk or in git status
        if (file_state and file_state.is_deleted) or (not os.path.exists(abs_path)):
            # Deleted file: remove obsolete symbols from effective graph
            return {
                "rel_path": rel_path,
                "symbols": [],
                "outgoing_calls": [],
                "status": "DELETED",
                "source_layer": "working_tree",
                "is_deleted": True,
                "error": None,
            }

        # If file is untracked, modified, or staged, parse active disk AST
        if file_state is not None:
            # Working tree takes precedence
            parsed = self.parse_python_file(
                abs_path=abs_path,
                rel_path=rel_path,
                status=file_state.status,
                layer=file_state.source_layer,
            )
            return {
                "rel_path": rel_path,
                "symbols": parsed["symbols"],
                "outgoing_calls": parsed["outgoing_calls"],
                "status": file_state.status,
                "source_layer": file_state.source_layer,
                "is_deleted": False,
                "parse_error": parsed["parse_error"],
            }

        # Clean committed file: use CBM symbols if present, else fallback to AST
        if cbm_symbols:
            mod_prefix = rel_path[:-3].replace("/", ".").replace("\\", ".") if rel_path.endswith(".py") else rel_path
            comm_syms = [
                {
                    "name": s.split(".")[-1] if "." in s else s,
                    "qualified_name": s if "." in s else f"{mod_prefix}.{s}",
                    "kind": "symbol",
                    "line": 1,
                    "source_layer": "committed",
                    "status": "COMMITTED",
                }
                for s in cbm_symbols
            ]
            return {
                "rel_path": rel_path,
                "symbols": comm_syms,
                "outgoing_calls": cbm_calls or [],
                "status": "COMMITTED",
                "source_layer": "committed",
                "is_deleted": False,
                "error": None,
            }

        # Clean committed file with no CBM symbols (e.g. unindexed repo): parse disk
        parsed = self.parse_python_file(
            abs_path=abs_path,
            rel_path=rel_path,
            status="COMMITTED",
            layer="committed",
        )
        return {
            "rel_path": rel_path,
            "symbols": parsed["symbols"],
            "outgoing_calls": parsed["outgoing_calls"],
            "status": "COMMITTED",
            "source_layer": "committed",
            "is_deleted": False,
            "parse_error": parsed["parse_error"],
        }

