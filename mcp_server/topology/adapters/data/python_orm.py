"""Python ORM Adapter for SQLAlchemy, SQLModel, and Django ORM models.
"""
from __future__ import annotations

import ast
import re

from ...context import ScanContext
from ...models import NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


def _camel_to_snake_plural(name: str) -> str:
    """Converts CamelCase model name to plural snake_case table name."""
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()
    return snake if snake.endswith("s") else snake + "s"


class PythonOrmAdapter(TopologyAdapter):
    """Adapter discovering ORM data models, table mappings, and foreign keys in Python code."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="data.python_orm",
        name="Python ORM Adapter",
        version="1.0.0",
        category="data",
        target_languages=("python",),
        file_extensions=(".py",),
        capabilities=("orm_models", "database_tables", "foreign_keys"),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def can_handle(self, ctx: ScanContext) -> bool:
        if not super().can_handle(ctx):
            return False
        text = ctx.get_text()
        return any(k in text for k in (
            "__tablename__", "ForeignKey", "models.Model", "declarative_base", "SQLModel",
            ".query(", ".add(", ".delete(", ".filter(", ".filter_by(", "select(",
        ))

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        tree = ctx.get_ast()
        if tree is None:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        svc_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)

        # Track imported names from AST
        imported_symbols: set[str] = set()
        model_imported_symbols: set[str] = set()
        excluded_classes = {
            "FastAPI", "APIRouter", "Flask", "SessionLocal", "Session", "sessionmaker",
            "scoped_session", "Engine", "Base", "Model", "Response", "Request",
            "HTTPException", "Depends", "Header", "Query", "Path", "Body", "Security",
            "CORSMiddleware", "Middleware", "Settings", "Config", "BaseSettings",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mod = (node.module or "").lower()
                is_model_mod = any(k in mod for k in ("model", "schema", "entity", "db", "table"))
                for alias in node.names:
                    sym = alias.asname or alias.name
                    imported_symbols.add(sym)
                    if is_model_mod and sym not in excluded_classes and sym[0].isupper():
                        model_imported_symbols.add(sym)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported_symbols.add(alias.asname or alias.name)

        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue

            # Check if class is an ORM model
            is_orm = False
            for base in node.bases:
                base_name = ""
                if isinstance(base, ast.Name):
                    base_name = base.id
                elif isinstance(base, ast.Attribute):
                    base_name = base.attr
                if base_name in {"Base", "Model", "SQLModel", "DeclarativeBase"}:
                    is_orm = True
                    break

            # Search for __tablename__ assignment inside class body
            table_name: str | None = None
            for item in node.body:
                if isinstance(item, ast.Assign):
                    for target in item.targets:
                        if isinstance(target, ast.Name) and target.id == "__tablename__":
                            if isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                                table_name = item.value.value.lower()
                                is_orm = True

            if not is_orm:
                continue

            # Fallback to class name if __tablename__ not explicitly defined
            is_heuristic = False
            if not table_name:
                table_name = _camel_to_snake_plural(node.name)
                is_heuristic = True

            model_id = NormalizedEntity.make_id(ctx.service, "orm_model", node.name)
            table_id = NormalizedEntity.make_id(ctx.service, "database_table", table_name)

            table_conf = 0.50 if is_heuristic else 1.0
            table_evidence = (
                f"Heuristic table name inferred from class '{node.name}' (no __tablename__)"
                if is_heuristic
                else f"__tablename__ = {table_name!r}"
            )
            table_classification = "heuristic_plural" if is_heuristic else "direct_static"
            table_tier = "inferred_contract" if is_heuristic else "confirmed_direct"

            # 1. ORM Model Entity
            entities.append(
                NormalizedEntity(
                    entity_id=model_id,
                    entity_type="orm_model",
                    service=ctx.service,
                    identifier=node.name,
                    file=ctx.rel_path,
                    line=node.lineno,
                    language="python",
                    framework="SQLAlchemy/ORM",
                    source="framework_annotation",
                    confidence=1.0,
                    evidence=f"class {node.name}(...)",
                    attributes={
                        "class_name": node.name,
                        "table_name": table_name,
                        "evidence_classification": "direct_static",
                        "is_heuristic": is_heuristic,
                    },
                )
            )

            # 2. Database Table Entity
            entities.append(
                NormalizedEntity(
                    entity_id=table_id,
                    entity_type="database_table",
                    service=ctx.service,
                    identifier=table_name,
                    file=ctx.rel_path,
                    line=node.lineno,
                    language="python",
                    framework="SQLAlchemy/ORM",
                    source="naming_heuristic" if is_heuristic else "framework_annotation",
                    confidence=table_conf,
                    evidence=table_evidence,
                    attributes={
                        "table_name": table_name,
                        "model": node.name,
                        "tier": table_tier,
                        "evidence_classification": table_classification,
                        "is_heuristic": is_heuristic,
                    },
                )
            )

            # 3. Model maps_to Table (proven by class definition)
            relationships.append(
                NormalizedRelationship(
                    source_id=model_id,
                    target_id=table_id,
                    rel_type="maps_to",
                    evidence=f"ORM model {node.name} maps to table {table_name} ({'heuristic inference' if is_heuristic else 'explicit __tablename__'})",
                    confidence=0.50 if is_heuristic else 1.0,
                    attributes={
                        "model": node.name,
                        "table": table_name,
                        "tier": table_tier,
                        "evidence_classification": table_classification,
                        "is_heuristic": is_heuristic,
                    },
                )
            )

            # 4. Look for ForeignKey references in Column fields (proven by static definitions)
            for item in node.body:
                for sub in ast.walk(item):
                    if isinstance(sub, ast.Call):
                        func_name = ""
                        if isinstance(sub.func, ast.Name):
                            func_name = sub.func.id
                        elif isinstance(sub.func, ast.Attribute):
                            func_name = sub.func.attr

                        if func_name == "ForeignKey" and sub.args:
                            first_arg = sub.args[0]
                            if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                                ref_val = first_arg.value
                                # e.g. "orders.order_id" or "customers.id"
                                if "." in ref_val:
                                    target_table, target_col = ref_val.split(".", 1)
                                    target_table = target_table.lower()
                                    target_table_id = NormalizedEntity.make_id(ctx.service, "database_table", target_table)

                                    relationships.append(
                                        NormalizedRelationship(
                                            source_id=table_id,
                                            target_id=target_table_id,
                                            rel_type="foreign_key_to",
                                            evidence=f"ForeignKey({ref_val!r})",
                                            confidence=1.0,
                                            attributes={
                                                "target_table": target_table,
                                                "target_column": target_col,
                                                "evidence_classification": "direct_static",
                                            },
                                        )
                                    )

        # 5. Distinct query callsite detection: only synthesize reads_from / writes_to when actual query expressions exist
        known_models = {e.identifier: e.attributes.get("table_name") for e in entities if e.entity_type == "orm_model"}
        read_methods = {"query", "select", "filter", "filter_by", "all", "first", "get", "find"}
        write_methods = {"add", "add_all", "delete", "create", "commit", "update"}

        # Track local model variable instantiations: e.g. cust = Customer(...) or order = Order(...)
        local_var_tables: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                call_func = node.value.func
                called_cls = ""
                if isinstance(call_func, ast.Name):
                    called_cls = call_func.id
                elif isinstance(call_func, ast.Attribute):
                    called_cls = call_func.attr
                if called_cls and called_cls not in excluded_classes:
                    if called_cls in known_models or called_cls in model_imported_symbols:
                        tbl = known_models.get(called_cls, _camel_to_snake_plural(called_cls))
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                local_var_tables[target.id] = tbl

        existing_rel_sigs = {(r.source_id, r.target_id, r.rel_type) for r in relationships}
        framework_callers = {"app", "router", "client", "request", "response"}

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                method_name = ""
                caller_name = ""
                if isinstance(node.func, ast.Attribute):
                    method_name = node.func.attr
                    if isinstance(node.func.value, ast.Name):
                        caller_name = node.func.value.id
                elif isinstance(node.func, ast.Name):
                    method_name = node.func.id

                if caller_name in framework_callers:
                    continue

                target_table = None
                matched_model = None

                if caller_name in known_models:
                    matched_model = caller_name
                    target_table = known_models[caller_name]
                elif caller_name in local_var_tables:
                    target_table = local_var_tables[caller_name]
                    matched_model = caller_name
                else:
                    for arg in node.args:
                        if isinstance(arg, ast.Name):
                            if arg.id in known_models:
                                matched_model = arg.id
                                target_table = known_models[arg.id]
                                break
                            elif arg.id in local_var_tables:
                                target_table = local_var_tables[arg.id]
                                matched_model = arg.id
                                break
                            elif arg.id in model_imported_symbols and method_name in read_methods:
                                matched_model = arg.id
                                target_table = _camel_to_snake_plural(arg.id)
                                break

                if target_table:
                    tbl_id = NormalizedEntity.make_id(ctx.service, "database_table", target_table)
                    if method_name in read_methods:
                        sig = (svc_id, tbl_id, "reads_from")
                        if sig not in existing_rel_sigs:
                            existing_rel_sigs.add(sig)
                            relationships.append(
                                NormalizedRelationship(
                                    source_id=svc_id,
                                    target_id=tbl_id,
                                    rel_type="reads_from",
                                    evidence=f"Service '{ctx.service}' executes read query against table '{target_table}' at line {node.lineno}",
                                    confidence=0.9,
                                    attributes={
                                        "model": matched_model,
                                        "table": target_table,
                                        "line": node.lineno,
                                        "evidence_classification": "query_callsite",
                                    },
                                )
                            )
                    elif method_name in write_methods:
                        sig = (svc_id, tbl_id, "writes_to")
                        if sig not in existing_rel_sigs:
                            existing_rel_sigs.add(sig)
                            relationships.append(
                                NormalizedRelationship(
                                    source_id=svc_id,
                                    target_id=tbl_id,
                                    rel_type="writes_to",
                                    evidence=f"Service '{ctx.service}' executes write query against table '{target_table}' at line {node.lineno}",
                                    confidence=0.9,
                                    attributes={
                                        "model": matched_model,
                                        "table": target_table,
                                        "line": node.lineno,
                                        "evidence_classification": "query_callsite",
                                    },
                                )
                            )

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            diagnostics=ctx.diagnostics,
        )

