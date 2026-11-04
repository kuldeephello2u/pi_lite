"""
Working-Tree Symbol Graph Overlay for Pi Lite (P2 / Phase 9A)

Maintains three distinguishable source layers:
1. Git HEAD baseline (committed)
2. Git index / staging overlay
3. Active working-tree overlay

Produces an effective development graph where the active working-tree source
takes precedence over stale committed index data.

Phase 9A: Provides non-blocking, asynchronous Git status execution via
`asyncio.create_subprocess_exec` with bounded concurrency, explicit timeouts,
and zero event-loop blockage, while strictly preserving overlay semantics.
"""

import ast
import asyncio
import logging
import os
import subprocess
import time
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

_DEFAULT_GIT_CONCURRENCY = 4
_GLOBAL_GIT_SEMAPHORE = asyncio.Semaphore(_DEFAULT_GIT_CONCURRENCY)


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

    def __init__(
        self,
        repo_root: Path | str,
        git_semaphore: Optional[asyncio.Semaphore] = None,
    ):
        self.repo_root = Path(repo_root).resolve()
        self._piignore_patterns: list[str] = self._load_piignore()
        self.git_semaphore = git_semaphore or _GLOBAL_GIT_SEMAPHORE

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

    def _parse_git_status_output(self, stdout: str) -> dict[str, WorkingTreeFileState]:
        """
        Pure parser mapping machine-readable 'git status --porcelain=v1 -uall'
        lines to WorkingTreeFileState records.
        """
        status_map: dict[str, WorkingTreeFileState] = {}
        for line in stdout.splitlines():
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
        return status_map

    def get_git_status_map(self, timeout: float = 10.0) -> dict[str, WorkingTreeFileState]:
        """
        Synchronously runs 'git status --porcelain=v1 -uall'.
        Retained for backward compatibility and synchronous callers.
        """
        try:
            res = subprocess.run(
                ["git", "status", "--porcelain=v1", "-uall"],
                cwd=str(self.repo_root),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if res.returncode != 0:
                logger.warning(f"git status exited with code {res.returncode}: {res.stderr}")
                return {}
            return self._parse_git_status_output(res.stdout)
        except Exception as e:
            logger.warning(f"Error collecting git status in {self.repo_root}: {e}")
            return {}

    async def get_git_status_map_async(
        self,
        timeout: float = 10.0,
        semaphore: Optional[asyncio.Semaphore] = None,
    ) -> dict[str, WorkingTreeFileState]:
        """
        Asynchronously runs 'git status --porcelain=v1 -uall' without blocking the asyncio event loop.
        Uses a dedicated semaphore for bounded concurrency and enforces strict timeout handling.
        """
        sem = semaphore or self.git_semaphore
        async with sem:
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    "git",
                    "status",
                    "--porcelain=v1",
                    "-uall",
                    cwd=str(self.repo_root),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
                if proc.returncode != 0:
                    err_msg = stderr.decode("utf-8", errors="replace").strip()
                    logger.warning(f"git status exited with code {proc.returncode}: {err_msg}")
                    return {}
                return self._parse_git_status_output(stdout.decode("utf-8", errors="replace"))
            except asyncio.TimeoutError:
                if proc is not None:
                    try:
                        proc.kill()
                        await asyncio.wait_for(proc.communicate(), timeout=1.0)
                    except Exception:
                        pass
                logger.warning(f"git status timed out after {timeout}s in {self.repo_root}")
                return {}
            except Exception as e:
                logger.warning(f"Error running async git status in {self.repo_root}: {e}")
                return {}

    def parse_python_file(self, abs_path: str, rel_path: str, status: str, layer: str) -> dict[str, Any]:
        """
        Parses an active Python file from disk to extract symbols and outgoing calls.
        Fails closed with parse_error details if syntax is invalid.
        """
        t_ast_start = time.perf_counter()
        if not os.path.isfile(abs_path):
            return {
                "symbols": [],
                "outgoing_calls": [],
                "parse_error": f"File not found on disk: {abs_path}",
                "is_valid": False,
                "_ast_ms": (time.perf_counter() - t_ast_start) * 1000.0,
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
                "_ast_ms": (time.perf_counter() - t_ast_start) * 1000.0,
            }
        except Exception as e:
            logger.warning(f"Error reading/parsing {abs_path}: {e}")
            return {
                "symbols": [],
                "outgoing_calls": [],
                "parse_error": str(e),
                "is_valid": False,
                "_ast_ms": (time.perf_counter() - t_ast_start) * 1000.0,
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

        ast_ms = (time.perf_counter() - t_ast_start) * 1000.0
        return {
            "symbols": discovered_symbols,
            "outgoing_calls": outgoing_calls,
            "parse_error": None,
            "is_valid": True,
            "_ast_ms": ast_ms,
        }

    def _normalize_and_validate_path(self, raw_path: str) -> tuple[bool, str, str, str]:
        """
        Validates path safety and returns (is_safe, rel_path, abs_path, error_reason).
        """
        rel_path = raw_path
        if os.path.isabs(rel_path):
            try:
                rel_path = str(Path(rel_path).resolve().relative_to(self.repo_root))
            except ValueError:
                return False, raw_path, "", f"Path '{raw_path}' is outside repository root '{self.repo_root}'"
        rel_path = rel_path.replace("\\", "/").lstrip("./")
        abs_path = str(self.repo_root / rel_path)

        safe, reason = self.is_path_safe_and_eligible(abs_path)
        if not safe:
            return False, rel_path, abs_path, reason

        return True, rel_path, abs_path, ""

    def _build_effective_analysis(
        self,
        rel_path: str,
        abs_path: str,
        status_map: dict[str, WorkingTreeFileState],
        cbm_symbols: Optional[list[str]] = None,
        cbm_calls: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Core synthesis logic combining committed baseline symbols with working-tree status.
        Guarantees that active working-tree files always take precedence over stale index data.
        """
        file_state = status_map.get(rel_path)

        # Check if deleted on disk or in git status
        if (file_state and file_state.is_deleted) or (not os.path.exists(abs_path)):
            return {
                "rel_path": rel_path,
                "symbols": [],
                "outgoing_calls": [],
                "status": "DELETED",
                "source_layer": "working_tree",
                "is_deleted": True,
                "error": None,
                "parse_error": None,
                "_ast_ms": 0.0,
            }

        # If file is untracked, modified, or staged, parse active disk AST
        if file_state is not None:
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
                "error": None,
                "parse_error": parsed["parse_error"],
                "_ast_ms": parsed.get("_ast_ms", 0.0),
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
                "parse_error": None,
                "_ast_ms": 0.0,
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
            "error": None,
            "parse_error": parsed["parse_error"],
            "_ast_ms": parsed.get("_ast_ms", 0.0),
        }

    def get_effective_file_analysis(
        self,
        raw_path: str,
        cbm_symbols: Optional[list[str]] = None,
        cbm_calls: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """
        Synchronous effective file analysis.
        Retained for backward compatibility.
        """
        t0 = time.perf_counter()
        is_safe, rel_path, abs_path, reason = self._normalize_and_validate_path(raw_path)
        if not is_safe:
            status = "EXCLUDED" if "outside repository" in reason else "IGNORED"
            return {
                "rel_path": rel_path,
                "symbols": [],
                "outgoing_calls": [],
                "status": status,
                "source_layer": "none",
                "error": reason,
                "parse_error": None,
                "is_deleted": False,
                "_timings": {
                    "git_status_ms": 0.0,
                    "ast_ms": 0.0,
                    "overlay_ms": (time.perf_counter() - t0) * 1000.0,
                },
            }

        t_git = time.perf_counter()
        status_map = self.get_git_status_map()
        git_status_ms = (time.perf_counter() - t_git) * 1000.0

        res = self._build_effective_analysis(
            rel_path=rel_path,
            abs_path=abs_path,
            status_map=status_map,
            cbm_symbols=cbm_symbols,
            cbm_calls=cbm_calls,
        )
        res["_timings"] = {
            "git_status_ms": git_status_ms,
            "ast_ms": res.pop("_ast_ms", 0.0),
            "overlay_ms": (time.perf_counter() - t0) * 1000.0,
        }
        return res

    async def get_effective_file_analysis_async(
        self,
        raw_path: str,
        cbm_symbols: Optional[list[str]] = None,
        cbm_calls: Optional[list[str]] = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """
        Asynchronous effective file analysis.
        Executes Git status via non-blocking subprocess without stalling the asyncio loop.
        """
        t0 = time.perf_counter()
        is_safe, rel_path, abs_path, reason = self._normalize_and_validate_path(raw_path)
        if not is_safe:
            status = "EXCLUDED" if "outside repository" in reason else "IGNORED"
            return {
                "rel_path": rel_path,
                "symbols": [],
                "outgoing_calls": [],
                "status": status,
                "source_layer": "none",
                "error": reason,
                "parse_error": None,
                "is_deleted": False,
                "_timings": {
                    "git_status_ms": 0.0,
                    "ast_ms": 0.0,
                    "overlay_ms": (time.perf_counter() - t0) * 1000.0,
                },
            }

        t_git = time.perf_counter()
        status_map = await self.get_git_status_map_async(timeout=timeout)
        git_status_ms = (time.perf_counter() - t_git) * 1000.0

        res = self._build_effective_analysis(
            rel_path=rel_path,
            abs_path=abs_path,
            status_map=status_map,
            cbm_symbols=cbm_symbols,
            cbm_calls=cbm_calls,
        )
        res["_timings"] = {
            "git_status_ms": git_status_ms,
            "ast_ms": res.pop("_ast_ms", 0.0),
            "overlay_ms": (time.perf_counter() - t0) * 1000.0,
        }
        return res
