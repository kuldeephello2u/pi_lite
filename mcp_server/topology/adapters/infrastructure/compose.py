"""Docker Compose Deployment Adapter.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import DeploymentUnit, NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class DockerComposeAdapter(TopologyAdapter):
    """Adapter discovering containerized service units from Docker Compose definitions."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="infrastructure.compose",
        name="Docker Compose Adapter",
        version="1.0.0",
        category="infrastructure",
        target_languages=("yaml",),
        file_extensions=(".yaml", ".yml"),
        capabilities=("deployments",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def can_handle(self, ctx: ScanContext) -> bool:
        if not super().can_handle(ctx):
            return False
        name = ctx.file_path.name.lower()
        return name.startswith("docker-compose") or "docker-compose" in ctx.rel_path.lower()

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        units: list[DeploymentUnit] = []
        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        lines = text.splitlines()
        in_services = False
        service_indent: int | None = None

        for idx, line in enumerate(lines):
            clean = line.strip()
            if not clean or clean.startswith("#"):
                continue

            # Check for top-level services: header
            if re.match(r"^services:\s*(?:#.*)?$", line):
                in_services = True
                service_indent = None
                continue

            # If inside services and another top-level section starts, exit services
            if in_services and re.match(r"^[a-zA-Z0-9_.-]+:\s*(?:#.*)?$", line):
                in_services = False
                continue

            if in_services:
                if clean.startswith("<<:") or clean.startswith("&") or clean.startswith("*"):
                    continue

                if service_indent is None:
                    m_indent = re.match(r"^(\s+)[\"']?[a-zA-Z0-9_.-]+[\"']?:\s*(?:#.*)?$", line)
                    if m_indent:
                        service_indent = len(m_indent.group(1))

                if service_indent is not None:
                    pat = rf"^ {{{service_indent}}}[\"']?([a-zA-Z0-9_.-]+)[\"']?:\s*(?:#.*)?$"
                    m = re.match(pat, line)
                    if m:
                        svc_name = m.group(1)
                        if svc_name not in {"<<", "labels", "environment", "image"}:
                            units.append(DeploymentUnit(ctx.rel_path, "compose_service", svc_name))
                            dep_id = NormalizedEntity.make_id(svc_name, "deployment", svc_name, "compose")
                            svc_id = NormalizedEntity.make_id(svc_name, "service", svc_name)

                            entities.append(
                                NormalizedEntity(
                                    entity_id=dep_id,
                                    entity_type="deployment_unit",
                                    service=svc_name,
                                    identifier=svc_name,
                                    file=ctx.rel_path,
                                    line=idx + 1,
                                    language="yaml",
                                    framework="DockerCompose",
                                    source="manifest",
                                    confidence=1.0,
                                    evidence=line.strip(),
                                    attributes={"kind": "compose_service", "name": svc_name},
                                )
                            )
                            relationships.append(
                                NormalizedRelationship(
                                    source_id=dep_id,
                                    target_id=svc_id,
                                    rel_type="runs",
                                    evidence=f"compose_service {svc_name} runs service {svc_name}",
                                    confidence=0.9,
                                    attributes={"platform": "docker_compose"},
                                )
                            )

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            deployments=units,
            diagnostics=ctx.diagnostics,
        )

