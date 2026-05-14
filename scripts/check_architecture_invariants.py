#!/usr/bin/env python3
"""Repo-level invariant checks for Pi Lite's advisory X-ray architecture.

This script intentionally checks active source paths for legacy enforcement,
control, and cognitive-runtime terminology. Documentation may discuss these
terms historically, but active runtime code should not reintroduce them.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    ".git",
    "target",
    "node_modules",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".pi_lite",
}

SKIP_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico",
    ".zip", ".gz", ".tar", ".bin", ".snap", ".lock",
}

# Active source files only. Docs can explain history and boundaries.
SOURCE_SUFFIXES = {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".json", ".toml", ".yaml", ".yml"}

FORBIDDEN_PATTERNS = [
    ("save interception", re.compile(r"onWillSaveTextDocument")),
    ("gated execution", re.compile(r"executeGatedAction")),
    ("blocking mode", re.compile(r"blockingMode")),
    ("save blocking", re.compile(r"BLOCK\s+SAVE", re.I)),
    ("block decision", re.compile(r"decision\s*[:=]\s*[\"']BLOCK[\"']", re.I)),
    ("self healing", re.compile(r"self[-_ ]healing", re.I)),
    ("autonomous operator", re.compile(r"autonomous\s+operator", re.I)),
    ("policy engine", re.compile(r"policy\s+engine", re.I)),
    ("nervous system", re.compile(r"Nervous\s+System", re.I)),
    ("brain sync", re.compile(r"Brain\s+Sync", re.I)),
    ("synapse metaphor", re.compile(r"Synapse", re.I)),
    ("cybernetic metaphor", re.compile(r"cybernetic", re.I)),
    ("old perception controller", re.compile(r"PerceptionController")),
    ("old perception arbiter", re.compile(r"PerceptionArbiter")),
]

# Compatibility aliases intentionally retained in the scheduler for external imports.
ALLOWLIST = {
    "vscode_extension/src/controllers/signalEventScheduler.ts": [
        "cybernetic metaphor",
    ],
}


def should_scan(path: Path) -> bool:
    rel_parts = set(path.relative_to(ROOT).parts)
    if rel_parts & SKIP_DIRS:
        return False
    rel = path.relative_to(ROOT).as_posix()
    if rel == "scripts/check_architecture_invariants.py":
        return False
    if path.suffix in SKIP_SUFFIXES:
        return False
    if path.suffix not in SOURCE_SUFFIXES:
        return False
    return path.is_file()


def main() -> int:
    failures: list[str] = []
    for path in sorted(ROOT.rglob("*")):
        if not should_scan(path):
            continue
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        allowed = set(ALLOWLIST.get(rel, []))
        for label, pattern in FORBIDDEN_PATTERNS:
            if label in allowed:
                continue
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                failures.append(f"{rel}:{line_no}: forbidden {label}: {match.group(0)!r}")

    if failures:
        print("Architecture invariant check failed:\n", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1

    print("Architecture invariant check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
