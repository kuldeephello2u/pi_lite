"""Python AST Route Adapter for FastAPI and Flask applications.
"""
from __future__ import annotations

import ast
from typing import Any

from ...context import ScanContext
from ...models import HttpRoute, NormalizedEntity
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class _PythonRouteVisitor(ast.NodeVisitor):
    def __init__(self, ctx: ScanContext):
        self.ctx = ctx
        self.routes: list[HttpRoute] = []
        self.entities: list[NormalizedEntity] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._check_decorators(node, node.decorator_list)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._check_decorators(node, node.decorator_list)
        self.generic_visit(node)

    def _check_decorators(self, func_node: ast.FunctionDef | ast.AsyncFunctionDef, decorators: list[ast.expr]) -> None:
        for dec in decorators:
            if not isinstance(dec, ast.Call):
                continue
            if not isinstance(dec.func, ast.Attribute):
                continue

            receiver = dec.func.value
            method_name = dec.func.attr.lower()

            # 1. Standard HTTP methods: .get, .post, .put, .delete, .patch, .options, .head
            if method_name in {"get", "post", "put", "delete", "patch", "options", "head"}:
                path_val = self._extract_path(dec)
                if path_val:
                    framework = "FastAPI"
                    if isinstance(receiver, ast.Name) and receiver.id in {"bp", "blueprint"}:
                        framework = "Flask"
                    self._record_route(path_val, method_name.upper(), framework, func_node.lineno, dec)

            # 2. Flask @app.route("/path", methods=[...])
            elif method_name == "route":
                path_val = self._extract_path(dec)
                if path_val:
                    methods = self._extract_methods(dec) or ["GET"]
                    for m in methods:
                        self._record_route(path_val, m.upper(), "Flask", func_node.lineno, dec)

            # 3. FastAPI @app.api_route("/path", methods=[...])
            elif method_name == "api_route":
                path_val = self._extract_path(dec)
                if path_val:
                    methods = self._extract_methods(dec) or ["GET"]
                    for m in methods:
                        self._record_route(path_val, m.upper(), "FastAPI", func_node.lineno, dec)

    def _record_route(self, path: str, method: str, framework: str, line: int, dec_call: ast.Call) -> None:
        self.routes.append(HttpRoute(self.ctx.rel_path, method, path, framework))
        evidence = f"@{ast.unparse(dec_call.func)}({path!r})" if hasattr(ast, "unparse") else f"@{method.lower()}({path})"
        entity = NormalizedEntity(
            entity_id=NormalizedEntity.make_id(self.ctx.service, "http_route", path, method),
            entity_type="http_route",
            service=self.ctx.service,
            identifier=path,
            file=self.ctx.rel_path,
            line=line,
            language="python",
            framework=framework,
            source="framework_annotation",
            confidence=1.0,
            evidence=evidence,
            attributes={"method": method, "path": path},
        )
        self.entities.append(entity)

    def _extract_path(self, call_node: ast.Call) -> str | None:
        if call_node.args and isinstance(call_node.args[0], ast.Constant) and isinstance(call_node.args[0].value, str):
            return call_node.args[0].value
        for kw in call_node.keywords:
            if kw.arg in {"path", "rule"} and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                return kw.value.value
        return None

    def _extract_methods(self, call_node: ast.Call) -> list[str]:
        methods = []
        for kw in call_node.keywords:
            if kw.arg == "methods":
                if isinstance(kw.value, (ast.List, ast.Tuple)):
                    for elt in kw.value.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            methods.append(elt.value)
        return methods


class PythonAstRouteAdapter(TopologyAdapter):
    """Adapter discovering HTTP endpoints via Python AST parsing."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="api.python_ast",
        name="Python AST Route Adapter",
        version="1.0.0",
        category="api",
        target_languages=("python",),
        file_extensions=(".py",),
        capabilities=("http_routes",),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        tree = ctx.get_ast()
        if tree is None:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        visitor = _PythonRouteVisitor(ctx)
        visitor.visit(tree)

        return AdapterScanResult(
            entities=visitor.entities,
            http_routes=visitor.routes,
            diagnostics=ctx.diagnostics,
        )

