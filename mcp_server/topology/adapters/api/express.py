"""Express Route Adapter for JavaScript and TypeScript applications.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import HttpRoute, NormalizedEntity
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class ExpressRouteAdapter(TopologyAdapter):
    """Adapter discovering Express endpoints in JS/TS source files."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="api.express",
        name="Express Route Adapter",
        version="1.0.0",
        category="api",
        target_languages=("javascript", "typescript"),
        file_extensions=(".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"),
        capabilities=("http_routes",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def can_handle(self, ctx: ScanContext) -> bool:
        if not super().can_handle(ctx):
            return False
        # Fast content check
        text = ctx.get_text()
        return "express" in text or "Router" in text

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        routes: list[HttpRoute] = []
        entities: list[NormalizedEntity] = []

        # Discover declared routers: const custom = express.Router();
        custom_routers = set(re.findall(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:express\.)?Router\(", text))
        router_names = {"app", "router"}.union(custom_routers)
        router_pat = "|".join(re.escape(name) for name in router_names)

        regex = re.compile(
            rf"\b({router_pat})\.(get|post|put|patch|delete|options|head)\(\s*[\"']([^\"']+)[\"']",
            re.I,
        )

        for m in regex.finditer(text):
            router_obj = m.group(1)
            method = m.group(2).upper()
            path_val = m.group(3)

            # Determine line number
            line_no = text[:m.start()].count("\n") + 1
            routes.append(HttpRoute(ctx.rel_path, method, path_val, "Express"))

            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, method),
                    entity_type="http_route",
                    service=ctx.service,
                    identifier=path_val,
                    file=ctx.rel_path,
                    line=line_no,
                    language=ctx.language,
                    framework="Express",
                    source="code_analysis",
                    confidence=0.9,
                    evidence=m.group(0),
                    attributes={"method": method, "path": path_val, "router": router_obj},
                )
            )

        return AdapterScanResult(
            entities=entities,
            http_routes=routes,
            diagnostics=ctx.diagnostics,
        )

