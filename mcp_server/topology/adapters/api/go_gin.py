"""Go and Gin Route Adapter for Go microservices.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import HttpRoute, NormalizedEntity
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class GoGinRouteAdapter(TopologyAdapter):
    """Adapter discovering HTTP endpoints in Go source files using net/http and Gin."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="api.go_gin",
        name="Go/Gin Route Adapter",
        version="1.0.0",
        category="api",
        target_languages=("go",),
        file_extensions=(".go",),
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

        # 1. Standard net/http
        for m in re.finditer(r"\bhttp\.(?:HandleFunc|Handle)\(\s*[\"']([^\"']+)[\"']", text):
            path_val = m.group(1)
            line_no = text[:m.start()].count("\n") + 1
            routes.append(HttpRoute(ctx.rel_path, "ANY", path_val, "Go"))
            entities.append(
                NormalizedEntity(
                    entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, "ANY"),
                    entity_type="http_route",
                    service=ctx.service,
                    identifier=path_val,
                    file=ctx.rel_path,
                    line=line_no,
                    language="go",
                    framework="net/http",
                    source="code_analysis",
                    confidence=0.85,
                    evidence=m.group(0),
                    attributes={"method": "ANY", "path": path_val},
                )
            )

        # 2. Gin framework routes
        if "gin" in text:
            gin_routers = set(re.findall(r"\b(\w+)\s*:?=\s*gin\.(?:Default|New)\(", text))
            router_names = {"r", "router", "engine", "api", "group"}.union(gin_routers)
            router_pat = "|".join(re.escape(name) for name in router_names)
            regex = re.compile(
                rf"\b({router_pat})\.(GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)\(\s*[\"']([^\"']+)[\"']"
            )
            for m in regex.finditer(text):
                router_name = m.group(1)
                method = m.group(2).upper()
                path_val = m.group(3)
                line_no = text[:m.start()].count("\n") + 1
                routes.append(HttpRoute(ctx.rel_path, method, path_val, "Go"))
                entities.append(
                    NormalizedEntity(
                        entity_id=NormalizedEntity.make_id(ctx.service, "http_route", path_val, method),
                        entity_type="http_route",
                        service=ctx.service,
                        identifier=path_val,
                        file=ctx.rel_path,
                        line=line_no,
                        language="go",
                        framework="Gin",
                        source="code_analysis",
                        confidence=0.9,
                        evidence=m.group(0),
                        attributes={"method": method, "path": path_val, "router": router_name},
                    )
                )

        return AdapterScanResult(
            entities=entities,
            http_routes=routes,
            diagnostics=ctx.diagnostics,
        )

