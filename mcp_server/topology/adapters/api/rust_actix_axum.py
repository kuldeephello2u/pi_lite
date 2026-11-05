"""Rust Route Adapter for Axum and Actix Web services.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import HttpRoute, NormalizedEntity
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class RustActixAxumRouteAdapter(TopologyAdapter):
    """Adapter discovering HTTP endpoints in Rust source files using Axum and Actix Web."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="api.rust_actix_axum",
        name="Rust Actix/Axum Route Adapter",
        version="1.0.0",
        category="api",
        target_languages=("rust",),
        file_extensions=(".rs",),
        capabilities=("http_routes",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        routes: list[HttpRoute] = []
        entities: list[NormalizedEntity] = []

        # Strip line comments before parsing
        clean_lines = [line for line in text.splitlines() if not line.strip().startswith("//")]
        clean_text = "\n".join(clean_lines)

        # 1. Axum router
        for m in re.finditer(r"\.route\(\s*[\"']([^\"']+)[\"']\s*,\s*(?:axum_)?(get|post|put|patch|delete)", clean_text):
            path_val = m.group(1)
            method = m.group(2).upper()
            line_no = clean_text[:m.start()].count("\n") + 1
            routes.append(HttpRoute(ctx.rel_path, method, path_val, "Rust"))
            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, method),
                    entity_type="http_route",
                    service=ctx.service,
                    identifier=path_val,
                    file=ctx.rel_path,
                    line=line_no,
                    language="rust",
                    framework="Axum",
                    source="code_analysis",
                    confidence=0.9,
                    evidence=m.group(0),
                    attributes={"method": method, "path": path_val},
                )
            )

        # 2. Actix Web macros: #[get("/path")], #[post("/path")]
        for m in re.finditer(r"#\[(?:actix_web::)?(get|post|put|patch|delete|head)\(\s*[\"']([^\"']+)[\"']\s*\)\]", clean_text):
            method = m.group(1).upper()
            path_val = m.group(2)
            line_no = clean_text[:m.start()].count("\n") + 1
            routes.append(HttpRoute(ctx.rel_path, method, path_val, "Rust"))
            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, method),
                    entity_type="http_route",
                    service=ctx.service,
                    identifier=path_val,
                    file=ctx.rel_path,
                    line=line_no,
                    language="rust",
                    framework="ActixWeb",
                    source="framework_annotation",
                    confidence=0.95,
                    evidence=m.group(0),
                    attributes={"method": method, "path": path_val},
                )
            )

        # 3. Actix route attribute: #[route("/path", method = "GET")]
        for m in re.finditer(r"#\[(?:actix_web::)?route\(\s*[\"']([^\"']+)[\"']\s*,\s*method\s*=\s*[\"']([A-Za-z]+)[\"']\s*\)\]", clean_text):
            path_val = m.group(1)
            method = m.group(2).upper()
            line_no = clean_text[:m.start()].count("\n") + 1
            routes.append(HttpRoute(ctx.rel_path, method, path_val, "Rust"))
            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, method),
                    entity_type="http_route",
                    service=ctx.service,
                    identifier=path_val,
                    file=ctx.rel_path,
                    line=line_no,
                    language="rust",
                    framework="ActixWeb",
                    source="framework_annotation",
                    confidence=0.95,
                    evidence=m.group(0),
                    attributes={"method": method, "path": path_val},
                )
            )

        return AdapterScanResult(
            entities=entities,
            http_routes=routes,
            diagnostics=ctx.diagnostics,
        )

