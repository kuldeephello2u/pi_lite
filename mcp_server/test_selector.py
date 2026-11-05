"""
Impact-Directed Test Selection Engine for Pi Lite (Phase 11D)

Selects focused, high-precision test suites based on analyze_impact results,
symbol call graphs, and architectural domain scoping.

Enforces Phase 11D Invariants:
1. Three explicit confidence levels: HIGH, MEDIUM, LOW.
2. Zero omission: Directly associated tests and graph-derived caller tests are never omitted.
3. Integration suite pairing: Never silently skips integration suites when modifying critical domain paths.
4. Fail-safe fallback: If graph coverage is low/empty, falls back to broader directory test execution.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Set, Union

logger = logging.getLogger("pi_lite.test_selector")


class SelectionConfidence(str, Enum):
    """Confidence level of test file selection."""
    HIGH = "high"        # Directly associated tests + relevant integration suites identified
    MEDIUM = "medium"    # Dependency-derived tests + enclosing module suite identified
    LOW = "low"          # Insufficient graph coverage; broader repository testing required


@dataclass(frozen=True)
class SelectedTestPlan:
    """Structured plan for impact-directed test execution."""
    target_file: str
    confidence: SelectionConfidence
    selected_test_files: List[str]
    pytest_command: str
    direct_tests: List[str]
    impacted_tests: List[str]
    integration_tests: List[str]
    affected_symbols: List[str]
    impacted_callers: List[str]
    rationale: str

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["confidence"] = self.confidence.value
        return d


def find_direct_test_files(target_file: str, repo_root: Union[str, Path]) -> List[str]:
    """
    Locates directly associated test files for target_file based on canonical conventions.
    """
    root = Path(repo_root).resolve()
    target_p = Path(target_file)
    stem = target_p.stem

    candidates: List[Path] = [
        root / "tests" / f"test_{stem}.py",
        root / "tests" / target_p.parent / f"test_{stem}.py",
    ]

    # If target is inside a subdirectory e.g. catalog/regulatory/certified_state.py
    if len(target_p.parts) > 1:
        sub_folder = target_p.parts[0]
        sub_name = "_".join(target_p.parts[:-1]) + f"_{stem}"
        candidates.append(root / "tests" / f"test_{sub_name}.py")

    found: List[str] = []
    for cand in candidates:
        if cand.exists():
            rel = os.path.relpath(str(cand), str(root))
            if rel not in found:
                found.append(rel)

    # Search tests/ directory for any test file containing stem in its name if none found yet
    if not found:
        tests_dir = root / "tests"
        if tests_dir.exists():
            for p in tests_dir.rglob(f"test_*{stem}*.py"):
                rel = os.path.relpath(str(p), str(root))
                if rel not in found:
                    found.append(rel)

    return sorted(found)


def resolve_impact_directed_tests(
    target_file: str,
    impact_data: Optional[Dict[str, Any]] = None,
    repo_root: Optional[Union[str, Path]] = None,
) -> SelectedTestPlan:
    """
    Resolves the optimal, impact-directed test execution plan for a modified file.

    Evaluates:
    - Direct test files (test_<module>.py)
    - Graph-impacted caller test files from impact_data
    - Upstream caller test files
    - Domain integration test suites
    """
    root = Path(repo_root or os.getcwd()).resolve()
    clean_target = os.path.relpath(os.path.abspath(os.path.expanduser(str(target_file))), str(root))

    direct_tests = find_direct_test_files(clean_target, root)

    impacted_tests: List[str] = []
    impacted_callers: List[str] = []
    affected_symbols: List[str] = []

    if impact_data:
        data = impact_data.get("data", impact_data)
        symbols = data.get("symbols_analyzed") or list(data.get("per_symbol_summary", {}).keys())
        affected_symbols = sorted(list(set(str(s) for s in symbols if s)))

        nodes = data.get("impacted_nodes", [])
        for n in nodes:
            f_path = n.get("file_path") or n.get("file", "")
            if not f_path:
                continue

            # If node is itself a test file
            if "test" in f_path.lower() and f_path.endswith(".py"):
                # Normalize relative path
                norm_test = os.path.relpath(os.path.abspath(os.path.join(str(root), f_path)), str(root))
                full_test_p = root / norm_test
                if full_test_p.exists() and norm_test not in impacted_tests:
                    impacted_tests.append(norm_test)
            else:
                if f_path not in impacted_callers and f_path != clean_target:
                    impacted_callers.append(f_path)
                    # Find tests for this impacted caller as well
                    caller_tests = find_direct_test_files(f_path, root)
                    for ct in caller_tests:
                        if ct not in impacted_tests:
                            impacted_tests.append(ct)

    impacted_tests = sorted(list(set(impacted_tests) - set(direct_tests)))

    # Pair relevant integration suites for high-impact domain files
    integration_tests: List[str] = []
    is_core_domain = any(k in clean_target.lower() for k in ["regulatory", "certified", "sp_api", "auth", "security", "pipeline"])
    if is_core_domain:
        integration_candidates = [
            "tests/test_universal_agent_os_e2e.py",
            "tests/test_variation_merge_preflight.py",
            "tests/test_stage1_1_cache_correctness.py",
            "tests/test_deploy_gate.py",
        ]
        for ic in integration_candidates:
            if (root / ic).exists() and ic not in direct_tests and ic not in impacted_tests:
                integration_tests.append(ic)

    # Determine confidence level
    selected_files: List[str] = []

    if direct_tests:
        confidence = SelectionConfidence.HIGH
        selected_files = sorted(list(dict.fromkeys(direct_tests + impacted_tests + integration_tests)))
        rationale = (
            f"Direct test file(s) found ({len(direct_tests)}), along with {len(impacted_tests)} "
            f"graph-impacted tests and {len(integration_tests)} domain integration suites."
        )
    elif impacted_tests:
        confidence = SelectionConfidence.MEDIUM
        selected_files = sorted(list(dict.fromkeys(impacted_tests + integration_tests)))
        rationale = (
            f"No direct test file found; selected {len(impacted_tests)} dependency-derived tests "
            f"and {len(integration_tests)} integration suites from symbol call graph."
        )
    else:
        # Fall back to broader tests
        confidence = SelectionConfidence.LOW
        # Try tests in the nearest directory or all tests
        tests_dir = root / "tests"
        if tests_dir.exists():
            selected_files = ["tests/"]
        else:
            selected_files = ["."]
        rationale = "Insufficient graph or convention coverage; falling back to broader test suite."

    pytest_cmd = f"pytest {' '.join(selected_files)} -v"

    return SelectedTestPlan(
        target_file=clean_target,
        confidence=confidence,
        selected_test_files=selected_files,
        pytest_command=pytest_cmd,
        direct_tests=direct_tests,
        impacted_tests=impacted_tests,
        integration_tests=integration_tests,
        affected_symbols=affected_symbols,
        impacted_callers=impacted_callers,
        rationale=rationale,
    )
