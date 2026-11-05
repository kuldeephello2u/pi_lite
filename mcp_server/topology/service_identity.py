"""Pluggable service identity resolution for Pi Lite Universal Topology Engine.

Supports inferring microservice boundaries from directory markers, manifest metadata,
and workspace hierarchy, classifying entities into distinct confidence and deployability tiers.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Protocol


SUPPORT_DIRS = {
    "tests", "test", "scripts", "docs", "documentation",
    "dashboard", "tools", "benchmarks", "benchmark", "hooks",
    "migrations", "fixtures", "scratch", ".github",
}


@dataclass(frozen=True)
class ServiceResolution:
    """Detailed resolution of service boundary, confidence, tier, and provenance."""
    service: str
    tier: str  # "confirmed_service" | "probable_component" | "repository_package" | "unresolved"
    confidence: float
    source: str  # "directory_marker" | "manifest" | "repository_structure" | "heuristic"
    evidence: str
    deployable: bool = False


class ServiceIdentityStrategy(Protocol):
    """Protocol for pluggable service identity strategies."""
    def infer_service(self, root: Path, file_path: Path) -> ServiceResolution | None:
        ...


class DirectoryMarkerStrategy:
    """Infers service identity based on conventional directory markers (services/, apps/, packages/)."""

    def __init__(self, markers: tuple[str, ...] = ("services", "apps", "packages", "microservices", "modules")):
        self.markers = markers

    def infer_service(self, root: Path, file_path: Path) -> ServiceResolution | None:
        try:
            rel = file_path.relative_to(root)
        except ValueError:
            rel = file_path

        if not rel.parts:
            return None

        # 1. Check if file belongs to a known support/utility directory
        if rel.parts[0] in SUPPORT_DIRS:
            return ServiceResolution(
                service=rel.parts[0],
                tier="repository_package",
                confidence=0.4,
                source="repository_structure",
                evidence=f"Support package directory: {rel.parts[0]}",
                deployable=False,
            )

        # 2. Check canonical microservice folders
        canonical_service_markers = {"services", "apps", "microservices"}
        for marker in canonical_service_markers:
            if marker in rel.parts:
                idx = rel.parts.index(marker)
                if idx + 1 < len(rel.parts):
                    svc_name = rel.parts[idx + 1]
                    return ServiceResolution(
                        service=svc_name,
                        tier="confirmed_service",
                        confidence=1.0,
                        source="directory_marker",
                        evidence=f"Canonical deployable service folder: {marker}/{svc_name}",
                        deployable=True,
                    )

        # 3. Check component folders (packages, modules, crates, libs)
        component_markers = {"packages", "modules", "crates", "libs"}
        for marker in component_markers:
            if marker in rel.parts:
                idx = rel.parts.index(marker)
                if idx + 1 < len(rel.parts):
                    comp_name = rel.parts[idx + 1]
                    return ServiceResolution(
                        service=comp_name,
                        tier="probable_component",
                        confidence=0.75,
                        source="directory_marker",
                        evidence=f"Workspace component folder: {marker}/{comp_name}",
                        deployable=False,
                    )

        return None


class ManifestServiceStrategy:
    """Infers service identity from package manifests (package.json, Cargo.toml, pom.xml, pyproject.toml)."""

    def __init__(self):
        self._cache: dict[Path, ServiceResolution | None] = {}

    def infer_service(self, root: Path, file_path: Path) -> ServiceResolution | None:
        curr = file_path.parent
        root_resolved = root.resolve()

        while True:
            if curr in self._cache:
                return self._cache[curr]

            clean_name: str | None = None
            manifest_kind: str | None = None

            # Check for package.json
            pkg_json = curr / "package.json"
            if pkg_json.is_file():
                try:
                    data = json.loads(pkg_json.read_text(encoding="utf-8", errors="ignore"))
                    name = data.get("name")
                    if name and isinstance(name, str):
                        clean_name = name.split("/")[-1]
                        manifest_kind = "package.json"
                except Exception:
                    pass

            # Check for Cargo.toml
            if not clean_name:
                cargo_toml = curr / "Cargo.toml"
                if cargo_toml.is_file():
                    try:
                        text = cargo_toml.read_text(encoding="utf-8", errors="ignore")
                        m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.M)
                        if m:
                            clean_name = m.group(1)
                            manifest_kind = "Cargo.toml"
                    except Exception:
                        pass

            # Check for pyproject.toml
            if not clean_name:
                pyproject = curr / "pyproject.toml"
                if pyproject.is_file():
                    try:
                        text = pyproject.read_text(encoding="utf-8", errors="ignore")
                        m = re.search(r'^\s*name\s*=\s*["\']([^"\']+)["\']', text, re.M)
                        if m:
                            clean_name = m.group(1)
                            manifest_kind = "pyproject.toml"
                    except Exception:
                        pass

            if clean_name and manifest_kind:
                # If manifest has an adjacent Dockerfile or server entrypoint, confirm deployability
                is_deployable = (curr / "Dockerfile").is_file() or (curr / "docker-compose.yml").is_file()
                tier = "confirmed_service" if is_deployable else "probable_component"
                conf = 0.95 if is_deployable else 0.8
                res = ServiceResolution(
                    service=clean_name,
                    tier=tier,
                    confidence=conf,
                    source="manifest",
                    evidence=f"Discovered via {manifest_kind} at {curr.name}",
                    deployable=is_deployable,
                )
                self._cache[curr] = res
                return res

            if curr == root_resolved or curr == curr.parent or not curr.is_relative_to(root_resolved):
                break
            curr = curr.parent

        return None


class FallbackRootStrategy:
    """Fallback strategy returning 'root' or top-level workspace directory with heuristic tiering."""

    def infer_service(self, root: Path, file_path: Path) -> ServiceResolution:
        try:
            rel = file_path.relative_to(root)
            if rel.parts and rel.parts[0] in SUPPORT_DIRS:
                return ServiceResolution(
                    service=rel.parts[0],
                    tier="repository_package",
                    confidence=0.4,
                    source="repository_structure",
                    evidence=f"Support directory: {rel.parts[0]}",
                    deployable=False,
                )
            if rel.parts and len(rel.parts) > 1 and rel.parts[0] not in {"src", "app", "lib"}:
                top_dir = rel.parts[0]
                return ServiceResolution(
                    service=top_dir,
                    tier="probable_component",
                    confidence=0.6,
                    source="heuristic",
                    evidence=f"Top-level directory component: {top_dir}",
                    deployable=False,
                )

            # Check if root workspace is a deployable monolith application
            has_multiservice = any((root / marker).is_dir() for marker in ("services", "apps", "microservices"))
            is_monolith = not has_multiservice and (
                (root / "Dockerfile").is_file()
                or (root / "app").is_dir()
                or (root / "src").is_dir()
            )
            if is_monolith and (not rel.parts or rel.parts[0] in {"src", "app", "lib"} or len(rel.parts) == 1):
                root_name = root.name.lower()
                return ServiceResolution(
                    service=root_name,
                    tier="confirmed_service",
                    confidence=0.95,
                    source="workspace_monolith",
                    evidence=f"Root monolith service: {root_name}",
                    deployable=True,
                )
        except ValueError:
            pass

        return ServiceResolution(
            service="root",
            tier="unresolved",
            confidence=0.2,
            source="heuristic",
            evidence="Top-level workspace boundary",
            deployable=False,
        )


class ServiceIdentityResolver:
    """Composite resolver combining multiple pluggable strategies in priority order."""

    def __init__(self, strategies: list[ServiceIdentityStrategy] | None = None):
        self.strategies = strategies or [
            DirectoryMarkerStrategy(),
            ManifestServiceStrategy(),
            FallbackRootStrategy(),
        ]
        self._path_cache: dict[Path, ServiceResolution] = {}

    def resolve(self, root: Path, file_path: Path) -> str:
        """Returns the canonical service identifier name."""
        return self.resolve_detailed(root, file_path).service

    def resolve_detailed(self, root: Path, file_path: Path) -> ServiceResolution:
        """Returns full structured resolution including tier, confidence, and deployability."""
        if file_path in self._path_cache:
            return self._path_cache[file_path]

        for strategy in self.strategies:
            res = strategy.infer_service(root, file_path)
            if res:
                self._path_cache[file_path] = res
                return res

        fallback = ServiceResolution(
            service="root",
            tier="unresolved",
            confidence=0.2,
            source="heuristic",
            evidence="Top-level workspace fallback",
            deployable=False,
        )
        self._path_cache[file_path] = fallback
        return fallback

