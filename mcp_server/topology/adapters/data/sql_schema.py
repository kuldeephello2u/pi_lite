"""SQL Schema and DDL Adapter for relational database discovery.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


class SqlSchemaAdapter(TopologyAdapter):
    """Adapter discovering relational database tables and foreign keys from SQL DDL."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="data.sql_schema",
        name="SQL DDL Schema Adapter",
        version="1.0.0",
        category="data",
        target_languages=("sql",),
        file_extensions=(".sql",),
        capabilities=("database_tables", "foreign_keys"),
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

        # Strip SQL comments
        clean_lines = [l for l in text.splitlines() if not l.strip().startswith("--")]
        clean_text = "\n".join(clean_lines)

        # Regex finding CREATE TABLE blocks
        table_pattern = re.compile(
            r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"`']?([a-zA-Z0-9_]+)[\"`']?\s*\((?P<body>.*?)\);",
            re.I | re.S,
        )

        for match in table_pattern.finditer(clean_text):
            table_name = match.group(1).lower()
            body = match.group("body")
            line_no = clean_text[:match.start()].count("\n") + 1

            table_id = NormalizedEntity.make_id(ctx.service, "database_table", table_name)
            svc_id = NormalizedEntity.make_id(ctx.service, "service", ctx.service)

            # Table entity
            entities.append(
                NormalizedEntity(
                    entity_id=table_id,
                    entity_type="database_table",
                    service=ctx.service,
                    identifier=table_name,
                    file=ctx.rel_path,
                    line=line_no,
                    language="sql",
                    framework="SQL",
                    source="manifest",
                    confidence=1.0,
                    evidence=f"CREATE TABLE {table_name}",
                    attributes={
                        "table_name": table_name,
                        "evidence_classification": "direct_schema",
                    },
                )
            )

            # Service migrates / defines schema for this table
            relationships.append(
                NormalizedRelationship(
                    source_id=svc_id,
                    target_id=table_id,
                    rel_type="migrates",
                    evidence=f"Service '{ctx.service}' defines schema for table '{table_name}'",
                    confidence=0.9,
                    attributes={
                        "dialect": "sql",
                        "evidence_classification": "direct_schema",
                    },
                )
            )

            # Look for FOREIGN KEY constraints
            # Pattern 1: FOREIGN KEY (col) REFERENCES other_table(other_col)
            fk_pattern = re.compile(
                r"FOREIGN\s+KEY\s*\(\s*[\"`']?(\w+)[\"`']?\s*\)\s*REFERENCES\s+[\"`']?(\w+)[\"`']?\s*\(\s*[\"`']?(\w+)[\"`']?\s*\)",
                re.I,
            )
            for fk in fk_pattern.finditer(body):
                src_col = fk.group(1)
                target_table = fk.group(2).lower()
                target_col = fk.group(3)

                target_id = NormalizedEntity.make_id(ctx.service, "database_table", target_table)
                relationships.append(
                    NormalizedRelationship(
                        source_id=table_id,
                        target_id=target_id,
                        rel_type="foreign_key_to",
                        evidence=fk.group(0),
                        confidence=1.0,
                        attributes={
                            "from_column": src_col,
                            "to_column": target_col,
                            "target_table": target_table,
                            "evidence_classification": "direct_schema",
                        },
                    )
                )

            # Pattern 2: Inline REFERENCES other_table(other_col)
            inline_pattern = re.compile(
                r"[\"`']?(\w+)[\"`']?\s+[^,]+REFERENCES\s+[\"`']?(\w+)[\"`']?\s*\(\s*[\"`']?(\w+)[\"`']?\s*\)",
                re.I,
            )
            for inline in inline_pattern.finditer(body):
                src_col = inline.group(1)
                target_table = inline.group(2).lower()
                target_col = inline.group(3)

                target_id = NormalizedEntity.make_id(ctx.service, "database_table", target_table)
                # Avoid duplicate if already matched by foreign key pattern
                sig = (table_id, target_id, "foreign_key_to")
                if not any((r.source_id, r.target_id, r.rel_type) == sig for r in relationships):
                    relationships.append(
                        NormalizedRelationship(
                            source_id=table_id,
                            target_id=target_id,
                            rel_type="foreign_key_to",
                            evidence=inline.group(0),
                            confidence=0.95,
                            attributes={
                                "from_column": src_col,
                                "to_column": target_col,
                                "target_table": target_table,
                                "evidence_classification": "direct_schema",
                            },
                        )
                    )

        return AdapterScanResult(
            entities=entities,
            relationships=relationships,
            diagnostics=ctx.diagnostics,
        )

