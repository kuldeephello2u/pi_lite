"""Kubernetes and Dockerfile Infrastructure Adapter.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import DeploymentUnit, NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class KubernetesDeploymentAdapter(TopologyAdapter):
    """Adapter discovering Kubernetes workload manifests and Dockerfiles."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="infrastructure.kubernetes",
        name="Kubernetes/Dockerfile Adapter",
        version="1.0.0",
        category="infrastructure",
        target_languages=("yaml", "dockerfile"),
        file_extensions=(".yaml", ".yml", ""),
        capabilities=("deployments",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def can_handle(self, ctx: ScanContext) -> bool:
        name = ctx.file_path.name.lower()
        if name.startswith("dockerfile") or name.endswith(".dockerfile"):
            return True
        if ctx.file_path.suffix.lower() in {".yaml", ".yml"}:
            # Exclude docker-compose files (handled by DockerComposeAdapter)
            return not (name.startswith("docker-compose") or "docker-compose" in ctx.rel_path.lower())
        return False

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        units: list[DeploymentUnit] = []
        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        name = ctx.file_path.name.lower()

        # 1. Dockerfile
        if name.startswith("dockerfile") or name.endswith(".dockerfile"):
            svc = ctx.service
            units.append(DeploymentUnit(ctx.rel_path, "dockerfile", svc))
            dep_id = NormalizedEntity.make_id(svc, "deployment", svc, "dockerfile")
            svc_id = NormalizedEntity.make_id(svc, "service", svc)

            entities.append(
                NormalizedEntity(
                    entity_id=dep_id,
                    entity_type="deployment_unit",
                    service=svc,
                    identifier=svc,
                    file=ctx.rel_path,
                    line=1,
                    language="dockerfile",
                    framework="Docker",
                    source="manifest",
                    confidence=1.0,
                    evidence=f"Dockerfile for service {svc}",
                    attributes={"kind": "dockerfile", "name": svc},
                )
            )
            relationships.append(
                NormalizedRelationship(
                    source_id=dep_id,
                    target_id=svc_id,
                    rel_type="runs",
                    evidence=f"Dockerfile package runs service {svc}",
                    confidence=0.85,
                    attributes={"platform": "docker"},
                )
            )
            return AdapterScanResult(
                entities=entities,
                relationships=relationships,
                deployments=units,
                diagnostics=ctx.diagnostics,
            )

        # 2. Kubernetes manifests (supporting multi-document YAML)
        documents = re.split(r"^---\s*$", text, flags=re.M)
        for doc in documents:
            clean_doc_lines = [l for l in doc.splitlines() if not l.strip().startswith("#")]
            clean_doc = "\n".join(clean_doc_lines)

            m_kind = re.search(r"^kind:\s*[\"']?([A-Za-z]+)[\"']?\s*$", clean_doc, re.M)
            if not m_kind:
                continue
            kind = m_kind.group(1)

            m_meta = re.search(r"^metadata:\s*\n(?:\s+.*\n)*?\s+name:\s*[\"']?([A-Za-z0-9_.-]+)[\"']?\s*$", clean_doc, re.M)
            m_image = re.search(r"^\s*image:\s*[\"']?([^\s\"']+)[\"']?\s*$", clean_doc, re.M)

            if m_meta:
                k8s_name = m_meta.group(1)
                image_val = m_image.group(1) if m_image else None
                units.append(DeploymentUnit(ctx.rel_path, kind, k8s_name, image_val))

                dep_id = NormalizedEntity.make_id(k8s_name, "deployment", k8s_name, kind)
                svc_id = NormalizedEntity.make_id(k8s_name, "service", k8s_name)

                entities.append(
                    NormalizedEntity(
                        entity_id=dep_id,
                        entity_type="deployment_unit",
                        service=k8s_name,
                        identifier=k8s_name,
                        file=ctx.rel_path,
                        line=clean_doc[:m_meta.start()].count("\n") + 1,
                        language="yaml",
                        framework="Kubernetes",
                        source="manifest",
                        confidence=1.0,
                        evidence=f"kind: {kind}, name: {k8s_name}",
                        attributes={"kind": kind, "name": k8s_name, "image": image_val},
                    )
                )
                relationships.append(
                    NormalizedRelationship(
                        source_id=dep_id,
                        target_id=svc_id,
                        rel_type="runs",
                        evidence=f"k8s {kind}/{k8s_name} runs service {k8s_name}",
                        confidence=0.9,
                        attributes={"platform": "kubernetes", "image": image_val},
                    )
                )

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            deployments=units,
            diagnostics=ctx.diagnostics,
        )

