"""Code AST Impact Provider wrapping CBM / SQLite graph calls and static AST fallback."""
from __future__ import annotations

import ast
import logging
import os
from pathlib import Path
from typing import Any

from ..models import (
    ConfidenceTier,
    ImpactSeverity,
    ImpactedEntity,
    ImpactWarning,
    UnifiedImpactEdge,
    UnifiedImpactQuery,
)
from .base import ImpactProvider, ProviderResult, ProviderStatus

logger = logging.getLogger(__name__)


class CodeImpactProvider(ImpactProvider):
    """Discovers upstream code callers, dependent files, and tests affected by target changes."""

    @property
    def name(self) -> str:
        return "code"

    async def analyze(self, query: UnifiedImpactQuery, context: dict[str, Any]) -> ProviderResult:
        entities: list[ImpactedEntity] = []
        edges: list[UnifiedImpactEdge] = []
        warnings: list[ImpactWarning] = []
        symbols_analyzed: list[str] = list(query.symbols)
        direct_callers: list[str] = []
        tests_affected: list[str] = []
        status = ProviderStatus.SUCCESS.value

        rpc = context.get("rpc")
        root = Path(query.workspace_root).resolve()

        try:
            # 1. Try CBM RPC analysis if available
            for file_path in query.files:
                abs_path = root / file_path if not os.path.isabs(file_path) else Path(file_path)
                rel_path = file_path.replace("\\", "/")

                if rpc is not None:
                    try:
                        cbm_params = {"file_path": str(abs_path)}
                        cbm_params.update(query.correlation)
                        cbm_res = await rpc.call("analyze_file_impact", cbm_params)
                        if isinstance(cbm_res, dict):
                            impacted_nodes = cbm_res.get("impacted_nodes", [])
                            for node in impacted_nodes:
                                node_file = node.get("file_path", "")
                                node_name = node.get("name", "")
                                node_id = f"symbol:{node_name}@{node_file}" if node_name else f"file:{node_file}"
                                is_test = "test" in node_file.lower()
                                if is_test:
                                    tests_affected.append(f"{node_file}::{node_name}" if node_name else node_file)
                                else:
                                    direct_callers.append(node_name or node_file)

                                entities.append(
                                    ImpactedEntity(
                                        id=node_id,
                                        entity_type="symbol" if node_name else "file",
                                        name=node_name or os.path.basename(node_file),
                                        path=node_file,
                                        confidence=0.85 if is_test else 1.0,
                                        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value if is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                        reason=f"Code reference to {rel_path}",
                                        evidence=f"CBM AST link from {node_file}",
                                        classification="unit_test" if is_test else "caller_symbol",
                                        direct_or_transitive="transitive" if is_test else "direct",
                                        hop_distance=1,
                                        metadata={"node": node},
                                    )
                                )
                                edges.append(
                                    UnifiedImpactEdge(
                                        source=node_id,
                                        target=f"file:{rel_path}",
                                        relationship="calls",
                                        confidence=1.0,
                                        tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                        severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                        evidence=f"CBM AST edge",
                                        classification="ast_call",
                                        hop_distance=1,
                                    )
                                )
                            continue
                    except Exception as exc:
                        logger.debug(f"CBM RPC call failed for {file_path}, falling back to static AST: {exc}")

                # 2. Static AST fallback for Python files
                if abs_path.suffix == ".py" and abs_path.is_file():
                    try:
                        text = abs_path.read_text(encoding="utf-8", errors="ignore")
                        tree = ast.parse(text)
                        file_defs: list[str] = []
                        for node in ast.walk(tree):
                            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                file_defs.append(node.name)
                                if node.name not in symbols_analyzed and (not query.symbols or node.name in query.symbols):
                                    symbols_analyzed.append(node.name)

                        # Record target symbols as confirmed entities
                        candidate_targets = [s for s in query.symbols if s] if query.symbols else file_defs
                        for sym in candidate_targets:
                            entities.append(
                                ImpactedEntity(
                                    id=f"symbol:{sym}@{rel_path}",
                                    entity_type="symbol",
                                    name=sym,
                                    path=rel_path,
                                    confidence=1.0,
                                    tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    reason=f"Target symbol defined in {rel_path}",
                                    evidence=f"Definition in {rel_path}",
                                    classification="target_definition",
                                    direct_or_transitive="direct",
                                    hop_distance=0,
                                )
                            )

                        # Bounded search across workspace files for callers
                        scanned_count = 0
                        for candidate_file in root.rglob("*.py"):
                            if scanned_count > 200:
                                break
                            if candidate_file == abs_path or any(p in candidate_file.parts for p in (".git", "venv", ".venv", "__pycache__")):
                                continue
                            scanned_count += 1
                            try:
                                cf_rel = candidate_file.relative_to(root).as_posix()
                                cf_text = candidate_file.read_text(encoding="utf-8", errors="ignore")
                                matching_syms = [s for s in candidate_targets if s and s in cf_text]
                                if matching_syms:
                                    is_test = "test" in cf_rel.lower()
                                    target_sym = matching_syms[0]

                                    caller_name = ""
                                    try:
                                        c_tree = ast.parse(cf_text)
                                        for c_node in ast.walk(c_tree):
                                            if isinstance(c_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                                for subnode in ast.walk(c_node):
                                                    if isinstance(subnode, ast.Name) and subnode.id == target_sym:
                                                        caller_name = c_node.name
                                                        break
                                                if caller_name:
                                                    break
                                    except Exception:
                                        pass

                                    caller_label = caller_name or cf_rel
                                    caller_id = f"symbol:{caller_label}@{cf_rel}"
                                    if is_test:
                                        tests_affected.append(f"{cf_rel}::{caller_label}")
                                    else:
                                        direct_callers.append(f"{cf_rel}::{caller_label}")

                                    entities.append(
                                        ImpactedEntity(
                                            id=caller_id,
                                            entity_type="symbol" if caller_name else "file",
                                            name=caller_label,
                                            path=cf_rel,
                                            confidence=0.85 if is_test else 1.0,
                                            tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value if is_test else ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                            reason=f"Syntactic reference to {target_sym} from {rel_path}",
                                            evidence=f"AST call/reference in {cf_rel}",
                                            classification="unit_test" if is_test else "caller_function",
                                            direct_or_transitive="transitive" if is_test else "direct",
                                            hop_distance=1,
                                            metadata={"target_symbol": target_sym},
                                        )
                                    )
                                    edges.append(
                                        UnifiedImpactEdge(
                                            source=caller_id,
                                            target=f"symbol:{target_sym}@{rel_path}",
                                            relationship="calls",
                                            confidence=1.0,
                                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                            severity=ImpactSeverity.MEDIUM.value if is_test else ImpactSeverity.HIGH.value,
                                            evidence=f"Function call to {target_sym}",
                                            classification="direct_call",
                                            hop_distance=1,
                                        )
                                    )
                            except Exception:
                                continue
                    except Exception as parse_err:
                        status = ProviderStatus.PARTIAL.value
                        warnings.append(
                            ImpactWarning(
                                code="AST_PARSE_WARNING",
                                message=f"Failed parsing {rel_path} for code impact: {parse_err}",
                                severity="warning",
                                entity_id=f"file:{rel_path}",
                            )
                        )
        except Exception as top_err:
            status = ProviderStatus.FAILED.value
            warnings.append(
                ImpactWarning(
                    code="CODE_PROVIDER_FAILURE",
                    message=f"CodeImpactProvider encountered fatal exception: {top_err}",
                    severity="error",
                )
            )

        return ProviderResult(
            status=status,
            entities=entities,
            edges=edges,
            warnings=warnings,
            metadata={
                "symbols_analyzed": sorted(list(set(symbols_analyzed))),
                "direct_callers": sorted(list(set(direct_callers))),
                "tests_affected": sorted(list(set(tests_affected))),
            },
        )
