"""Documentation Impact and Synchronization Engine for Pi Lite.

Identifies affected architecture documents, MCP tool references, and developer skills
when repository code changes occur, generating structured synchronization checklists
and validating documentation consistency.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
import re
from typing import Any


@dataclass
class DocumentationChecklistItem:
    """A single document evaluated for synchronization."""
    doc_path: str
    title: str
    status: str  # "updated_in_batch" | "unreviewed" | "missing" | "needs_update"
    priority: str  # "mandatory" | "recommended" | "optional"
    reason: str
    suggested_sections: list[str] = field(default_factory=list)


@dataclass
class DocumentationImpactReport:
    """Aggregated documentation impact assessment."""
    workspace: str
    changed_files: list[str]
    checklist: list[DocumentationChecklistItem]
    is_internal_pi_lite: bool
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "workspace": self.workspace,
            "changed_files": self.changed_files,
            "checklist": [asdict(item) for item in self.checklist],
            "is_internal_pi_lite": self.is_internal_pi_lite,
            "summary": self.summary,
        }


# Rules mapping code patterns to affected documentation in Pi Lite
PI_LITE_DOC_RULES: list[dict[str, Any]] = [
    {
        "pattern": r"^mcp_server/topology/adapters/data/.*\.py$",
        "docs": [
            ("docs/architecture/database_discovery.md", "Database Discovery Architecture", "mandatory", "Database adapter code or ORM extraction modified"),
            ("docs/architecture/universal_topology_engine.md", "Universal Topology Engine Specification", "mandatory", "Topology adapter subsystem expanded"),
            ("docs/microservice_topology.md", "Microservice Topology Philosophy", "recommended", "Extraction capabilities updated"),
            (".agents/skills/pi-lite-developer/SKILL.md", "Pi Lite Developer Skill", "recommended", "Developer workflow / capabilities updated"),
        ],
        "suggested_sections": ["Database Intelligence", "Supported ORMs and Dialects", "Relational Mapping"],
    },
    {
        "pattern": r"^mcp_server/topology/.*\.py$",
        "docs": [
            ("docs/architecture/universal_topology_engine.md", "Universal Topology Engine Specification", "mandatory", "Core topology engine logic or models changed"),
            ("docs/architecture/topology_engine_ownership.md", "ADR: Topology Engine Ownership", "mandatory", "Architecture decision record alignment"),
            ("docs/architecture/unified_project_intelligence.md", "ADR: Open-Source Architecture Synthesis", "recommended", "Cross-system architectural alignment"),
            ("docs/microservice_topology.md", "Microservice Topology Guide", "mandatory", "Extraction rules and constraints updated"),
            ("docs/mcp_contracts.md", "MCP Tool Contracts", "recommended", "MCP edge return schemas updated"),
            (".agents/skills/pi-lite-developer/SKILL.md", "Pi Lite Developer Skill", "recommended", "Developer guidance updated"),
        ],
        "suggested_sections": ["Normalized Data Model", "Adapter Registry", "Resource Limits", "Execution Modes"],
    },
    {
        "pattern": r"^mcp_server/topology_scanner\.py$",
        "docs": [
            ("docs/microservice_topology.md", "Microservice Topology Guide", "mandatory", "Facade or boundary constraints changed"),
            ("docs/mcp_contracts.md", "MCP Tool Contracts", "recommended", "Public API signature updated"),
        ],
        "suggested_sections": ["Backward Compatibility Facade", "Resource Limits"],
    },
    {
        "pattern": r"^mcp_server/worktree_manager\.py$",
        "docs": [
            ("docs/project-onboarding/05_git_worktree_management.md", "Worktree Management Guide", "mandatory", "Worktree isolation or safety checks modified"),
            (".agents/skills/pi-lite-developer/SKILL.md", "Pi Lite Developer Skill", "recommended", "Worktree developer workflow updated"),
        ],
        "suggested_sections": ["Four Safety Checks", "Isolation Invariants"],
    },
    {
        "pattern": r"^mcp_server/cbm_client\.py$",
        "docs": [
            ("docs/cbm_sqlite_release.md", "CBM SQLite Release Notes", "mandatory", "CBM client connection or pooling modified"),
            ("docs/project-onboarding/03_initial_indexing.md", "Initial Indexing Guide", "recommended", "Substrate initialization updated"),
        ],
        "suggested_sections": ["SQLite Substrate", "Pooling & Concurrency"],
    },
]

# Generic rules for working projects analyzed by Pi Lite
WORKING_PROJECT_DOC_RULES: list[dict[str, Any]] = [
    {
        "pattern": r"(?:models?|schema|entities|migrations)(?:/|\..*)|\.(?:sql)$",
        "docs": [
            ("README.md", "Project Overview", "recommended", "Data models or schemas changed"),
            ("docs/database.md", "Database Architecture", "recommended", "Database models or tables altered"),
            ("docs/schema.md", "Database Schema Reference", "optional", "Schema definition updated"),
        ],
        "suggested_sections": ["Data Models", "Database Schema", "Entity Relationships"],
    },
    {
        "pattern": r"(?:api|routes?|controllers?|handlers?)(?:/|\..*)",
        "docs": [
            ("README.md", "Project Overview", "recommended", "Public API endpoints modified"),
            ("docs/api.md", "API Reference", "recommended", "Endpoint signatures altered"),
            ("openapi.yaml", "OpenAPI Specification", "optional", "REST API contract updated"),
        ],
        "suggested_sections": ["API Endpoints", "Request/Response Payloads", "Authentication"],
    },
    {
        "pattern": r"(?:docker-compose|\.k8s|deploy|kubernetes).*",
        "docs": [
            ("README.md", "Project Overview", "recommended", "Deployment or container configurations changed"),
            ("docs/deployment.md", "Deployment Guide", "recommended", "Infrastructure manifests altered"),
        ],
        "suggested_sections": ["Deployment", "Environment Configuration", "Services"],
    },
]


class DocumentationImpactDetector:
    """Evaluates changed files and determines required documentation updates."""

    def __init__(self, workspace: str = "."):
        self.workspace = Path(workspace).resolve()
        self.is_internal_pi_lite = self._detect_pi_lite_workspace()

    def _detect_pi_lite_workspace(self) -> bool:
        """Determines if the workspace is Pi Lite's own repository."""
        return (self.workspace / "mcp_server" / "server.py").is_file() and (self.workspace / "docs" / "cbm_sqlite_release.md").is_file()

    def _load_project_doc_rules(self) -> list[dict[str, Any]]:
        """Loads optional project-level documentation rules from pi_lite.docs.yaml or pi_lite.policy.yaml."""
        config_candidates = [
            self.workspace / "pi_lite.docs.yaml",
            self.workspace / "pi_lite.policy.yaml",
            self.workspace / "pi_lite.yaml",
            self.workspace / ".pi_lite" / "docs.yaml",
        ]
        for cfg_file in config_candidates:
            if cfg_file.is_file():
                try:
                    import yaml
                    content = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
                    raw_rules = content.get("documentation_rules") if isinstance(content, dict) else None
                    if raw_rules is None and isinstance(content, dict):
                        raw_rules = content.get("rules")

                    if raw_rules:
                        parsed_rules: list[dict[str, Any]] = []
                        if isinstance(raw_rules, list):
                            for r in raw_rules:
                                pat = r.get("pattern", ".*")
                                docs_tuple = [
                                    (
                                        d if isinstance(d, str) else d.get("path"),
                                        (d.get("title") if isinstance(d, dict) else Path(d).stem.replace("_", " ").title()),
                                        (d.get("priority", "mandatory") if isinstance(d, dict) else "mandatory"),
                                        (d.get("reason", f"Project rule for '{pat}'") if isinstance(d, dict) else f"Project rule for '{pat}'"),
                                    )
                                    for d in r.get("docs", [])
                                ]
                                parsed_rules.append({"pattern": pat, "docs": docs_tuple})
                            return parsed_rules
                        elif isinstance(raw_rules, dict):
                            category_patterns = {
                                "api": r"(?:api|routes?|controllers?|handlers?|main|app)(?:/|\..*)",
                                "database": r"(?:models?|schema|entities|migrations)(?:/|\..*)|\.(?:sql)$",
                                "events": r"(?:publisher|subscriber|consumer|producer|events?|kafka|rabbitmq|redis)(?:/|\..*)",
                                "deployment": r"(?:docker-compose|\.k8s|deploy|kubernetes).*",
                                "monorepo": r"(?:packages|apps)(?:/|\..*)",
                                "core": r"(?:src|app|services)(?:/|\..*)",
                            }
                            for cat, doc_list in raw_rules.items():
                                pat = category_patterns.get(cat.lower(), rf"(?:{re.escape(cat)})(?:/|\..*)")
                                docs_tuple = [
                                    (
                                        d if isinstance(d, str) else d.get("path"),
                                        (d.get("title") if isinstance(d, dict) else Path(d).stem.replace("_", " ").title()),
                                        (d.get("priority", "mandatory") if isinstance(d, dict) else "mandatory"),
                                        f"Project-configured rule for '{cat}'",
                                    )
                                    for d in doc_list
                                ]
                                parsed_rules.append({"pattern": pat, "docs": docs_tuple})
                            return parsed_rules
                except Exception:
                    pass
        return []

    def _infer_existing_docs_rules(self) -> list[dict[str, Any]]:
        """Dynamically discovers existing markdown docs in the workspace and maps them to architectural triggers."""
        docs_dir = self.workspace / "docs"
        if not docs_dir.is_dir():
            return []

        rules: list[dict[str, Any]] = []
        try:
            for p in docs_dir.glob("**/*.md"):
                if not p.is_file():
                    continue
                rel_doc = str(p.relative_to(self.workspace)).replace("\\", "/")
                name_lower = p.name.lower()
                doc_title = p.stem.replace("_", " ").title()

                if any(k in name_lower for k in ("architecture", "overview", "system")):
                    rules.append({
                        "pattern": r"(?:src|app|services|routes?|models?|main)(?:/|\..*)",
                        "docs": [(rel_doc, doc_title, "mandatory", "Core architecture or service structure altered")],
                        "suggested_sections": ["Architecture", "System Overview"],
                    })
                elif any(k in name_lower for k in ("api", "endpoint", "openapi", "route")):
                    rules.append({
                        "pattern": r"(?:api|routes?|controllers?|handlers?|main|app)(?:/|\..*)",
                        "docs": [(rel_doc, doc_title, "mandatory", "API endpoints or route handlers modified")],
                        "suggested_sections": ["API Reference", "Endpoints"],
                    })
                elif any(k in name_lower for k in ("event", "messaging", "kafka", "rabbitmq", "pubsub")):
                    rules.append({
                        "pattern": r"(?:publisher|subscriber|consumer|producer|events?|kafka|rabbitmq|redis)(?:/|\..*)",
                        "docs": [(rel_doc, doc_title, "mandatory", "Event topics or messaging handlers modified")],
                        "suggested_sections": ["Event Architecture", "Topics"],
                    })
                elif any(k in name_lower for k in ("database", "schema", "model", "sql")):
                    rules.append({
                        "pattern": r"(?:models?|schema|entities|migrations)(?:/|\..*)|\.(?:sql)$",
                        "docs": [(rel_doc, doc_title, "mandatory", "Database models or schema modified")],
                        "suggested_sections": ["Database Schema", "Data Models"],
                    })
                elif any(k in name_lower for k in ("monorepo", "workspace")):
                    rules.append({
                        "pattern": r"(?:packages|apps)(?:/|\..*)",
                        "docs": [(rel_doc, doc_title, "mandatory", "Monorepo applications or shared packages altered")],
                        "suggested_sections": ["Monorepo Structure", "Workspaces"],
                    })
        except Exception:
            pass

        return rules

    def detect_impacted_docs(self, changed_files: list[str]) -> DocumentationImpactReport:
        """Analyzes a set of changed file paths and produces an impact report."""
        project_rules = self._load_project_doc_rules()
        dynamic_rules = self._infer_existing_docs_rules()
        rules = PI_LITE_DOC_RULES if self.is_internal_pi_lite else (project_rules + dynamic_rules + WORKING_PROJECT_DOC_RULES)
        matched_items: dict[str, DocumentationChecklistItem] = {}

        for file_rel in changed_files:
            clean_rel = file_rel.replace("\\", "/")
            for rule in rules:
                if re.search(rule["pattern"], clean_rel):
                    for doc_rel, title, priority, reason in rule["docs"]:
                        doc_path = self.workspace / doc_rel
                        if not doc_path.exists():
                            status = "missing"
                        elif doc_rel in changed_files:
                            status = "updated_in_batch"
                        else:
                            status = "needs_update"

                        if doc_rel not in matched_items:
                            matched_items[doc_rel] = DocumentationChecklistItem(
                                doc_path=doc_rel,
                                title=title,
                                status=status,
                                priority=priority,
                                reason=f"{reason} (triggered by {clean_rel})",
                                suggested_sections=list(rule.get("suggested_sections", [])),
                            )
                        else:
                            existing = matched_items[doc_rel]
                            if doc_rel in changed_files:
                                existing.status = "updated_in_batch"
                            if priority == "mandatory":
                                existing.priority = "mandatory"
                            for sec in rule.get("suggested_sections", []):
                                if sec not in existing.suggested_sections:
                                    existing.suggested_sections.append(sec)

        # Sort checklist: mandatory first, then recommended, then optional
        priority_order = {"mandatory": 0, "recommended": 1, "optional": 2}
        sorted_checklist = sorted(
            matched_items.values(),
            key=lambda x: (priority_order.get(x.priority, 3), x.doc_path),
        )

        mandatory_count = sum(1 for item in sorted_checklist if item.priority == "mandatory")
        summary = (
            f"Documentation Impact Assessment: {len(sorted_checklist)} documents affected "
            f"({mandatory_count} mandatory, {len(sorted_checklist) - mandatory_count} recommended/optional)."
        )

        return DocumentationImpactReport(
            workspace=str(self.workspace),
            changed_files=changed_files,
            checklist=sorted_checklist,
            is_internal_pi_lite=self.is_internal_pi_lite,
            summary=summary,
        )


class DocumentationConsistencyValidator:
    """Validates markdown link integrity and documentation presence."""

    def __init__(self, workspace: str = "."):
        self.workspace = Path(workspace).resolve()

    def validate_links(self, base_dirs: list[str] | None = None) -> list[dict[str, str]]:
        """Validates that all relative markdown links in specified directories resolve to existing files."""
        dirs = base_dirs or ["docs", ".agents/skills"]
        issues: list[dict[str, str]] = []
        link_pattern = re.compile(r"\[.*?\]\((?!http|mailto|file:|#)(.*?)\)")

        for dir_name in dirs:
            target_dir = self.workspace / dir_name
            if not target_dir.exists():
                continue

            md_files = [target_dir] if target_dir.is_file() else list(target_dir.rglob("*.md"))
            for md in md_files:
                try:
                    text = md.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                for match in link_pattern.finditer(text):
                    raw_link = match.group(1).split("#")[0].strip()
                    if not raw_link:
                        continue

                    resolved = (md.parent / raw_link).resolve()
                    if not resolved.exists():
                        issues.append({
                            "source_file": md.relative_to(self.workspace).as_posix(),
                            "link_target": raw_link,
                            "error": "Broken relative link",
                        })

        return issues
