"""Python ORM Adapter for SQLAlchemy, SQLModel, and Django ORM models.
"""
from __future__ import annotations

import ast
import re

from ...context import ScanContext
from ...models import NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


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
        return any(k in text for k in ("__tablename__", "ForeignKey", "models.Model", "declarative_base", "SQLModel"))

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        tree = ctx.get_ast()
        if tree is None:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        svc_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)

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
            if not table_name:
                table_name = node.name.lower() + "s"

            model_id = NormalizedEntity.make_id(ctx.service, "orm_model", node.name)
            table_id = NormalizedEntity.make_id(ctx.service, "database_table", table_name)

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
                    source="framework_annotation",
                    confidence=0.95,
                    evidence=f"__tablename__ = {table_name!r}",
                    attributes={
                        "table_name": table_name,
                        "model": node.name,
                        "evidence_classification": "direct_static",
                    },
                )
            )

            # 3. Model maps_to Table
            relationships.append(
                NormalizedRelationship(
                    source_id=model_id,
                    target_id=table_id,
                    rel_type="maps_to",
                    evidence=f"ORM model {node.name} maps to table {table_name}",
                    confidence=1.0,
                    attributes={
                        "model": node.name,
                        "table": table_name,
                        "evidence_classification": "direct_static",
                    },
                )
            )

            # 4. Service reads_from Table
            relationships.append(
                NormalizedRelationship(
                    source_id=svc_id,
                    target_id=table_id,
                    rel_type="reads_from",
                    evidence=f"Service '{ctx.service}' references table '{table_name}' via model '{node.name}'",
                    confidence=0.9,
                    attributes={
                        "model": node.name,
                        "evidence_classification": "query_callsite",
                    },
                )
            )

            # 5. Look for ForeignKey references in Column fields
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

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            diagnostics=ctx.diagnostics,
        )

