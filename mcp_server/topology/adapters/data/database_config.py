"""Database Configuration and Connection Adapter.
"""
from __future__ import annotations

import re

from ...context import ScanContext
from ...models import NormalizedEntity, NormalizedRelationship
from ..base import TopologyAdapter, AdapterDescriptor, AdapterScanResult


def sanitize_sensitive_text(text: str) -> str:
    """Universal boundary scrubber: strips passwords, URIs, and tokens from any string,
    including error messages, diagnostics, exception logs, and telemetry.
    """
    if not text:
        return ""
    # 1. Mask URI authority credentials
    sanitized = re.sub(
        r"://([^/:@\s]*):([^/\s]+)@([^/:?#\s]+)",
        r"://\1:***@\3",
        text,
    )
    # 2. Mask query parameter credentials
    sanitized = re.sub(
        r"([?&](?:password|passwd|pwd|secret|token|auth_token)=)[^&\s]+",
        r"\1***",
        sanitized,
        flags=re.I,
    )
    # 3. Mask assignment-style credentials
    sanitized = re.sub(
        r"((?:password|passwd|secret|token|api_key)\s*[:=]\s*[\"']?)[^\"'\s,;]+([\"']?)",
        r"\1***\2",
        sanitized,
        flags=re.I,
    )
    return sanitized


def sanitize_connection_url(url: str) -> str:
    """Masks username, password, tokens, and query credentials to prevent security leaks."""
    return sanitize_sensitive_text(url)


class DatabaseConfigAdapter(TopologyAdapter):
    """Adapter discovering database instances and connection relationships from configs and connection strings."""

    _DESCRIPTOR = AdapterDescriptor(
        adapter_id="data.database_config",
        name="Database Configuration Adapter",
        version="1.1.0",
        category="data",
        target_languages=("yaml", "python", "javascript", "typescript", "go", "rust", "json"),
        file_extensions=(".yaml", ".yml", ".py", ".js", ".ts", ".go", ".rs", ".json", ".env"),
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

        # 1. Broad connection string patterns across database engines
        conn_patterns = [
            (r"\b(?:postgresql|postgres)://(?:[^/\s]+@)?([^/:?#\s]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "PostgreSQL"),
            (r"\bmysql://(?:[^/\s]+@)?([^/:?#\s]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "MySQL"),
            (r"(?:tcp\([^)]+\)|@tcp\([^)]+\))\s*/([a-zA-Z0-9_.-]+)", "MySQL"),
            (r"\bmongodb(?:\+srv)?://(?:[^/\s]+@)?([^/:?#\s]+)(?::\d+)?/([a-zA-Z0-9_.-]+)", "MongoDB"),
            (r"\bsqlite:///(?:[a-zA-Z0-9_./-]+/)?([a-zA-Z0-9_.-]+\.db|:memory:)", "SQLite"),
            (r"\b(?:rediss?|redis)://(?:[^/\s]+@)?([^/:?#\s]+)(?::\d+)?(?:/(\d+|[a-zA-Z0-9_.-]+))?", "Redis"),
        ]

        # Handle docker-compose manifests by mapping services to their environment configs
        is_compose = (
            ctx.rel_path.endswith((".yml", ".yaml"))
            and any(k in ctx.rel_path.lower() for k in ("docker-compose", "compose"))
        )
        if is_compose:
            try:
                import yaml
                data = yaml.safe_load(text)
                if isinstance(data, dict) and "services" in data and isinstance(data["services"], dict):
                    seen_compose_pairs: set[tuple[str, str]] = set()
                    for compose_svc_name, svc_conf in data["services"].items():
                        if not isinstance(svc_conf, dict):
                            continue
                        env_items: list[str] = []
                        env = svc_conf.get("environment")
                        if isinstance(env, dict):
                            env_items.extend(str(v) for v in env.values())
                        elif isinstance(env, list):
                            for item in env:
                                if isinstance(item, str) and "=" in item:
                                    env_items.append(item.split("=", 1)[1])
                                elif isinstance(item, str):
                                    env_items.append(item)

                        compose_text = "\n".join(env_items)
                        target_svc_id = NormalizedEntity.make_id(compose_svc_name, "service", compose_svc_name)
                        for pat, engine in conn_patterns:
                            for m in re.finditer(pat, compose_text):
                                if engine == "Redis":
                                    sub_db = m.group(2) if (m.lastindex and m.lastindex >= 2 and m.group(2)) else None
                                    if sub_db and not sub_db.isdigit():
                                        db_name = sub_db.strip().lower()
                                    else:
                                        host_target = m.group(1).replace("-", "_").strip().lower() if (m.lastindex and m.lastindex >= 1 and m.group(1)) else "redis"
                                        db_name = host_target if host_target not in ("localhost", "127.0.0.1") else "redis"
                                elif engine == "MySQL" and "@tcp" in pat:
                                    db_name = m.group(1).strip().lower() if m.lastindex and m.lastindex >= 1 else "mysql"
                                else:
                                    db_name = m.group(2) if (m.lastindex and m.lastindex >= 2 and m.group(2)) else (m.group(1) if m.lastindex and m.lastindex >= 1 and m.group(1) else engine.lower())
                                    db_name = (db_name or engine.lower()).strip().lower()

                                pair_key = (compose_svc_name, db_name)
                                if pair_key in seen_compose_pairs:
                                    continue
                                seen_compose_pairs.add(pair_key)

                                db_id = NormalizedEntity.make_id(compose_svc_name, "database", db_name)
                                sanitized = sanitize_connection_url(m.group(0))
                                entities.append(
                                    NormalizedEntity(
                                        entity_id=db_id,
                                        entity_type="database",
                                        service=compose_svc_name,
                                        identifier=db_name,
                                        file=ctx.rel_path,
                                        line=1,
                                        language=ctx.language,
                                        framework=engine,
                                        source="configuration",
                                        confidence=0.9,
                                        evidence=f"{engine} connection in compose: {sanitized}",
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
                                        source_id=target_svc_id,
                                        target_id=db_id,
                                        rel_type="connects_to",
                                        evidence=f"Service '{compose_svc_name}' connects to {engine} database '{db_name}' via compose environment",
                                        confidence=0.9,
                                        attributes={
                                            "engine": engine,
                                            "database": db_name,
                                            "evidence_classification": "configuration",
                                        },
                                    )
                                )
                    return AdapterScanResult(entities=entities, relationships=relationships, diagnostics=ctx.diagnostics)
            except Exception:
                pass

        seen_dbs: set[str] = set()

        for pat, engine in conn_patterns:
            for m in re.finditer(pat, text):
                if engine == "Redis":
                    sub_db = m.group(2) if (m.lastindex and m.lastindex >= 2 and m.group(2)) else None
                    if sub_db and not sub_db.isdigit():
                        db_name = sub_db.strip().lower()
                    else:
                        host_target = m.group(1).replace("-", "_").strip().lower() if (m.lastindex and m.lastindex >= 1 and m.group(1)) else "redis"
                        db_name = host_target if host_target not in ("localhost", "127.0.0.1") else "redis"
                elif engine == "MySQL" and "@tcp" in pat:
                    db_name = m.group(1).strip().lower() if m.lastindex and m.lastindex >= 1 else "mysql"
                else:
                    db_name = m.group(2) if (m.lastindex and m.lastindex >= 2 and m.group(2)) else (m.group(1) if m.lastindex and m.lastindex >= 1 and m.group(1) else engine.lower())
                    db_name = (db_name or engine.lower()).strip().lower()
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

        # 2. Environment variable declarations (POSTGRES_DB, MYSQL_DATABASE, MONGO_INITDB_DATABASE)
        env_patterns = [
            (r"\bPOSTGRES_DB\s*[:=]\s*[\"']?([a-zA-Z0-9_.-]+)[\"']?", "PostgreSQL"),
            (r"\bMYSQL_DATABASE\s*[:=]\s*[\"']?([a-zA-Z0-9_.-]+)[\"']?", "MySQL"),
            (r"\bMONGO_INITDB_DATABASE\s*[:=]\s*[\"']?([a-zA-Z0-9_.-]+)[\"']?", "MongoDB"),
        ]

        for env_pat, engine in env_patterns:
            for m in re.finditer(env_pat, text):
                db_name = m.group(1).strip().lower()
                if db_name in seen_dbs:
                    continue
                seen_dbs.add(db_name)

                line_no = text[:m.start()].count("\n") + 1
                db_id = NormalizedEntity.make_id(ctx.service, "database", db_name)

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
                        confidence=0.85,
                        evidence=f"{engine} environment variable: {m.group(0).strip()}",
                        attributes={
                            "engine": engine,
                            "database_name": db_name,
                            "evidence_classification": "configuration",
                        },
                    )
                )

                relationships.append(
                    NormalizedRelationship(
                        source_id=svc_id,
                        target_id=db_id,
                        rel_type="connects_to",
                        evidence=f"Service '{ctx.service}' configures {engine} database '{db_name}'",
                        confidence=0.85,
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

