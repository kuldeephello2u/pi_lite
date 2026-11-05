"""Language and format detection for Pi Lite Universal Topology Engine.

Detects programming languages and configuration formats from file extensions
and naming conventions, enabling graceful reporting of unsupported technologies.
"""
from __future__ import annotations

from pathlib import Path

# Mapping of file extensions to canonical language identifiers
EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    # Active Supported Languages
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".proto": "protobuf",
    ".sql": "sql",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".graphql": "graphql",
    ".gql": "graphql",
    ".json": "json",

    # Unsupported Languages (Graceful detection)
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".scala": "scala",
    ".cs": "csharp",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".php": "php",
    ".rb": "ruby",
    ".ex": "elixir",
    ".exs": "elixir",
    ".swift": "swift",
    ".dart": "dart",
}


def detect_language(path: Path) -> str:
    """Detects canonical language or format identifier for a given file path."""
    name = path.name.lower()
    if name.startswith("dockerfile") or name.endswith(".dockerfile"):
        return "dockerfile"

    suffix = path.suffix.lower()
    return EXTENSION_LANGUAGE_MAP.get(suffix, "unknown")


def is_candidate_topology_file(path: Path) -> bool:
    """Returns True if the file matches known supported or unsupported code/config formats."""
    name = path.name.lower()
    if name.startswith("dockerfile") or name.endswith(".dockerfile"):
        return True
    return path.suffix.lower() in EXTENSION_LANGUAGE_MAP
