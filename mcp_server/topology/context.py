"""Scan context providing single-read and single-parse caching across adapters.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import ScanDiagnostic


@dataclass
class ScanContext:
    """Contextual representation of a candidate file during topology analysis.

    Provides shared, lazy access to file content and cached AST structures,
    ensuring that multiple adapters executing on the same file do not duplicate
    I/O or parsing overhead.
    """
    file_path: Path
    rel_path: str
    root: Path
    language: str
    stat_size: int
    service: str
    max_file_bytes: int = 1_000_000
    _text: str | None = None
    _read_error: Exception | None = None
    _ast_tree: ast.AST | None = None
    _ast_parsed: bool = False
    _ast_error: Exception | None = None
    diagnostics: list[ScanDiagnostic] = field(default_factory=list)

    def get_text(self) -> str:
        """Reads file content once and caches in memory."""
        if self._text is not None:
            return self._text
        if self._read_error is not None:
            return ""

        if self.stat_size > self.max_file_bytes:
            self.diagnostics.append(
                ScanDiagnostic(
                    file=self.rel_path,
                    severity="warning",
                    code="RESOURCE_LIMIT",
                    message=f"File exceeds maximum size limit ({self.stat_size} > {self.max_file_bytes} bytes); skipped.",
                )
            )
            return ""

        try:
            self._text = self.file_path.read_text(encoding="utf-8", errors="ignore")
            return self._text
        except Exception as exc:
            self._read_error = exc
            self.diagnostics.append(
                ScanDiagnostic(
                    file=self.rel_path,
                    severity="error",
                    code="READ_FAILED",
                    message=f"Failed to read file: {exc}",
                )
            )
            return ""

    def get_ast(self) -> ast.AST | None:
        """Parses Python AST once and caches the syntax tree."""
        if self._ast_parsed:
            return self._ast_tree

        self._ast_parsed = True
        text = self.get_text()
        if not text:
            return None

        try:
            self._ast_tree = ast.parse(text, filename=self.rel_path)
        except (SyntaxError, ValueError) as exc:
            self._ast_error = exc
            self.diagnostics.append(
                ScanDiagnostic(
                    file=self.rel_path,
                    severity="warning",
                    code="PARSE_ERROR",
                    message=f"Syntax error during Python AST parsing: {exc}",
                )
            )
            self._ast_tree = None

        return self._ast_tree

