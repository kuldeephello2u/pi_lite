"""Protocol Buffer gRPC Service and RPC Adapter.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import ProtoRpc, NormalizedEntity
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class ProtoGrpcAdapter(TopologyAdapter):
    """Adapter discovering gRPC services and RPC definitions in Protocol Buffer files."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="api.proto_grpc",
        name="Protobuf gRPC Adapter",
        version="1.0.0",
        category="api",
        target_languages=("protobuf",),
        file_extensions=(".proto",),
        capabilities=("proto_rpcs",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        rpcs: list[ProtoRpc] = []
        entities: list[NormalizedEntity] = []

        # Strip line comments before parsing
        clean_lines = [line for line in text.splitlines() if not line.strip().startswith("//")]
        clean_text = "\n".join(clean_lines)

        for service_match in re.finditer(r"\bservice\s+(\w+)\s*\{(?P<body>.*?)\}", clean_text, re.S):
            service_name = service_match.group(1)
            body = service_match.group("body")
            svc_line_no = clean_text[:service_match.start()].count("\n") + 1

            # Register service entity
            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(service_name, "service", service_name),
                    entity_type="service",
                    service=service_name,
                    identifier=service_name,
                    file=ctx.rel_path,
                    line=svc_line_no,
                    language="protobuf",
                    framework="gRPC",
                    source="manifest",
                    confidence=1.0,
                    evidence=f"service {service_name}",
                    attributes={"kind": "grpc_service"},
                )
            )

            for rpc in re.finditer(r"\brpc\s+(\w+)\s*\(\s*([^)]+)\s*\)\s*returns\s*\(\s*([^)]+)\s*\)", body):
                rpc_name = rpc.group(1)
                req = rpc.group(2).strip()
                res = rpc.group(3).strip()
                rpc_line_no = clean_text[:service_match.start() + rpc.start()].count("\n") + 1

                rpcs.append(ProtoRpc(ctx.rel_path, service_name, rpc_name, req, res))
                entities.append(
                    NormalizedEntity(
                        entity_id=NormalizedEntity.make_id(service_name, "proto_rpc", rpc_name),
                        entity_type="proto_rpc",
                        service=service_name,
                        identifier=rpc_name,
                        file=ctx.rel_path,
                        line=rpc_line_no,
                        language="protobuf",
                        framework="gRPC",
                        source="code_analysis",
                        confidence=1.0,
                        evidence=rpc.group(0),
                        attributes={
                            "service": service_name,
                            "rpc": rpc_name,
                            "request_type": req,
                            "response_type": res,
                        },
                    )
                )

        return AdapterScanResult(
            entities=entities,
            proto_rpcs=rpcs,
            diagnostics=ctx.diagnostics,
        )

