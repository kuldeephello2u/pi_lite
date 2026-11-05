"""Pluggable service identity resolution for Pi Lite Universal Topology Engine.

Supports inferring microservice boundaries from directory markers, manifest metadata,
and workspace hierarchy.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Protocol


class ServiceIdentityStrategy(Protocol):
    """Protocol for pluggable service identity strategies."""
    def infer_service(self, root: Path, file_path: Path) -> str | None:
        ...


class ManifestServiceStrategy:
    """Infers service identity from package manifests (package.json, Cargo.toml, pom.xml, pyproject.toml)."""

    def __init__(self):
        self._cache: dict[Path, str | None] = {}

    def infer_service(self, root: Path, file_path: Path) -> str | None:
        curr = file_path.parent
        root_resolved = root.resolve()

        while True:
            if curr in self._cache:
                return self._cache[curr]

            # Check for package.json
            pkg_json = curr / "package.json"
            if pkg_json.is_file():
                try:
                    data = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore"))
                    name = data.get("name")
                    if name and isinstance(name, str):
                        # Strip npm scope if present, e.g. @org/service-name -> service-name
                        clean_name = name.split("/")[-1]
                        self._cache[curr] = clean_name
                        return clean_name
                except Exception:
                    pass

            # Check for Cargo.toml
            cargo_toml = curr / "Cargo.toml"
            if cargo_toml.is_file():
                try:
                    text = cargo_toml.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.M)
                    if m:
                        self._cache[curr] = m.group(1)
                        return m.group(1)
                except Exception:
                    pass

            # Check for pyproject.toml
            pyproject = curr / "pyproject.toml"
            if pyproject.is_file():
                try:
                    text = pyproject.read_text(encoding="utf-8", errors="ignore")
                    m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.M)
                    if m:
                        self._cache[curr] = m.group(1)
                        return m.group(1)
                except Exception:
                    pass

            if curr == root_resolved or curr == curr.parent or not curr.is_relative_to(root_resolved):
                break
            curr = curr.parent

        return None


class DirectoryMarkerStrategy:
    """Infers service identity based on conventional directory markers (services/, apps/, packages/)."""

    def __init__(self, markers: tuple[str, ...] = ("services", "apps", "packages", "microservices", "modules")):
        self.markers = markers

    def infer_service(self, root: Path, file_path: Path) -> str | None:
        try:
            rel = file_path.relative_to(root)
        except ValueError:
            rel = file_path

        parts = [p for p in rel.parts if p not in {"src", "app", "lib", "server", "api"}]
        for marker in self.markers:
            if marker in parts:
                idx = parts.index(marker)
                if idx + 1 < len(parts):
                    return parts[idx + 1]

        if len(parts) > 1:
            return parts[0]
        return None


class FallbackRootStrategy:
    """Fallback strategy returning 'root' or top-level workspace directory."""
    def infer_service(self, root: Path, file_path: Path) -> str:
        try:
            rel = file_path.relative_to(root)
            if rel.parts and len(rel.parts) > 1 and rel.parts[0] not in {"src", "app", "lib"}:
                return rel.parts[0]
        except ValueError:
            pass
        return "root"


class ServiceIdentityResolver:
    """Composite resolver combining multiple pluggable strategies in priority order."""

    def __init__(self, strategies: list[ServiceIdentityStrategy] | None = None):
        self.strategies = strategies or [
            DirectoryMarkerStrategy(),
            ManifestServiceStrategy(),
            FallbackRootStrategy(),
        ]
        self._path_cache: dict[Path, str] = {}

    def resolve(self, root: Path, file_path: Path) -> str:
        if file_path in self._path_cache:
            return self._path_cache[file_path]

        for strategy in self.strategies:
            svc = strategy.infer_service(root, file_path)
            if svc:
                self._path_cache[file_path] = svc
                return svc

        fallback = "root"
        self._path_cache[file_path] = fallback
        return fallback

