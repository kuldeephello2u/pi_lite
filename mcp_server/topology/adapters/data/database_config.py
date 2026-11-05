"""Database Configuration and Connection Adapter.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


def sanitize_connection_url(url: str) -> str:
    """Masks username and password in connection strings to avoid credential leaks."""
    return re.sub(r"://([^/:@]+):([^/]+)@([^/:?#]+)", r"://\1:***@\3", url)


class DatabaseConfigAdapter(TopologyAdapter):
    """Adapter discovering database instances and connection relationships from configs and connection strings."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="data.database_config",
        name="Database Configuration Adapter",
        version="1.0.0",
        category="data",
        target_languages=("yaml", "python", "javascript", "typescript", "go", "rust"),
        file_extensions=(".yaml", ".yml", ".py", ".js", ".ts", ".go", ".rs"),
        capabilities=("databases", "connections"),
    )

    @property
    def descriptor(self) -> AdapterDescriptor:
        return self._DESCRIPTOR

    def scan(self, ctx: ScanContext) -> AdapterScanResult:
        text = ctx.get_text()
        if not text:
            return AdapterScanResult(diagnostics=ctx.diagnostics)

        entities: list[NormalizedEntity] = []
        relationships: list[NormalizedRelationship] = []

        svc_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)

        # 1. Connection string patterns: postgresql://, mysql://, mongodb://, sqlite:///
        conn_patterns = [
            (r"\b(?:postgresql|postgres)://(?:[^/@:]+(?::[^/@:]+)?@)?([^/:?#]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "PostgreSQL"),
            (r"\bmysql://(?:[^/@:]+(?::[^/@:]+)?@)?([^/:?#]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "MySQL"),
            (r"\bmongodb(?:\+srv)?://(?:[^/@:]+(?::[^/@:]+)?@)?([^/:?#]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "MongoDB"),
            (r"\bsqlite:///(?:[a-zA-Z0-9_./-]+/)?([a-zA-Z0-9_.-]+\.db)", "SQLite"),
        ]

        seen_dbs: set[str] = set()

        for pat, engine in conn_patterns:
            for m in re.finditer(pat, text):
                db_name = m.group(2) if m.lastindex and m.lastindex >= 2 else m.group(1)
                db_name = db_name.strip().lower()
                if db_name in seen_dbs:
                    continue
                seen_dbs.add(db_name)

                line_no = text[:m.start()].count("\n") + 1
                db_id = NormalizedEntity.make_id(ctx.service, "database", db_name)
                sanitized = sanitize_connection_url(m.group(0))

                entities.append(
                    NormalizedEntity(
                        entity_id=db_id,
                        entity_type="database",
                        service=ctx.service,
                        identifier=db_name,
                        file=ctx.rel_path,
                        line=line_no,
                        language=ctx.language,
                        framework=engine,
                        source="configuration",
                        confidence=0.9,
                        evidence=f"{engine} connection: {sanitized}",
                        attributes={
                            "engine": engine,
                            "database_name": db_name,
                            "evidence_classification": "configuration",
                            "sanitized_uri": sanitized,
                        },
                    )
                )

                relationships.append(
                    NormalizedRelationship(
                        source_id=svc_id,
                        target_id=db_id,
                        rel_type="connects_to",
                        evidence=f"Service '{ctx.service}' connects to {engine} database '{db_name}'",
                        confidence=0.9,
                        attributes={
                            "engine": engine,
                            "database": db_name,
                            "evidence_classification": "configuration",
                        },
                    )
                )

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            diagnostics=ctx.diagnostics,
        )

