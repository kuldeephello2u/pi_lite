import sys
from pathlib import Path
home = Path(__file__).resolve().parents[1]
if str(home) not in sys.path:
    sys.path.insert(0, str(home))

import logging
import os
import json

os.environ["FASTMCP_SHOW_SERVER_BANNER"] = "false"
os.environ["FASTMCP_CHECK_FOR_UPDATES"] = "off"
os.environ["FASTMCP_LOG_LEVEL"] = "ERROR"

import inspect
import subprocess
from time import perf_counter
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools.function_tool import FunctionTool
from mcp_server.rpc_client import RpcClient
from mcp_server.path_translator import PathTranslator
from mcp_server.polling_verifier import PollingVerifier
from mcp_server.open_api_checker import compare_openapi_schemas, get_generated_openapi, get_online_openapi

from mcp_server.skill_sync_expert import SkillSyncExpert

from mcp_server.cbm_client import CBMClient
from mcp_server.intelligence.prediction import predict_guidance
from mcp_server.telemetry_events import TestsRunEvent
from mcp_server.working_tree_overlay import WorkingTreeOverlay

cbm = CBMClient()

def get_affected_business_concepts(root: str, file_paths: list[str]) -> list[dict]:
    """Uses the Rust pi_rust_tools binary to find which business concepts map to the given files."""
    import subprocess
    import json
    if not file_paths: return []
    scanner_bin = Path(__file__).resolve().parents[1] / "pi_rust_tools" / "target" / "release" / "pi_rust_tools"
    if not scanner_bin.exists(): return []
    try:
        res = subprocess.run([str(scanner_bin), "scan-business-logic", "--target", root], capture_output=True, text=True)
        if not res.stdout.strip(): return []
        data = json.loads(res.stdout)
        concepts = data.get("concepts", [])
    except Exception:
        return []
        
    affected = {}
    for p in file_paths:
        if not p: continue
        try:
            rel_path = os.path.relpath(p, root) if os.path.isabs(p) else p
        except ValueError:
            rel_path = p
        rel_norm = rel_path.replace("\\", "/").strip("/")
        
        for c in concepts:
            if c["title"] in affected: continue
            for f in c.get("files", []):
                f_norm = f.replace("\\", "/").strip("/")
                if rel_norm == f_norm or rel_norm.endswith(f"/{f_norm}") or f_norm.endswith(f"/{rel_norm}"):
                    affected[c["title"]] = c
                    break
    return list(affected.values())

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger("pi_lite.mcp_server")

mcp = FastMCP("pi-lite")
rpc = RpcClient()
rpc.call = cbm.execute

from mcp_server.telemetry_normalizer import (
    TelemetryNormalizationMiddleware,
    normalize_tool_arguments,
)
from mcp_server.response_presentation import (
    DEFAULT_EVIDENCE_PAGE_SIZE,
    DEFAULT_EVIDENCE_STORE,
    EvidenceAccessError,
    PresentationBudgetError,
    build_compact_file_or_symbol_impact,
    build_compact_topology_summary,
    build_unified_impact_summary_payload,
    estimate_bpe_proxy_tokens,
    format_compact_json,
    validate_presentation_options,
)

# Register scoped telemetry normalization middleware
mcp.add_middleware(TelemetryNormalizationMiddleware())

def format_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True)

def response_envelope(summary: str, data: Any, *, risk: str = "low", confidence: float = 1.0,
                       scope: str = "repo", actions: list[str] | None = None,
                       meta: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"summary": summary, "insight": {"risk": risk, "confidence": confidence, "scope": scope}, "data": data, "actions": actions or [], "meta": meta or {}}


def _presentation_error_response(
    tool_name: str,
    code: str,
    message: str,
    start: float,
    *,
    extra: dict[str, Any] | None = None,
) -> str:
    payload: dict[str, Any] = {"error": message, "error_code": code, "status": "error"}
    if extra:
        payload.update(extra)
    return format_compact_json(
        response_envelope(
            f"Error ({code}): {message}",
            payload,
            risk="medium",
            confidence=1.0,
            scope="runtime",
            meta={"tool": tool_name, "latency_ms": elapsed_ms(start)},
        )
    )


def _format_impact_tool_response(
    *,
    tool_name: str,
    summary_text: str,
    raw_data: dict[str, Any],
    risk: str,
    scope: str,
    actions: list[str],
    verbosity: str,
    max_results: int | None,
    max_output_tokens: int | None,
    start: float,
) -> str:
    """Shared presentation dispatcher preserving exact full output by default."""
    if verbosity == "full":
        rendered = format_json(
            response_envelope(
                summary_text,
                raw_data,
                risk=risk,
                confidence=0.9,
                scope=scope,
                actions=actions,
                meta={"tool": tool_name, "latency_ms": elapsed_ms(start)},
            )
        )
        if max_output_tokens is not None:
            est = estimate_bpe_proxy_tokens(rendered)
            if est > max_output_tokens:
                return _presentation_error_response(
                    tool_name,
                    "BUDGET_TOO_SMALL_FOR_FULL_MODE",
                    f"verbosity='full' requires ~{est} estimated tokens (> max_output_tokens={max_output_tokens}); request verbosity='summary'.",
                    start,
                    extra={"minimum_required_estimated_tokens": est, "requested_max_output_tokens": max_output_tokens},
                )
        return rendered

    try:
        compact_data, meta_extra = build_compact_file_or_symbol_impact(
            raw_data=raw_data,
            summary_text=summary_text,
            scope=scope,
            risk_level=risk,
            actions=actions,
            max_results=max_results,
            max_output_tokens=max_output_tokens,
        )
    except PresentationBudgetError as err:
        return _presentation_error_response(
            tool_name,
            err.code,
            str(err),
            start,
            extra={
                "minimum_required_estimated_tokens": err.minimum_required_tokens,
                "requested_max_output_tokens": err.requested_tokens,
                "token_estimator": "bpe_proxy_v1",
            },
        )
    return format_compact_json(
        response_envelope(
            summary_text,
            compact_data,
            risk=risk,
            confidence=0.9,
            scope=scope,
            actions=actions,
            meta={"tool": tool_name, "latency_ms": elapsed_ms(start), **meta_extra},
        )
    )

def root_dir() -> str:
    active_root_file = Path.home() / ".pi_lite" / "active_root"
    if active_root_file.exists():
        try:
            val = active_root_file.read_text().strip()
            if val and os.path.isdir(val):
                return val
        except Exception:
            pass
    tmp_active = Path("/tmp/.pi_lite/active_root")
    if tmp_active.exists():
        try:
            val = tmp_active.read_text().strip()
            if val and os.path.isdir(val):
                return val
        except Exception:
            pass
    return os.environ.get("PI_LITE_ROOT", os.getcwd())

def target_root(workspace: str | None = None) -> str:
    return workspace or root_dir()

def evaluate_blast_radius(path: str, root: str) -> dict:
    import yaml
    import fnmatch
    
    # Check for policy override in target workspace, then fallback to pi_lite default
    policy_paths = [
        os.path.join(root, "pi_lite.policy.yaml"),
        os.path.join(root_dir(), "pi_lite.policy.yaml")
    ]
    
    policy_data = None
    for pp in policy_paths:
        if os.path.exists(pp):
            try:
                with open(pp, "r") as f:
                    policy_data = yaml.safe_load(f)
                break
            except Exception as e:
                logger.error(f"Failed to parse policy {pp}: {e}")
                
    blast_config = policy_data.get("blast_radius", {}) if policy_data else {}
    
    # Ensure path uses forward slashes
    norm_path = path.replace("\\", "/")
    
    # Iterate through tiers to find a match
    for tier, cfg in blast_config.items():
        patterns = cfg.get("paths", [])
        for pattern in patterns:
            # Simple glob matching
            if fnmatch.fnmatch(norm_path, pattern) or fnmatch.fnmatch(norm_path, "*/" + pattern):
                return {
                    "isolation": tier,
                    "base_risk": cfg.get("base_risk", "medium"),
                    "approval_strategy": cfg.get("approval_strategy", "manual_approval_required"),
                    "confidence": 0.92,
                    "classification_reason": [f"Matched path rule: {pattern}"]
                }
                
    # Fallback default
    return {
        "isolation": "unknown",
        "base_risk": "medium",
        "approval_strategy": "manual_approval_required",
        "confidence": 0.5,
        "classification_reason": ["No matching path rule found in pi_lite.policy.yaml"]
    }

def elapsed_ms(start: float) -> float:
    return round((perf_counter() - start) * 1000, 2)

def count_field(value: Any, key: str) -> int:
    if isinstance(value, dict):
        item = value.get(key)
        if isinstance(item, int): return item
        if isinstance(item, list): return len(item)
        if isinstance(item, dict): return len(item)
    return 0


def stats_number(stats: Any, *keys: str) -> int:
    if not isinstance(stats, dict): return 0
    for key in keys:
        value = stats.get(key)
        if isinstance(value, int): return value
        if isinstance(value, float): return int(value)
    return 0

def _check_openapi_drift(root: str, topo: dict[str, Any] | None = None, signals: list[dict[str, str]] | None = None) -> None:
    """Compare committed OpenAPI schemas with offline-generated code schema to catch drifts."""
    committed_path = None
    for p in ["backend/openapi.json", "docs/openapi.json"]:
        p_abs = os.path.join(root, p)
        if os.path.exists(p_abs):
            committed_path = p_abs
            break
            
    if committed_path:
        try:
            with open(committed_path, "r", encoding="utf-8") as f:
                committed_schema = json.load(f)
            
            # Offline generated comparison
            generated_schema = get_generated_openapi(root)
            added, removed, changed = compare_openapi_schemas(committed_schema, generated_schema)
            
            # Schema drift is a hard failure!
            if added or removed or changed:
                error_msg = f"CRITICAL: OpenAPI schema drift detected!\nAdded: {added}\nRemoved: {removed}\nChanged: {changed}\nPlease regenerate/commit the schema."
                raise ValueError(error_msg)
                
            # If topology is supplied, perform frontend callsite drift warning
            if topo is not None and signals is not None:
                scanned_routes = {f"{r.get('method', '').upper()} {r.get('path', '')}" for r in topo.get("http_routes", []) if isinstance(r, dict)}
                api_paths = committed_schema.get("paths", {})
                schema_routes = set()
                for path, path_item in api_paths.items():
                    for method in path_item.keys():
                        if method.upper() in ["GET", "POST", "PUT", "DELETE", "PATCH"]:
                            schema_routes.add(f"{method.upper()} {path}")
                            
                # Warn if frontend code references stale routes or missing routes
                for r in scanned_routes:
                    if r not in schema_routes:
                        signals.append({
                            "kind": "frontend_callsite_drift",
                            "severity": "medium",
                            "message": f"Frontend callsite referencing route not defined in OpenAPI schema: {r}"
                        })
        except Exception as e:
            if isinstance(e, ValueError):
                raise e
            logger.warning(f"OpenAPI check bypassed: {e}")

async def inspect_file(path: str, agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Read and summarize a file's structure truth."""
    start = perf_counter()
    root = target_root(workspace)
    translator = PathTranslator(root)
    
    # Translate from host path to container path before calling RPC
    container_path = translator.to_container(path)
    params = {"path": container_path}
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    res = await rpc.call("inspect_file", params)
    
    # Translate container paths back to host paths recursively in returned response
    translated_res = translator.translate_object_paths(res)
    
    symbols = count_field(translated_res, "symbols")
    calls = count_field(translated_res, "outgoing_calls")
    
    # Inject affected business concepts
    affected = get_affected_business_concepts(root, [path])
    if isinstance(translated_res, dict):
        translated_res["affected_business_concepts"] = affected
    
    return format_json(response_envelope(
        f"Inspected {path}: {symbols} symbols and {calls} outgoing calls found.",
        translated_res,
        scope="file",
        actions=["Use analyze_impact for symbols with broad graph reach."] if symbols else [],
        meta={"tool": "inspect_file", "latency_ms": elapsed_ms(start)}
    ))


def detect_file_path(target: str, root: str) -> str | None:
    has_separator = "/" in target or "\\" in target
    known_extensions = (".rs", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".dart")
    has_extension = target.lower().endswith(known_extensions)
    if has_separator or has_extension:
        if os.path.isabs(target):
            return os.path.normpath(target)
        else:
            return os.path.normpath(os.path.join(root, target))
    return None


@mcp.tool()
async def analyze_impact(
    symbol: str | None = None,
    file: str | None = None,
    files: list[str] | None = None,
    verbosity: str = "full",
    max_results: int | None = None,
    max_output_tokens: int | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
) -> str:
    """Assess blast radius, impacted graph nodes, and risk score across the repository before editing a file or symbol."""
    start = perf_counter()
    try:
        validate_presentation_options(
            verbosity, max_results, max_output_tokens, allowed_modes=frozenset({"full", "summary"})
        )
    except ValueError as err:
        return _presentation_error_response("analyze_impact", "INVALID_PRESENTATION_OPTION", str(err), start)

    root = target_root(workspace)

    eff_symbol = symbol or file or (files[0] if files else None)
    if not eff_symbol:
        return format_json(response_envelope(
            "Error: Either 'symbol', 'file', or 'files' must be provided.",
            {"error": "Missing target symbol or file for impact analysis.", "status": "error"},
            risk="low",
            confidence=1.0,
            scope="runtime",
            meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)}
        ))
    symbol = eff_symbol
    
    file_path = detect_file_path(symbol, root)
    if file_path is not None:
        if not os.path.exists(file_path) or not os.path.isfile(file_path):
            overlay = WorkingTreeOverlay(root)
            status_map = await overlay.get_git_status_map_async()
            rel = os.path.relpath(file_path, root).replace("\\", "/")
            if rel in status_map and status_map[rel].is_deleted:
                return format_json(response_envelope(
                    f"Notice: File deleted in working tree; obsolete symbols removed: {symbol}",
                    {
                        "input_type": "file",
                        "normalized_path": file_path,
                        "symbols_analyzed": [],
                        "aggregate_risk_score": 0.0,
                        "impacted_nodes": [],
                        "per_symbol_summary": {},
                        "status": "DELETED",
                        "source_layer": "working_tree",
                        "warnings": [f"File {symbol} is deleted in working tree; obsolete symbols removed."]
                    },
                    risk="low",
                    confidence=1.0,
                    scope="file",
                    meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)}
                ))
            return format_json(response_envelope(
                f"Error: File path not found: {symbol}",
                {
                    "error": f"File path not found: {symbol}",
                    "status": "error"
                },
                risk="low",
                confidence=1.0,
                scope="file",
                meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)}
            ))
            
        translator = PathTranslator(root)
        container_path = translator.to_container(file_path)

        try:
            params = {"file_path": container_path}
            params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
            # [CBM MIGRATION]: Query CBM instead of Rust
            cbm_res = await rpc.call("analyze_file_impact", params)
            
            res = cbm_res # Fallback map for legacy formatting
            if not isinstance(res, dict):
                raise RuntimeError("Invalid response structure from CBM")
            res = translator.translate_object_paths(res)

            ext = os.path.splitext(file_path)[1].lower()
            separator = "." if ext == ".py" else "::"
            normalized_abs = file_path
            if normalized_abs.startswith("/"):
                normalized_abs = normalized_abs[1:]
            elif len(normalized_abs) > 1 and normalized_abs[1] == ":":
                normalized_abs = normalized_abs[2:]
                if normalized_abs.startswith("/") or normalized_abs.startswith("\\"):
                    normalized_abs = normalized_abs[1:]
            module_path = normalized_abs.replace("/", separator).replace("\\", separator)
            if ext:
                module_path = module_path[:-len(ext)]

            raw_summary = res.get("per_symbol_summary", {})
            mapped_summary = {}
            for q_id, s_data in raw_summary.items():
                if q_id.startswith(module_path + separator):
                    simple = q_id[len(module_path + separator):]
                elif q_id == module_path:
                    simple = q_id.split(separator)[-1]
                else:
                    simple = q_id.split(separator)[-1]
                mapped_summary[simple] = s_data

            symbols_analyzed = sorted(list(mapped_summary.keys()))
            all_impacted_nodes = res.get("impacted_nodes", [])

            if not symbols_analyzed:
                is_del = res.get("status") == "DELETED"
                status_msg = "File deleted in working tree; obsolete symbols removed." if is_del else f"No symbols found in file: {symbol}"
                return format_json(response_envelope(
                    f"{'Notice' if is_del else 'Warning'}: {status_msg}",
                    {
                        "input_type": "file",
                        "normalized_path": translator.translate_object_paths(container_path),
                        "symbols_analyzed": [],
                        "aggregate_risk_score": 0.0,
                        "impacted_nodes": [],
                        "per_symbol_summary": {},
                        "status": res.get("status", "COMMITTED"),
                        "source_layer": res.get("source_layer", "working_tree"),
                        "warnings": res.get("warnings") or [f"No symbols were indexed or found in {symbol}."]
                    },
                    risk="low",
                    confidence=1.0,
                    scope="file",
                    meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)}
                ))

            risk = "high" if len(all_impacted_nodes) >= 25 else "medium" if len(all_impacted_nodes) >= 8 else "low"

            paths_to_check = [node.get("file_path") for node in all_impacted_nodes if node.get("file_path")]
            if file_path: paths_to_check.append(file_path)
            affected = get_affected_business_concepts(root, paths_to_check)

            br_context_native = evaluate_blast_radius(container_path, root)

            data = {
                "input_type": "file",
                "normalized_path": translator.translate_object_paths(container_path),
                "symbols_analyzed": symbols_analyzed,
                "aggregate_risk_score": res.get("aggregate_risk_score", 0.0),
                "impacted_nodes": all_impacted_nodes,
                "per_symbol_summary": mapped_summary,
                "status": res.get("status", "COMMITTED"),
                "source_layer": res.get("source_layer", "working_tree"),
                "warnings": res.get("warnings", []),
                "affected_business_concepts": affected,
                "blast_radius": br_context_native
            }

            return _format_impact_tool_response(
                tool_name="analyze_impact",
                summary_text=f"File impact analysis for {symbol}: {len(all_impacted_nodes)} unique impacted graph objects.",
                raw_data=data,
                risk=risk,
                scope="file",
                actions=["Trace dependencies before editing this file."] if risk != "low" else [],
                verbosity=verbosity,
                max_results=max_results,
                max_output_tokens=max_output_tokens,
                start=start,
            )
        except Exception as e:
            logger.warning(f"Native analyze_file_impact failed, falling back: {e}")

        inspect_params = {"path": container_path}
        inspect_params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
        
        inspect_res = await rpc.call("inspect_file", inspect_params)
        inspect_res = translator.translate_object_paths(inspect_res)
        symbols = inspect_res.get("symbols", [])
        
        if not symbols:
            return format_json(response_envelope(
                f"Warning: No symbols found in file: {symbol}",
                {
                    "input_type": "file",
                    "normalized_path": translator.translate_object_paths(container_path),
                    "symbols_analyzed": [],
                    "aggregate_risk_score": 0.0,
                    "impacted_nodes": [],
                    "per_symbol_summary": {},
                    "warnings": [f"No symbols were indexed or found in {symbol}."]
                },
                risk="low",
                confidence=1.0,
                scope="file",
                meta={"tool": "analyze_impact", "latency_ms": elapsed_ms(start)}
            ))
            
        # Determine module path and separator
        ext = os.path.splitext(file_path)[1].lower()
        separator = "." if ext == ".py" else "::"
        
        # Build module path M
        normalized_abs = file_path
        if normalized_abs.startswith("/"):
            normalized_abs = normalized_abs[1:]
        elif len(normalized_abs) > 1 and normalized_abs[1] == ":":
            normalized_abs = normalized_abs[2:]
            if normalized_abs.startswith("/") or normalized_abs.startswith("\\"):
                normalized_abs = normalized_abs[1:]
                
        module_path = normalized_abs.replace("/", separator).replace("\\", separator)
        if ext:
            module_path = module_path[:-len(ext)]
            
        symbols_to_analyze = []
        prefix = module_path + separator
        for sym_id in symbols:
            if sym_id.startswith(prefix):
                remainder = sym_id[len(prefix):]
                if separator not in remainder:
                    symbols_to_analyze.append((sym_id, remainder))
            elif sym_id == module_path:
                simple_name = sym_id.split(separator)[-1]
                symbols_to_analyze.append((sym_id, simple_name))
                
        if not symbols_to_analyze:
            for sym_id in symbols:
                simple_name = sym_id.split(separator)[-1]
                symbols_to_analyze.append((sym_id, simple_name))
                
        all_impacted_nodes = []
        seen_impacted = set()
        per_symbol_summary = {}
        symbols_analyzed = []
        warnings = []
        
        for qualified_id, simple_name in symbols_to_analyze:
            sym_nodes = []
            sym_seen = set()
            for sym in [qualified_id, simple_name]:
                if not sym:
                    continue
                sym_params = {"symbol": sym}
                sym_params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
                sym_res = await rpc.call("analyze_impact", sym_params)
                sym_res = translator.translate_object_paths(sym_res)
                
                nodes = sym_res.get("impacted_nodes", []) or sym_res.get("nodes", []) or sym_res.get("affected", [])
                for node in nodes:
                    node_key = (node.get("symbol"), node.get("file_path"))
                    if node_key not in sym_seen:
                        sym_seen.add(node_key)
                        sym_nodes.append(node)
                    if node_key not in seen_impacted:
                        seen_impacted.add(node_key)
                        all_impacted_nodes.append(node)
            
            per_symbol_summary[simple_name] = {
                "qualified_id": qualified_id,
                "impacted_count": len(sym_nodes),
                "risk_score": sym_res.get("risk_score", 0.0) if sym_nodes else 0.0
            }
            if len(sym_nodes) == 0:
                warnings.append(f"Symbol '{simple_name}' could not be traced (0 downstream impact).")
            symbols_analyzed.append(simple_name)
            
        direct_count = sum(1 for node in all_impacted_nodes if node.get("distance") == 1)
        transitive_count = sum(1 for node in all_impacted_nodes if node.get("distance", 0) > 1)
        aggregate_risk_score = min(1.0, (direct_count * 0.15) + (transitive_count * 0.05))
        
        risk = "high" if len(all_impacted_nodes) >= 25 else "medium" if len(all_impacted_nodes) >= 8 else "low"
        
        # Inject affected business concepts
        paths_to_check = [node.get("file_path") for node in all_impacted_nodes if node.get("file_path")]
        if file_path: paths_to_check.append(file_path)
        affected = get_affected_business_concepts(root, paths_to_check)

        br_context = evaluate_blast_radius(container_path, root)
        
        data = {
            "input_type": "file",
            "normalized_path": translator.translate_object_paths(container_path),
            "symbols_analyzed": symbols_analyzed,
            "aggregate_risk_score": aggregate_risk_score,
            "impacted_nodes": all_impacted_nodes,
            "per_symbol_summary": per_symbol_summary,
            "warnings": warnings,
            "affected_business_concepts": affected,
            "blast_radius": br_context
        }
        
        return _format_impact_tool_response(
            tool_name="analyze_impact",
            summary_text=f"File impact analysis for {symbol}: {len(all_impacted_nodes)} unique impacted graph objects.",
            raw_data=data,
            risk=risk,
            scope="file",
            actions=["Trace dependencies before editing this file."] if risk != "low" else [],
            verbosity=verbosity,
            max_results=max_results,
            max_output_tokens=max_output_tokens,
            start=start,
        )

    # Keep existing symbol behavior unchanged
    params = {"symbol": symbol}; params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    res = await rpc.call("analyze_impact", params)
    
    translator = PathTranslator(root)
    translated_res = translator.translate_object_paths(res)
    
    impacted = count_field(translated_res, "impact_nodes") or count_field(translated_res, "nodes") or count_field(translated_res, "affected")
    risk = "high" if impacted >= 25 else "medium" if impacted >= 8 else "low"
    
    # Inject affected business concepts
    paths_to_check = []
    if isinstance(translated_res, dict):
        if translated_res.get("file_path"): paths_to_check.append(translated_res.get("file_path"))
        nodes = translated_res.get("impacted_nodes") or translated_res.get("nodes") or translated_res.get("impact_nodes") or []
        for n in nodes:
            if isinstance(n, dict) and n.get("file_path"): paths_to_check.append(n.get("file_path"))
    affected = get_affected_business_concepts(root, paths_to_check)
    
    br_context = evaluate_blast_radius(symbol, root)

    if isinstance(translated_res, dict):
        translated_res["affected_business_concepts"] = affected
        translated_res["blast_radius"] = br_context
    
    return _format_impact_tool_response(
        tool_name="analyze_impact",
        summary_text=f"Impact analysis for {symbol}: {impacted} impacted graph objects estimated.",
        raw_data=translated_res if isinstance(translated_res, dict) else {"result": translated_res},
        risk=risk,
        scope="symbol",
        actions=["Trace dependencies before editing this symbol."] if risk != "low" else [],
        verbosity=verbosity,
        max_results=max_results,
        max_output_tokens=max_output_tokens,
        start=start,
    )


@mcp.tool()
async def analyze_unified_impact(
    files: list[str] | None = None,
    symbols: list[str] | None = None,
    file: str | None = None,
    symbol: str | None = None,
    argument_filter: str | None = None,
    max_depth: int = 3,
    max_entities: int = 250,
    max_edges: int = 500,
    provider_timeout_seconds: float = 4.0,
    include_docs: bool = True,
    include_db: bool = True,
    include_topology: bool = True,
    include_code: bool = True,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    verbosity: str = "full",
    max_results: int | None = None,
    max_output_tokens: int | None = None,
) -> str:
    """Assess multi-domain unified impact across code AST callers, HTTP routes, RPCs, topics, database tables, and documentation."""
    start = perf_counter()
    try:
        validate_presentation_options(verbosity, max_results, max_output_tokens)
    except ValueError as err:
        return _presentation_error_response("analyze_unified_impact", "INVALID_PRESENTATION_OPTION", str(err), start)

    root = target_root(workspace)

    eff_files = list(files or [])
    if file and file not in eff_files:
        eff_files.append(file)
    eff_symbols = list(symbols or [])
    if symbol and symbol not in eff_symbols:
        eff_symbols.append(symbol)

    if not eff_files and not eff_symbols:
        return format_json(response_envelope(
            "Error: At least one target file or symbol must be provided.",
            {"error": "Missing target file or symbol for unified impact analysis.", "status": "error"},
            risk="low",
            confidence=1.0,
            scope="runtime",
            meta={"tool": "analyze_unified_impact", "latency_ms": elapsed_ms(start)}
        ))

    from .impact import UnifiedImpactEngine, UnifiedImpactQuery
    correlation = filter_correlation(agent, task_id, session_id, workspace, intent)
    query = UnifiedImpactQuery(
        files=eff_files,
        symbols=eff_symbols,
        workspace_root=root,
        argument_filter=argument_filter,
        max_depth=max_depth,
        max_entities=max_entities,
        max_edges=max_edges,
        provider_timeout_seconds=provider_timeout_seconds,
        include_docs=include_docs,
        include_db=include_db,
        include_topology=include_topology,
        include_code=include_code,
        correlation=correlation,
    )

    engine = UnifiedImpactEngine()
    context = {"rpc": rpc}
    report = await engine.analyze(query, context=context)

    translator = PathTranslator(root)
    report_dict = translator.translate_object_paths(report.to_dict())

    actions = []
    if report.risk_level in ("high", "critical"):
        actions.append("High blast radius detected: review impacted API routes and database tables before modifying.")
    if report.is_partial:
        actions.append("Partial analysis returned due to provider degradation: inspect warnings.")
    if report.truncated:
        actions.append("Impact graph truncated to resource budget: narrow target query.")
    if getattr(report, "answerability", None) == "PARTIAL_DYNAMIC_GAP":
        actions.append("Dynamic dispatch gap: review unresolved_callsites for unverified dynamic arguments.")
    if any(w.get("code") == "MANDATORY_DOC_DRIFT" for w in report.warnings):
        actions.append("Mandatory documentation out of sync: update required docs in change set.")

    if verbosity == "full":
        rendered = format_json(response_envelope(
            report.summary,
            report_dict,
            risk=report.risk_level,
            confidence=0.95,
            scope="repo",
            actions=actions,
            meta={"tool": "analyze_unified_impact", "latency_ms": elapsed_ms(start)}
        ))
        if max_output_tokens is not None:
            est = estimate_bpe_proxy_tokens(rendered)
            if est > max_output_tokens:
                return _presentation_error_response(
                    "analyze_unified_impact",
                    "BUDGET_TOO_SMALL_FOR_FULL_MODE",
                    f"verbosity='full' requires ~{est} estimated tokens (> max_output_tokens={max_output_tokens}); request verbosity='summary'.",
                    start,
                    extra={"minimum_required_estimated_tokens": est, "requested_max_output_tokens": max_output_tokens},
                )
        return rendered

    try:
        compact_data, meta_extra = build_unified_impact_summary_payload(
            report_dict=report_dict,
            summary_text=report.summary,
            workspace_root=root,
            risk_level=report.risk_level,
            actions=actions,
            verbosity=verbosity,
            max_results=max_results,
            max_output_tokens=max_output_tokens,
            session_id=session_id,
        )
    except PresentationBudgetError as err:
        return _presentation_error_response(
            "analyze_unified_impact",
            err.code,
            str(err),
            start,
            extra={
                "minimum_required_estimated_tokens": err.minimum_required_tokens,
                "requested_max_output_tokens": err.requested_tokens,
                "token_estimator": "bpe_proxy_v1",
            },
        )

    return format_compact_json(response_envelope(
        report.summary,
        compact_data,
        risk=report.risk_level,
        confidence=0.95,
        scope="repo",
        actions=actions,
        meta={"tool": "analyze_unified_impact", "latency_ms": elapsed_ms(start), **meta_extra},
    ))


@mcp.tool()
async def get_impact_evidence(
    evidence_ref: str,
    cursor: str | None = None,
    page_size: int = DEFAULT_EVIDENCE_PAGE_SIZE,
    relationship: str | None = None,
    min_confidence: float | None = None,
    workspace: str | None = None,
    session_id: str | None = None,
) -> str:
    """Retrieve deterministic, generation-verified paginated impact edges referenced by a compact summary response."""
    start = perf_counter()
    env_allowed = os.environ.get("PI_LITE_ALLOWED_ROOT")
    allowed_roots = (env_allowed,) if env_allowed else None
    caller_root = target_root(workspace)
    try:
        page_payload = DEFAULT_EVIDENCE_STORE.fetch_page(
            evidence_ref=evidence_ref,
            cursor=cursor,
            page_size=page_size,
            relationship=relationship,
            min_confidence=min_confidence,
            workspace=caller_root,
            raw_workspace_arg=workspace,
            session_id=session_id,
            allowed_workspace_roots=allowed_roots,
        )
    except EvidenceAccessError as err:
        return _presentation_error_response("get_impact_evidence", err.code, str(err), start)

    page_info = page_payload["page"]
    summary_msg = (
        f"Retrieved {page_info['returned']} of {page_info['total_eligible']} verified impact edges "
        f"(offset={page_info['offset']}, has_more={page_info['has_more']})."
    )
    return format_compact_json(
        response_envelope(
            summary_msg,
            page_payload,
            risk="low",
            confidence=1.0,
            scope="repo",
            meta={
                "tool": "get_impact_evidence",
                "latency_ms": elapsed_ms(start),
                "verbosity": "evidence",
            },
        )
    )


@mcp.tool()
async def trace_dependencies(symbol: str, depth: int = 3, agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Trace dependency paths, callers, and downstream relationships for a symbol across the graph up to a specified depth."""
    start = perf_counter()
    bounded_depth = max(1, min(int(depth), 8))
    root = target_root(workspace)
    
    file_path = detect_file_path(symbol, root)
    if file_path is not None:
        if not os.path.exists(file_path) or not os.path.isfile(file_path):
            overlay = WorkingTreeOverlay(root)
            status_map = await overlay.get_git_status_map_async()
            rel = os.path.relpath(file_path, root).replace("\\", "/")
            if rel in status_map and status_map[rel].is_deleted:
                return format_json(response_envelope(
                    f"Notice: File deleted in working tree; obsolete symbols removed: {symbol}",
                    {
                        "input_type": "file",
                        "normalized_path": file_path,
                        "file_level_dependency_summary": {
                            "symbols_analyzed": [],
                            "total_dependencies": 0
                        },
                        "per_symbol_dependency_traces": {},
                        "union_dependencies": [],
                        "status": "DELETED",
                        "source_layer": "working_tree",
                        "warnings": [f"File {symbol} is deleted in working tree; obsolete symbols removed."]
                    },
                    risk="low",
                    confidence=1.0,
                    scope="file",
                    meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
                ))
            return format_json(response_envelope(
                f"Error: File path not found: {symbol}",
                {
                    "error": f"File path not found: {symbol}",
                    "status": "error"
                },
                risk="low",
                confidence=1.0,
                scope="file",
                meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
            ))
            
        translator = PathTranslator(root)
        container_path = translator.to_container(file_path)

        try:
            params = {"file_path": container_path, "function_name": symbol, "direction": "both"}
            params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
            # [CBM MIGRATION]: Query CBM instead of Rust
            res = await rpc.call("trace_file_dependencies", params)
            if not isinstance(res, dict):
                raise RuntimeError("Invalid response structure from CBM")
            res = translator.translate_object_paths(res)

            ext = os.path.splitext(file_path)[1].lower()
            separator = "." if ext == ".py" else "::"
            normalized_abs = file_path
            if normalized_abs.startswith("/"):
                normalized_abs = normalized_abs[1:]
            elif len(normalized_abs) > 1 and normalized_abs[1] == ":":
                normalized_abs = normalized_abs[2:]
                if normalized_abs.startswith("/") or normalized_abs.startswith("\\"):
                    normalized_abs = normalized_abs[1:]
            module_path = normalized_abs.replace("/", separator).replace("\\", separator)
            if ext:
                module_path = module_path[:-len(ext)]

            raw_traces = res.get("per_symbol_dependency_traces", {})
            mapped_traces = {}
            for q_id, deps in raw_traces.items():
                if q_id.startswith(module_path + separator):
                    simple = q_id[len(module_path + separator):]
                elif q_id == module_path:
                    simple = q_id.split(separator)[-1]
                else:
                    simple = q_id.split(separator)[-1]
                mapped_traces[simple] = deps

            symbols_analyzed = sorted(list(mapped_traces.keys()))
            union_deps = res.get("union_dependencies", [])

            if not symbols_analyzed:
                is_del = res.get("status") == "DELETED"
                status_msg = "File deleted in working tree; obsolete symbols removed." if is_del else f"No symbols found in file: {symbol}"
                return format_json(response_envelope(
                    f"{'Notice' if is_del else 'Warning'}: {status_msg}",
                    {
                        "input_type": "file",
                        "normalized_path": translator.translate_object_paths(container_path),
                        "file_level_dependency_summary": {
                            "symbols_analyzed": [],
                            "total_dependencies": 0
                        },
                        "per_symbol_dependency_traces": {},
                        "union_dependencies": [],
                        "status": res.get("status", "COMMITTED"),
                        "source_layer": res.get("source_layer", "working_tree"),
                        "warnings": res.get("warnings") or [f"No symbols were indexed or found in {symbol}."]
                    },
                    risk="low",
                    confidence=1.0,
                    scope="file",
                    meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
                ))

            data = {
                "input_type": "file",
                "normalized_path": translator.translate_object_paths(container_path),
                "file_level_dependency_summary": {
                    "symbols_analyzed": symbols_analyzed,
                    "total_dependencies": len(union_deps)
                },
                "per_symbol_dependency_traces": mapped_traces,
                "union_dependencies": union_deps,
                "status": res.get("status", "COMMITTED"),
                "source_layer": res.get("source_layer", "working_tree"),
                "warnings": res.get("warnings", [])
            }

            graph_count = len(union_deps)
            return format_json(response_envelope(
                f"Traced dependencies for file {symbol} to depth {bounded_depth}: {graph_count} union nodes returned.",
                data,
                risk="medium" if graph_count >= 25 else "low",
                confidence=0.9,
                scope="file",
                actions=["Depth was bounded to protect the hot query path."] if bounded_depth != depth else [],
                meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
            ))
        except Exception as e:
            logger.warning(f"Native trace_file_dependencies failed, falling back: {e}")

        inspect_params = {"path": container_path}
        inspect_params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
        
        inspect_res = await rpc.call("inspect_file", inspect_params)
        inspect_res = translator.translate_object_paths(inspect_res)
        symbols = inspect_res.get("symbols", [])
        
        if not symbols:
            return format_json(response_envelope(
                f"Warning: No symbols found in file: {symbol}",
                {
                    "input_type": "file",
                    "normalized_path": translator.translate_object_paths(container_path),
                    "file_level_dependency_summary": {
                        "symbols_analyzed": [],
                        "total_dependencies": 0
                    },
                    "per_symbol_dependency_traces": {},
                    "union_dependencies": [],
                    "warnings": [f"No symbols were indexed or found in {symbol}."]
                },
                risk="low",
                confidence=1.0,
                scope="file",
                meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
            ))
            
        # Determine module path and separator
        ext = os.path.splitext(file_path)[1].lower()
        separator = "." if ext == ".py" else "::"
        
        # Build module path M
        normalized_abs = file_path
        if normalized_abs.startswith("/"):
            normalized_abs = normalized_abs[1:]
        elif len(normalized_abs) > 1 and normalized_abs[1] == ":":
            normalized_abs = normalized_abs[2:]
            if normalized_abs.startswith("/") or normalized_abs.startswith("\\"):
                normalized_abs = normalized_abs[1:]
                
        module_path = normalized_abs.replace("/", separator).replace("\\", separator)
        if ext:
            module_path = module_path[:-len(ext)]
            
        symbols_to_analyze = []
        prefix = module_path + separator
        for sym_id in symbols:
            if sym_id.startswith(prefix):
                remainder = sym_id[len(prefix):]
                if separator not in remainder:
                    symbols_to_analyze.append((sym_id, remainder))
            elif sym_id == module_path:
                simple_name = sym_id.split(separator)[-1]
                symbols_to_analyze.append((sym_id, simple_name))
                
        if not symbols_to_analyze:
            for sym_id in symbols:
                simple_name = sym_id.split(separator)[-1]
                symbols_to_analyze.append((sym_id, simple_name))
                
        import asyncio
        union_dependencies = set()
        per_symbol_dependency_traces = {}
        symbols_analyzed = []
        warnings = []
        
        sem = asyncio.Semaphore(10)
        
        async def analyze_single_symbol(qualified_id: str, simple_name: str) -> tuple[str, list[str], list[str]]:
            sym_deps = set()
            local_warnings = []
            async with sem:
                for sym in [qualified_id, simple_name]:
                    if not sym:
                        continue
                    sym_params = {"symbol": sym, "depth": bounded_depth}
                    sym_params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
                    try:
                        sym_res = await rpc.call("query_symbol_graph", sym_params)
                        sym_res = translator.translate_object_paths(sym_res)
                        graph_nodes = sym_res.get("graph", [])
                        for node in graph_nodes:
                            sym_deps.add(node)
                    except Exception as e:
                        local_warnings.append(f"Failed to trace symbol '{simple_name}' (via '{sym}'): {e}")
            
            deps_list = sorted(list(sym_deps))
            if not deps_list and not local_warnings:
                local_warnings.append(f"Symbol '{simple_name}' could not be traced (0 dependencies).")
            return simple_name, deps_list, local_warnings

        tasks = [analyze_single_symbol(q_id, s_name) for q_id, s_name in symbols_to_analyze]
        results = await asyncio.gather(*tasks)
        
        for simple_name, deps_list, local_warnings in results:
            per_symbol_dependency_traces[simple_name] = deps_list
            for dep in deps_list:
                union_dependencies.add(dep)
            warnings.extend(local_warnings)
            symbols_analyzed.append(simple_name)
            
        data = {
            "input_type": "file",
            "normalized_path": translator.translate_object_paths(container_path),
            "file_level_dependency_summary": {
                "symbols_analyzed": symbols_analyzed,
                "total_dependencies": len(union_dependencies)
            },
            "per_symbol_dependency_traces": per_symbol_dependency_traces,
            "union_dependencies": sorted(list(union_dependencies)),
            "warnings": warnings
        }
        
        graph_count = len(union_dependencies)
        return format_json(response_envelope(
            f"Traced dependencies for file {symbol} to depth {bounded_depth}: {graph_count} union nodes returned.",
            data,
            risk="medium" if graph_count >= 25 else "low",
            confidence=0.9,
            scope="file",
            actions=["Depth was bounded to protect the hot query path."] if bounded_depth != depth else [],
            meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
        ))

    # Keep existing symbol behavior unchanged
    translator = PathTranslator(root)
    params = {"symbol": symbol, "depth": bounded_depth}; params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    res = await rpc.call("query_symbol_graph", params)
    
    translated_res = translator.translate_object_paths(res)
    
    graph_count = count_field(translated_res, "graph")
    return format_json(response_envelope(
        f"Traced dependencies for {symbol} to depth {bounded_depth}: {graph_count} nodes returned.",
        translated_res,
        risk="medium" if graph_count >= 25 else "low",
        confidence=0.9,
        scope="symbol",
        actions=["Depth was bounded to protect the hot query path."] if bounded_depth != depth else [],
        meta={"tool": "trace_dependencies", "latency_ms": elapsed_ms(start), "requested_depth": depth, "bounded_depth": bounded_depth}
    ))

@mcp.tool()
async def status(agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Check the operational status and metrics of the deterministic X-ray engine."""
    start = perf_counter(); params = filter_correlation(agent, task_id, session_id, workspace, intent)
    res = await rpc.call("get_operational_stats", params)
    
    root = target_root(workspace)
    translator = PathTranslator(root)
    translated_res = translator.translate_object_paths(res)
    
    return format_json(response_envelope("Pi Lite runtime status and graph metrics retrieved.", translated_res, scope="runtime", meta={"tool": "status", "latency_ms": elapsed_ms(start)}))

@mcp.tool()
async def check_architecture(agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Analyze high-level architecture shape, service topology, and graph health."""
    start = perf_counter(); params = filter_correlation(agent, task_id, session_id, workspace, intent)
    stats = await rpc.call("get_operational_stats", params)
    topo_params = {"root": target_root(workspace)}; topo_params.update(params)
    topo = await rpc.call("scan_topology", topo_params)
    root = target_root(workspace)
    try:
        from .topology_scanner import scan_service_topology
        edge_topo = scan_service_topology(root_path=root, mode="cached")
        if isinstance(topo, dict) and isinstance(edge_topo, dict):
            for k in ("entities", "relationships", "diagnostics", "metrics"):
                if k in edge_topo and k not in topo:
                    topo[k] = edge_topo[k]
    except Exception:
        pass
    
    translator = PathTranslator(root)
    stats = translator.translate_object_paths(stats)
    topo = translator.translate_object_paths(topo)
    
    node_count = stats_number(stats, "graph_nodes", "node_count", "nodes"); edge_count = stats_number(stats, "graph_edges", "edge_count", "edges")
    service_count = len(topo.get("services", [])) if isinstance(topo, dict) else 0; route_count = len(topo.get("http_routes", [])) if isinstance(topo, dict) else 0; rpc_count = len(topo.get("proto_rpcs", [])) if isinstance(topo, dict) else 0; topic_count = len(topo.get("topics", [])) if isinstance(topo, dict) else 0; deployment_count = len(topo.get("deployments", [])) if isinstance(topo, dict) else 0; api_schema_count = len(topo.get("api_schemas", [])) if isinstance(topo, dict) else 0; route_schema_count = len(topo.get("route_schemas", [])) if isinstance(topo, dict) else 0; ws_message_count = len(topo.get("websocket_messages", [])) if isinstance(topo, dict) else 0; file_fact_count = len(topo.get("file_facts", [])) if isinstance(topo, dict) else 0
    density = round(edge_count / node_count, 3) if node_count else 0; signals: list[dict[str, str]] = []
    
    if node_count == 0: signals.append({"kind": "empty_graph", "severity": "high", "message": "No graph nodes are indexed yet."})
    if density > 8: signals.append({"kind": "dense_graph", "severity": "medium", "message": "Graph density is high; inspect coupling hotspots."})
    if service_count > 1 and route_count + rpc_count + topic_count == 0: signals.append({"kind": "service_boundary_unclear", "severity": "medium", "message": "Services were inferred but no API/RPC/topic contracts were detected."})
    if isinstance(topo, dict) and topo.get("truncated"): signals.append({"kind": "topology_scan_truncated", "severity": "medium", "message": "Topology scan reached its file budget."})
    
    # ------------------ OpenAPI Ingestion & Drift Integration ------------------
    _check_openapi_drift(root, topo=topo, signals=signals)
    # --------------------------------------------------------------------------
    
    risk = "high" if any(s["severity"] == "high" for s in signals) else "medium" if signals else "low"
    data = {"graph": {"nodes": node_count, "edges": edge_count, "density": density}, "topology": {"services": service_count, "http_routes": route_count, "api_schemas": api_schema_count, "route_schemas": route_schema_count, "websocket_messages": ws_message_count, "file_facts": file_fact_count, "proto_rpcs": rpc_count, "topics": topic_count, "deployments": deployment_count, "files_scanned": topo.get("files_scanned", 0) if isinstance(topo, dict) else 0, "truncated": bool(topo.get("truncated")) if isinstance(topo, dict) else False, "cached": bool(topo.get("cached")) if isinstance(topo, dict) else False}, "signals": signals, "runtime": stats}
    return format_json(response_envelope(f"Architecture check: {node_count} graph nodes, {edge_count} edges, {service_count} services, {len(signals)} signals.", data, risk=risk, confidence=0.85, scope="repo", actions=[s["message"] for s in signals], meta={"tool": "check_architecture", "latency_ms": elapsed_ms(start), "topology_source": "universal_topology_engine", "topology_root": target_root(workspace)}))

@mcp.tool()
async def scan_topology(
    mode: str = "full",
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    verbosity: str = "full",
    max_results: int | None = None,
    max_output_tokens: int | None = None,
) -> str:
    """Extract microservice topology: HTTP routes, RPCs, topics, databases, and deployments."""
    start = perf_counter()
    try:
        validate_presentation_options(
            verbosity, max_results, max_output_tokens, allowed_modes=frozenset({"full", "summary"})
        )
    except ValueError as err:
        return _presentation_error_response("scan_topology", "INVALID_PRESENTATION_OPTION", str(err), start)

    root = target_root(workspace)
    
    from .topology_scanner import scan_service_topology
    try:
        topo = scan_service_topology(root_path=root, mode=mode)
    except Exception as exc:
        logger.warning(f"UniversalTopologyEngine scan failed, falling back to CBM: {exc}")
        params = {"root": root}
        params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
        topo = await rpc.call("scan_topology", params)
    
    translator = PathTranslator(root)
    topo = translator.translate_object_paths(topo)

    # ------------------ OpenAPI Ingestion & Drift Integration ------------------
    _check_openapi_drift(root, topo=topo)
    # --------------------------------------------------------------------------

    services = len(topo.get("services", [])) if isinstance(topo, dict) else 0
    routes = len(topo.get("http_routes", [])) if isinstance(topo, dict) else 0
    entities = len(topo.get("entities", [])) if isinstance(topo, dict) else 0
    relationships = len(topo.get("relationships", [])) if isinstance(topo, dict) else 0
    topo_summary_msg = f"Scanned topology via Universal Engine: {services} services, {routes} HTTP routes, {entities} entities, and {relationships} relationships."
    topo_actions = ["Topology scan reached its file or byte budget; narrow search path if needed."] if isinstance(topo, dict) and topo.get("truncated") else []

    if verbosity == "summary" and isinstance(topo, dict):
        try:
            compact_topo, meta_extra = build_compact_topology_summary(
                topo=topo,
                summary_text=topo_summary_msg,
                actions=topo_actions,
                max_results=max_results,
                max_output_tokens=max_output_tokens,
            )
        except PresentationBudgetError as err:
            return _presentation_error_response(
                "scan_topology",
                err.code,
                str(err),
                start,
                extra={
                    "minimum_required_estimated_tokens": err.minimum_required_tokens,
                    "requested_max_output_tokens": err.requested_tokens,
                    "token_estimator": "bpe_proxy_v1",
                },
            )
        return format_compact_json(response_envelope(
            topo_summary_msg,
            compact_topo,
            risk="medium" if topo.get("truncated") else "low",
            confidence=0.95,
            scope="repo",
            actions=topo_actions,
            meta={"tool": "scan_topology", "latency_ms": elapsed_ms(start), "source": "universal_topology_engine", "mode": mode, "topology_root": root, **meta_extra},
        ))

    # ------------------ Prevent Massive JSON EOF Crashes ----------------------
    if isinstance(topo, dict):
        for heavy_key in ("entities", "relationships", "http_routes", "proto_rpcs", "topics", "deployments"):
            if isinstance(topo.get(heavy_key), list) and len(topo[heavy_key]) > 50:
                topo[f"{heavy_key}_total"] = len(topo[heavy_key])
                topo[heavy_key] = topo[heavy_key][:50]
    # --------------------------------------------------------------------------

    rendered = format_json(response_envelope(
        topo_summary_msg,
        topo,
        risk="medium" if isinstance(topo, dict) and topo.get("truncated") else "low",
        confidence=0.95,
        scope="repo",
        actions=topo_actions,
        meta={"tool": "scan_topology", "latency_ms": elapsed_ms(start), "source": "universal_topology_engine", "mode": mode, "topology_root": root}
    ))
    if max_output_tokens is not None:
        est = estimate_bpe_proxy_tokens(rendered)
        if est > max_output_tokens:
            return _presentation_error_response(
                "scan_topology",
                "BUDGET_TOO_SMALL_FOR_FULL_MODE",
                f"verbosity='full' requires ~{est} estimated tokens (> max_output_tokens={max_output_tokens}); request verbosity='summary'.",
                start,
                extra={"minimum_required_estimated_tokens": est, "requested_max_output_tokens": max_output_tokens},
            )
    return rendered

async def get_topology_summary(agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Get a lightweight signal-only summary of the topology."""
    start = perf_counter()
    from dashboard.summary import build_topology_summary
    res = build_topology_summary()
    
    root = target_root(workspace)
    translator = PathTranslator(root)
    res = translator.translate_object_paths(res)
    
    return format_json(response_envelope("Lightweight topology summary retrieved.", res, scope="repo", meta={"tool": "get_topology_summary", "latency_ms": elapsed_ms(start)}))

@mcp.tool()
async def trace_service_flow(service: str, agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Trace dependencies and flow for a specific service."""
    start = perf_counter()
    root = target_root(workspace)
    params = {"root": root, "service": service}
    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    
    rpc_flow = None
    try:
        rpc_flow = await rpc.call("trace_service_flow", params)
    except Exception as exc:
        logger.debug(f"RPC trace_service_flow call offline or skipped: {exc}")

    from .topology_scanner import trace_service_dependencies
    try:
        edge_flow = trace_service_dependencies(root_path=root, service=service)
    except Exception as exc:
        logger.warning(f"UniversalTopologyEngine trace_service_dependencies failed: {exc}")
        edge_flow = {}

    flow: dict[str, Any] = {}
    if isinstance(rpc_flow, dict):
        flow.update(rpc_flow)
    if isinstance(edge_flow, dict):
        for k, v in edge_flow.items():
            if k not in flow or not flow[k]:
                flow[k] = v
            elif isinstance(flow[k], list) and isinstance(v, list):
                existing_reprs = {json.dumps(x, sort_keys=True) for x in flow[k]}
                for item in v:
                    item_repr = json.dumps(item, sort_keys=True)
                    if item_repr not in existing_reprs:
                        flow[k].append(item)
    if not flow.get("service"):
        flow["service"] = service

    translator = PathTranslator(root)
    flow = translator.translate_object_paths(flow)
    
    related = sum(len(flow.get(key, [])) for key in ("deployments", "http_routes", "proto_rpcs", "topics")) if isinstance(flow, dict) else 0
    return format_json(response_envelope(
        f"Service flow for {service}: {related} related topology objects found via Universal Engine.",
        flow,
        risk="medium" if related >= 20 else "low",
        confidence=0.95,
        scope="service",
        actions=["Run scan_topology for repository-wide context."] if related == 0 else [],
        meta={"tool": "trace_service_flow", "latency_ms": elapsed_ms(start), "source": "universal_topology_engine", "topology_root": root}
    ))

@mcp.tool()
async def record_outcome(
    event: str | None = None,
    tool: str | None = None,
    success: bool = True,
    outcome: str | None = None,
    status: str | None = None,
    category: str | None = None,
    details: str | None = None,
    polling_check: dict[str, Any] | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    files_changed: int | None = None,
    initial_plan: list[str] | None = None,
    final_plan: list[str] | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record an agent outcome or task event for telemetry correlation.

    Supports flexible arguments: accepts 'outcome' ('SUCCESS'/'FAILURE') or 'status'
    as aliases for event/success, and automatically captures 'category' and 'details'.
    """
    start = perf_counter()
    root = target_root(workspace)
    translator = PathTranslator(root)

    extra = dict(extra_telemetry) if extra_telemetry else {}

    # Normalize outcome and status aliases
    if outcome is not None:
        outcome_str = str(outcome).strip()
        outcome_upper = outcome_str.upper()
        if outcome_upper in ("SUCCESS", "PASSED", "TRUE", "OK"):
            success = True
            if not event:
                event = category or "task_completed"
        elif outcome_upper in ("FAILURE", "FAILED", "FALSE", "ERROR"):
            success = False
            if not event:
                event = category or "task_failed"
        else:
            if not event:
                event = outcome_str
        extra["outcome"] = outcome

    if status is not None:
        status_str = str(status).strip()
        status_upper = status_str.upper()
        if status_upper in ("SUCCESS", "PASSED", "TRUE", "OK"):
            success = True
            if not event:
                event = category or "task_completed"
        elif status_upper in ("FAILURE", "FAILED", "FALSE", "ERROR"):
            success = False
            if not event:
                event = category or "task_failed"
        else:
            if not event:
                event = status_str
        extra["status"] = status

    if category is not None:
        extra["category"] = category
    if details is not None:
        extra["details"] = details

    if not event:
        event = category or "task_completed"

    if polling_check:
        # Computes success internally, ignoring any success argument passed by the client
        verifier = PollingVerifier(translator)
        poll_res = verifier.run_polling_verification(polling_check)
        success = poll_res["success"]
        params = {"event": event, "tool": tool, "success": success, "polling_results": poll_res}
    else:
        params = {"event": event, "tool": tool, "success": success}

    if files_changed is not None:
        params["files_changed"] = files_changed
    if initial_plan is not None:
        params["initial_plan"] = initial_plan
    if final_plan is not None:
        params["final_plan"] = final_plan
    if extra:
        for k, v in extra.items():
            if v is not None:
                params[k] = v

    params.update(filter_correlation(agent, task_id, session_id, workspace, intent))
    res = await rpc.call("record_outcome", params)

    if polling_check:
        res["polling_results"] = poll_res

    return format_json(response_envelope(
        f"Recorded agent event: {event} (Success: {success})",
        res,
        scope="runtime",
        meta={"tool": "record_outcome", "latency_ms": elapsed_ms(start)}
    ))

async def _record_helper(event: str, success: bool, agent: str, task_id: str | None, session_id: str | None, workspace: str | None, intent: str | None, files_changed: int | None = None, extra_telemetry: dict[str, Any] | None = None) -> str:
    params = {"event": event, "success": success, "agent": agent, "task_id": task_id, "session_id": session_id, "workspace": workspace, "intent": intent}
    if files_changed is not None:
        params["files_changed"] = files_changed
    if extra_telemetry:
        params["extra_telemetry"] = extra_telemetry
    return await record_outcome(**params)

SUPPORTED_MODES = {"DEV", "LISTING", "REVIEW"}

@mcp.tool()
async def task_started(
    objective: str | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    mode: str | None = None,
    category: str | None = None,
    title: str | None = None,
    name: str | None = None,
    task: str | None = None,
    description: str | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record task initiation with intent, objective, active operating mode (DEV, LISTING, REVIEW), and category."""
    if mode is not None:
        norm_mode = mode.strip().upper()
        if norm_mode not in SUPPORTED_MODES:
            raise ValueError(f"Invalid mode '{mode}'. Supported modes are: {', '.join(sorted(SUPPORTED_MODES))}")
        mode = norm_mode

    # Map aliases for intent
    final_intent = intent or objective or title or name or task or description
    extra: dict[str, Any] = dict(extra_telemetry) if extra_telemetry else {}
    if mode is not None:
        extra["mode"] = mode
    if category is not None:
        extra["category"] = category
    if title is not None:
        extra["title"] = title
    if name is not None:
        extra["name"] = name
    if task is not None:
        extra["task"] = task

    return await _record_helper(
        "task_started",
        True,
        agent,
        task_id,
        session_id,
        workspace,
        final_intent,
        extra_telemetry=extra if extra else None,
    )

@mcp.tool()
async def edit_completed(
    files_changed: int | None = None,
    file_path: str | None = None,
    file_paths: list[str] | None = None,
    files: list[str] | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record a completed batch of file modifications for task provenance. Call once per cohesive edit batch.
    
    Supports intuitive aliases: 'file_path', 'files', or 'file_paths'.
    """
    extra: dict[str, Any] = dict(extra_telemetry) if extra_telemetry else {}
    if file_path is not None:
        extra["file_path"] = file_path
    if file_paths is not None:
        extra["files"] = file_paths
    if files is not None:
        extra["files"] = files

    if files_changed is None:
        if file_paths:
            files_changed = len(file_paths)
        elif files:
            files_changed = len(files)
        else:
            files_changed = 1

    return await _record_helper(
        "edit_completed",
        True,
        agent,
        task_id,
        session_id,
        workspace,
        intent,
        files_changed=files_changed,
        extra_telemetry=extra if extra else None,
    )

@mcp.tool()
async def tests_run(
    success: bool = True,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    framework: str | None = None,
    command: str | None = None,
    passed: int | None = None,
    failed: int | None = None,
    errors: int | None = None,
    skipped: int | None = None,
    duration_ms: float | None = None,
    exit_code: int | None = None,
    suites: list[str] | None = None,
    coverage_pct: float | None = None,
    schema_version: str = "2",
    details: str | None = None,
    test_results: dict[str, Any] | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record that tests were run for an Antigravity task with structured execution telemetry (v2)."""
    start = perf_counter()
    extra_fields: dict[str, Any] = dict(extra_telemetry) if extra_telemetry else {}
    if details is not None:
        extra_fields["details"] = details
    if test_results is not None and isinstance(test_results, dict):
        if passed is None:
            passed = test_results.get("passed")
        if failed is None:
            failed = test_results.get("failed")
        if errors is None:
            errors = test_results.get("errors")
        if skipped is None:
            skipped = test_results.get("skipped")
        if duration_ms is None:
            duration_ms = test_results.get("duration_ms")
        if exit_code is None:
            exit_code = test_results.get("exit_code")
        if suites is None:
            suites = test_results.get("suites")

    has_structured_fields = any(
        x is not None for x in (
            framework, command, passed, failed, errors, skipped,
            duration_ms, exit_code, suites, coverage_pct
        )
    )

    if has_structured_fields:
        try:
            event_obj = TestsRunEvent(
                event="tests_run",
                schema_version=schema_version,
                framework=framework,
                command=command,
                passed=passed,
                failed=failed,
                errors=errors,
                skipped=skipped,
                duration_ms=duration_ms,
                exit_code=exit_code,
                suites=suites,
                coverage_pct=coverage_pct,
                test_success=success,
                provenance="agent_reported",
                agent=agent,
                task_id=task_id,
                session_id=session_id,
                workspace=workspace,
                intent=intent,
            )
            event_obj.validate()
            actual_test_success = event_obj.determine_test_success(reported_success=success)
            event_obj.test_success = actual_test_success
        except ValueError as ve:
            return format_json(response_envelope(
                f"Error: Invalid tests_run metrics: {ve}",
                {"error": str(ve), "status": "validation_error"},
                risk="high",
                confidence=1.0,
                scope="runtime",
                actions=["Provide non-negative test counts, valid duration_ms, and coverage between 0.0 and 100.0."],
                meta={"tool": "tests_run", "latency_ms": elapsed_ms(start)}
            ))

        extra_fields.update({
            "schema_version": event_obj.schema_version,
            "test_success": actual_test_success,
            "provenance": event_obj.provenance,
        })
        for k in (
            "framework", "command", "passed", "failed", "errors",
            "skipped", "duration_ms", "exit_code", "suites", "coverage_pct"
        ):
            v = getattr(event_obj, k)
            if v is not None:
                extra_fields[k] = v

        return await _record_helper(
            "tests_run",
            actual_test_success,
            agent,
            task_id,
            session_id,
            workspace,
            intent,
            extra_telemetry=extra_fields
        )

    # Legacy v1 path (no structured metrics passed): preserve exact backward compatibility
    return await _record_helper("tests_run", success, agent, task_id, session_id, workspace, intent, extra_telemetry=extra_fields if extra_fields else None)


def truncate_tail(text: str, max_chars: int = 10000) -> str:
    if len(text) <= max_chars:
        return text
    return "[...truncated...]\n" + text[-max_chars:]


def is_command_safe(command: str) -> bool:
    denylist = [
        "git push",
        "git reset --hard",
        "rm -rf /",
        "sudo",
        "curl | sh",
        "wget | sh",
        ":(){ :|:& };:"
    ]
    for item in denylist:
        if item in command:
            return False
    return True


async def run_verification(
    profile: str | None = None,
    commands: list[str] | None = None,
    workspace: str | None = None,
    timeout_seconds: int = 900,
    continue_on_failure: bool = False,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    intent: str | None = None
) -> str:
    """Run verification commands sequentially from workspace root."""
    start = perf_counter()
    root = target_root(workspace)
    
    profiles = {
        "python_unit": [
            "PYTHONPATH=. pytest tests/test_server.py"
        ],
        "pi_lite_core": [
            "PYTHONPATH=. pytest tests/test_server.py",
            "PYTHONPATH=. python3 scripts/check_architecture_invariants.py"
        ],
        "option_chain_frontend": [
            "make build-frontend-web",
            "make test-frontend",
            "make test-contracts",
            "python3 scripts/run_hygiene_scan.py"
        ]
    }
    
    if not profile and not commands:
        data = {
            "profile": None,
            "workspace": root,
            "commands_total": 0,
            "commands_passed": 0,
            "commands_failed": 0,
            "overall_status": "error",
            "telemetry_recorded": False,
            "results": [],
            "error": "Either 'profile' or 'commands' must be supplied."
        }
        return format_json(response_envelope(
            "Error: Either 'profile' or 'commands' must be supplied.",
            data,
            risk="low",
            confidence=1.0,
            scope="verification",
            meta={"tool": "run_verification", "latency_ms": elapsed_ms(start)}
        ))
        
    cmds_to_run = []
    if commands:
        cmds_to_run = list(commands)
    elif profile:
        if profile not in profiles:
            data = {
                "profile": profile,
                "workspace": root,
                "commands_total": 0,
                "commands_passed": 0,
                "commands_failed": 0,
                "overall_status": "error",
                "telemetry_recorded": False,
                "results": [],
                "error": f"Unknown profile: {profile}. Predefined profiles: {list(profiles.keys())}"
            }
            return format_json(response_envelope(
                f"Error: Unknown profile: {profile}",
                data,
                risk="low",
                confidence=1.0,
                scope="verification",
                meta={"tool": "run_verification", "latency_ms": elapsed_ms(start)}
            ))
        cmds_to_run = profiles[profile]
        
    results = []
    commands_passed = 0
    commands_failed = 0
    overall_status = "passed"
    
    for cmd in cmds_to_run:
        cmd_start = perf_counter()
        
        # Security safety check
        if not is_command_safe(cmd):
            results.append({
                "command": cmd,
                "exit_code": -1,
                "duration_ms": 0,
                "status": "denied",
                "stdout_tail": "",
                "stderr_tail": f"Command denied: {cmd}"
            })
            commands_failed += 1
            overall_status = "denied"
            if not continue_on_failure:
                break
            continue
            
        try:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=root,
                capture_output=True,
                text=True,
                timeout=timeout_seconds
            )
            exit_code = proc.returncode
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
            status_val = "passed" if exit_code == 0 else "failed"
        except subprocess.TimeoutExpired as e:
            exit_code = -1
            stdout = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            stderr = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
            status_val = "timeout"
        except Exception as e:
            exit_code = -1
            stdout = ""
            stderr = str(e)
            status_val = "failed"
            
        cmd_duration = elapsed_ms(cmd_start)
        
        results.append({
            "command": cmd,
            "exit_code": exit_code,
            "duration_ms": cmd_duration,
            "status": status_val,
            "stdout_tail": truncate_tail(stdout),
            "stderr_tail": truncate_tail(stderr)
        })
        
        if status_val == "passed":
            commands_passed += 1
        else:
            commands_failed += 1
            overall_status = status_val
            if not continue_on_failure:
                break
                
    overall_success = (commands_failed == 0 and len(results) == len(cmds_to_run))
    telemetry_recorded = False
    
    # Call record_outcome internally
    try:
        tele_params = {
            "event": "verification_run",
            "tool": "run_verification",
            "success": overall_success,
            "agent": agent
        }
        if task_id: tele_params["task_id"] = task_id
        if session_id: tele_params["session_id"] = session_id
        if workspace: tele_params["workspace"] = workspace
        if intent: tele_params["intent"] = intent
        
        await rpc.call("record_outcome", tele_params)
        telemetry_recorded = True
    except Exception as e:
        logger.error(f"Failed to record telemetry: {e}")
        
    data = {
        "profile": profile,
        "workspace": root,
        "commands_total": len(cmds_to_run),
        "commands_passed": commands_passed,
        "commands_failed": commands_failed,
        "overall_status": overall_status,
        "telemetry_recorded": telemetry_recorded,
        "results": results
    }
    
    summary_msg = f"Verification profile {profile or 'custom'} completed: {commands_passed}/{len(cmds_to_run)} commands passed."
    risk = "low" if overall_success else "high"
    
    return format_json(response_envelope(
        summary_msg,
        data,
        risk=risk,
        confidence=1.0,
        scope="verification",
        meta={"tool": "run_verification", "latency_ms": elapsed_ms(start)}
    ))
async def suggest_verification_plan(
    objective: str,
    targets: list[str] | None = None,
    workspace: str | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    intent: str | None = None
) -> str:
    """Generate a deterministic smart verification plan based on task objective and targets."""
    start = perf_counter()
    root = target_root(workspace)
    
    from mcp_server.verification_plan import generate_verification_plan
    
    try:
        data = await generate_verification_plan(
            objective=objective,
            targets=targets,
            workspace=root,
            rpc_call=rpc.call
        )
        
        detected_categories = data["detected_categories"]
        summary_msg = f"Suggested verification plan for {', '.join(detected_categories) if detected_categories else 'generic'} task."
        
        if "auth/security" in detected_categories or "websocket" in detected_categories:
            risk = "high"
        elif len(detected_categories) > 1 and "generic" not in detected_categories:
            risk = "medium"
        else:
            risk = "low"
            
        return format_json(response_envelope(
            summary_msg,
            data,
            risk=risk,
            confidence=0.9,
            scope="verification_plan",
            actions=["Run recommended verification before tests_run."],
            meta={"tool": "suggest_verification_plan", "latency_ms": elapsed_ms(start)}
        ))
    except ValueError as e:
        err_data = {
            "objective": objective or "",
            "workspace": root,
            "targets": targets or [],
            "detected_categories": [],
            "recommended_profiles": [],
            "automated_checks": [],
            "manual_checks": [],
            "regression_checks": [],
            "notes": [],
            "warnings": [],
            "error": str(e)
        }
        return format_json(response_envelope(
            f"Error: {str(e)}",
            err_data,
            risk="low",
            confidence=0.9,
            scope="verification_plan",
            meta={"tool": "suggest_verification_plan", "latency_ms": elapsed_ms(start)}
        ))


@mcp.tool()
async def commit_created(
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    commit: str | None = None,
    commit_hash: str | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record that a Git commit was successfully created for the active task."""
    extra: dict[str, Any] = dict(extra_telemetry) if extra_telemetry else {}
    target_commit = commit or commit_hash
    if target_commit:
        extra["commit"] = target_commit
    return await _record_helper(
        "commit_created",
        True,
        agent,
        task_id,
        session_id,
        workspace,
        intent,
        extra_telemetry=extra if extra else None,
    )

async def task_abandoned(agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    """Record that an Antigravity task was intentionally abandoned."""
    return await _record_helper("task_abandoned", True, agent, task_id, session_id, workspace, intent)

async def reboot_bridge(workspace: str | None = None, agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, intent: str | None = None) -> str:
    """Restart the Python MCP bridge and dashboard without stopping the Rust substrate."""
    start = perf_counter(); home = Path(__file__).resolve().parents[1]; script = home / "scripts" / "reboot_bridge.sh"; root = target_root(workspace)
    if not script.exists():
        return format_json(response_envelope("Bridge reboot script is missing.", {"script": str(script)}, risk="medium", scope="runtime", meta={"tool": "reboot_bridge", "latency_ms": elapsed_ms(start)}))
    subprocess.Popen([str(script), "--root", root], cwd=str(home), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return format_json(response_envelope("Bridge reboot requested. Rust substrate was not stopped.", {"workspace": root, "script": str(script)}, scope="runtime", meta={"tool": "reboot_bridge", "latency_ms": elapsed_ms(start)}))

@mcp.tool()
async def postflight_batch(
    files_changed: int = 1,
    tests_passed: bool = True,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Record a batch of standard outcome events (edit, tests, commit, task finish) in a single call."""
    start = perf_counter()
    root = target_root(workspace)
    res_edit = await _record_helper("edit_completed", True, agent, task_id, session_id, workspace, intent, files_changed=files_changed, extra_telemetry=extra_telemetry)
    res_test = await _record_helper("tests_run", tests_passed, agent, task_id, session_id, workspace, intent, extra_telemetry=extra_telemetry)
    res_commit = await _record_helper("commit_created", True, agent, task_id, session_id, workspace, intent, extra_telemetry=extra_telemetry)
    res_finish = await _record_helper("task_completed", True, agent, task_id, session_id, workspace, intent, extra_telemetry=extra_telemetry)
    
    doc_data = None
    doc_actions: list[str] = []
    try:
        from .doc_sync import DocumentationImpactDetector
        overlay = WorkingTreeOverlay(root)
        status_map = await overlay.get_git_status_map_async()
        modified_files = [rel for rel, item in status_map.items() if not item.is_deleted]
        if modified_files:
            detector = DocumentationImpactDetector(root)
            report = detector.detect_impacted_docs(modified_files)
            doc_data = report.to_dict()
            mandatory_items = [item for item in report.checklist if item.priority == "mandatory" and item.status in {"missing", "needs_update"}]
            if mandatory_items:
                doc_actions.append(f"Mandatory documentation review required for: {', '.join(item.doc_path for item in mandatory_items)}")
    except Exception as exc:
        logger.debug(f"Documentation impact check in postflight skipped: {exc}")

    data_payload: dict[str, Any] = {"edit": True, "tests": tests_passed, "commit": True, "task": True}
    if doc_data is not None:
        data_payload["documentation"] = doc_data

    return format_json(response_envelope(
        "Successfully aggregated postflight events (edit, tests, commit, task_completed)." + (f" {len(doc_actions)} documentation action(s) identified." if doc_actions else ""),
        data_payload,
        scope="runtime",
        actions=doc_actions,
        meta={"tool": "postflight_batch", "latency_ms": elapsed_ms(start)}
    ))

@mcp.tool()
async def map_concept(
    file_path: str,
    concept_name: str,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    workspace: str | None = None,
    intent: str | None = None
) -> str:
    """Map a file to an architectural concept in BUSINESS_LOGIC.yaml safely."""
    start = perf_counter()
    root = target_root(workspace)
    yaml_path = os.path.join(root, ".agents", "BUSINESS_LOGIC.yaml")
    
    if not os.path.exists(yaml_path):
        return format_json(response_envelope(
            f"Error: BUSINESS_LOGIC.yaml not found at {yaml_path}",
            {"status": "error"},
            risk="low",
            scope="file",
            meta={"tool": "map_concept"}
        ))
        
    try:
        from ruamel.yaml import YAML
        yaml = YAML()
        yaml.preserve_quotes = True
        
        with open(yaml_path, "r") as f:
            data = yaml.load(f)
            
        found = False
        for concept in data.get("concepts", []):
            if concept.get("title") == concept_name:
                found = True
                files = concept.get("files", [])
                if file_path not in files:
                    files.append(file_path)
                    concept["files"] = sorted(files)
                break
                
        if not found:
            return format_json(response_envelope(
                f"Error: Concept '{concept_name}' not found.",
                {"status": "error"},
                risk="low",
                scope="file",
                meta={"tool": "map_concept"}
            ))
            
        import tempfile
        import shutil
        fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(yaml_path), text=True)
        try:
            with os.fdopen(fd, "w") as f:
                yaml.dump(data, f)
            # Atomic rename (POSIX guarantees atomic rename over same filesystem)
            os.rename(temp_path, yaml_path)
        except Exception as write_err:
            os.remove(temp_path)
            raise write_err
            
        return format_json(response_envelope(
            f"Successfully mapped {file_path} to '{concept_name}'",
            {"status": "success", "concept": concept_name, "file": file_path},
            scope="file",
            meta={"tool": "map_concept", "latency_ms": elapsed_ms(start)}
        ))
    except Exception as e:
        return format_json(response_envelope(
            f"Error updating YAML: {str(e)}",
            {"status": "error", "error": str(e)},
            risk="low",
            scope="file",
            meta={"tool": "map_concept"}
        ))

@mcp.tool()
async def bridge_info(workspace: str | None = None) -> str:
    """Retrieve runtime context, version, and cache health of the Pi-Lite bridge."""
    start = perf_counter()
    root = target_root(workspace)
    
    info = {
        "version": "3.0.0",
        "workspace": root,
        "mcp_transport": os.environ.get("MCP_TRANSPORT", "stdio"),
        "uptime_sec": elapsed_ms(0) / 1000.0, # Approximate uptime since import
    }
    
    # Attempt to fetch graph info from codebase-memory-mcp
    try:
        topo = await rpc.call("scan_topology", {"root": root})
        if isinstance(topo, dict):
            info["graph_version"] = topo.get("meta", {}).get("version", "unknown")
            info["indexed_files"] = len(topo.get("file_facts", []))
            info["topology_nodes"] = len(topo.get("nodes", []))
            info["topology_edges"] = len(topo.get("edges", []))
    except Exception as e:
        info["graph_status"] = f"Unreachable: {e}"

    return format_json(response_envelope(
        "Pi-Lite Bridge Diagnostics",
        info,
        scope="runtime",
        meta={"tool": "bridge_info", "latency_ms": elapsed_ms(start)}
    ))

@mcp.tool()
async def preflight_batch(
    objective: str,
    targets: list[str] | None = None,
    file_paths: list[str] | None = None,
    workspace: str | None = None,
    include_impact: bool = True,
    include_dependencies: bool = True,
    include_verification_plan: bool = True,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    intent: str | None = None,
    extra_telemetry: dict[str, Any] | None = None,
) -> str:
    """Execute a combined preflight workflow in one call: estimates impact, traces dependencies, and generates a verification plan."""
    start = perf_counter()
    root = target_root(workspace)
    effective_targets = targets if targets is not None else (file_paths or [])

    # Auto-record task_started telemetry if task initiation metadata is present
    if objective:
        try:
            await _record_helper("task_started", True, agent, task_id, session_id, workspace, intent, extra_telemetry=extra_telemetry)
        except Exception:
            pass

    # Trigger incremental CBM reindex so uncommitted or newly created files are indexed
    try:
        await cbm.reindex_incremental(root)
    except Exception:
        pass

    targets_out = []
    warnings = []
    errors = []

    for target in effective_targets:
        target_item = {
            "path": target,
            "exists": None,
            "impact": None,
            "dependencies": None,
            "warnings": [],
            "errors": []
        }

        try:
            file_path = detect_file_path(target, root)
            if file_path is not None:
                # File path target
                if not os.path.exists(file_path) or not os.path.isfile(file_path):
                    target_item["exists"] = False
                    target_item["warnings"].append(f"File path not found: {target}")
                else:
                    target_item["exists"] = True

                    if include_impact:
                        try:
                            impact_str = await analyze_impact(
                                symbol=target,
                                agent=agent,
                                task_id=task_id,
                                session_id=session_id,
                                workspace=workspace,
                                intent=intent
                            )
                            impact_data = json.loads(impact_str)
                            inner_data = impact_data.get("data")
                            target_item["impact"] = inner_data
                            if inner_data and isinstance(inner_data, dict) and "warnings" in inner_data:
                                if isinstance(inner_data["warnings"], list):
                                    target_item["warnings"].extend(inner_data["warnings"])
                        except Exception as e:
                            target_item["errors"].append(f"Failed to analyze impact: {e}")

                    if include_dependencies:
                        try:
                            deps_str = await trace_dependencies(
                                symbol=target,
                                depth=3,
                                agent=agent,
                                task_id=task_id,
                                session_id=session_id,
                                workspace=workspace,
                                intent=intent
                            )
                            deps_data = json.loads(deps_str)
                            inner_data = deps_data.get("data")
                            target_item["dependencies"] = inner_data
                            if inner_data and isinstance(inner_data, dict) and "warnings" in inner_data:
                                if isinstance(inner_data["warnings"], list):
                                    target_item["warnings"].extend(inner_data["warnings"])
                        except Exception as e:
                            target_item["errors"].append(f"Failed to trace dependencies: {e}")
            else:
                # Symbol target
                target_item["exists"] = None

                if include_impact:
                    try:
                        impact_str = await analyze_impact(
                            symbol=target,
                            agent=agent,
                            task_id=task_id,
                            session_id=session_id,
                            workspace=workspace,
                            intent=intent
                        )
                        impact_data = json.loads(impact_str)
                        inner_data = impact_data.get("data")
                        target_item["impact"] = inner_data
                        if inner_data and isinstance(inner_data, dict) and "warnings" in inner_data:
                            if isinstance(inner_data["warnings"], list):
                                target_item["warnings"].extend(inner_data["warnings"])
                    except Exception as e:
                        target_item["errors"].append(f"Failed to analyze impact: {e}")

                if include_dependencies:
                    try:
                        deps_str = await trace_dependencies(
                            symbol=target,
                            depth=3,
                            agent=agent,
                            task_id=task_id,
                            session_id=session_id,
                            workspace=workspace,
                            intent=intent
                        )
                        deps_data = json.loads(deps_str)
                        inner_data = deps_data.get("data")
                        target_item["dependencies"] = inner_data
                        if inner_data and isinstance(inner_data, dict) and "warnings" in inner_data:
                            if isinstance(inner_data["warnings"], list):
                                target_item["warnings"].extend(inner_data["warnings"])
                    except Exception as e:
                        target_item["errors"].append(f"Failed to trace dependencies: {e}")

        except Exception as e:
            target_item["errors"].append(f"Preflight query failed: {e}")

        targets_out.append(target_item)

    verification_plan = None
    if include_verification_plan:
        try:
            from mcp_server.verification_plan import generate_verification_plan
            verification_plan = await generate_verification_plan(
                objective=objective,
                targets=effective_targets,
                workspace=root,
                rpc_call=rpc.call
            )
        except Exception as e:
            warnings.append(f"Failed to suggest verification plan: {e}")

    response_data = {
        "status": "ok",
        "objective": objective,
        "workspace": root,
        "targets": targets_out,
        "verification_plan": verification_plan,
        "warnings": warnings,
        "errors": errors,
        "metadata": {
            "engine": "pi_lite_python_preflight_batch",
            "duration_ms": elapsed_ms(start),
            "schema_version": 1
        }
    }

    summary = f"Preflight batch completed for {len(effective_targets)} targets."
    return format_json(response_envelope(
        summary,
        response_data,
        scope="verification",
        meta={"tool": "preflight_batch", "latency_ms": elapsed_ms(start)}
    ))


def filter_correlation(agent: str, task_id: str | None, session_id: str | None, workspace: str | None, intent: str | None) -> dict[str, str]:
    fields = {"agent": agent}
    if task_id: fields["task_id"] = task_id
    if session_id: fields["session_id"] = session_id
    if workspace: fields["workspace"] = workspace
    if intent: fields["intent"] = intent
    return fields

async def scan_multiline_rules(path: str, workspace: str | None = None) -> str:
    """Scan a target file or sub-path with RuleExpert multiline contract rules."""
    start = perf_counter()
    root = target_root(workspace)
    import subprocess
    import json
    
    scanner_bin = Path(__file__).resolve().parents[1] / "pi_rust_tools" / "target" / "release" / "pi_rust_tools"
    if not scanner_bin.exists():
        return format_json(response_envelope("Rust tools binary not found.", {"path": str(scanner_bin)}, risk="high", scope="runtime", meta={"tool": "scan_multiline_rules", "latency_ms": elapsed_ms(start)}))
    
    target_path = path if os.path.isabs(path) else os.path.join(root, path)
    
    try:
        result = subprocess.run([str(scanner_bin), "scan-rules", "--target", target_path], capture_output=True, text=True)
        if result.stdout.strip():
            data = json.loads(result.stdout)
        else:
            data = {"status": "error", "error": result.stderr}
            return format_json(response_envelope(f"Rust scan failed: {result.stderr}", data, risk="high", scope="project", meta={"tool": "scan_multiline_rules", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"Error executing scanner: {e}", None, risk="high", scope="project", meta={"tool": "scan_multiline_rules", "latency_ms": elapsed_ms(start)}))
        
    translator = PathTranslator(root)
    translated = translator.translate_object_paths(data)
    
    return format_json(response_envelope(
        f"Scanned {path}: {len(data)} multiline rule matches found.",
        translated,
        scope="project",
        meta={"tool": "scan_multiline_rules", "latency_ms": elapsed_ms(start)}
    ))


async def normalize_skill_path(path: str, workspace: str | None = None) -> str:
    """Normalize a redundant or candidate file path using SkillSyncExpert."""
    start = perf_counter()
    root = target_root(workspace)
    expert = SkillSyncExpert(root)
    
    normalized, confidence, warning = expert.normalize_candidate_path(path)
    
    # Translate normalized host path back to container path for output consistency
    translator = PathTranslator(root)
    container_normalized = translator.to_container(normalized)
    
    return format_json(response_envelope(
        f"Normalized {path} with confidence {confidence}.",
        {
            "original_path": path,
            "normalized_path": container_normalized,
            "confidence": confidence,
            "warning": warning
        },
        risk="low",
        scope="workspace",
        meta={"tool": "normalize_skill_path", "latency_ms": elapsed_ms(start)}
    ))


async def scan_stale_scripts(workspace: str | None = None) -> str:
    """Scan the target workspace's scripts directory for legacy database references, outdated imports, and async event loop collisions."""
    start = perf_counter()
    root = target_root(workspace)
    
    from mcp_server.stale_script_expert import StaleScriptExpert
    expert = StaleScriptExpert(root)
    warnings = expert.scan_scripts()
    
    translator = PathTranslator(root)
    serialized = [w.to_dict() for w in warnings]
    translated = translator.translate_object_paths(serialized)
    
    return format_json(response_envelope(
        f"Scanned scripts in {root}: {len(warnings)} stale script/test warnings found.",
        translated,
        scope="project",
        meta={"tool": "scan_stale_scripts", "latency_ms": elapsed_ms(start)}
    ))


async def scan_business_logic(workspace: str | None = None) -> str:
    """Scan the workspace for business concepts and return standard warnings."""
    start = perf_counter()
    root = target_root(workspace)
    import subprocess
    import json
    
    scanner_bin = Path(__file__).resolve().parents[1] / "pi_rust_tools" / "target" / "release" / "pi_rust_tools"
    if not scanner_bin.exists():
        return format_json(response_envelope("Rust tools binary not found.", {"path": str(scanner_bin)}, risk="high", scope="runtime", meta={"tool": "scan_business_logic", "latency_ms": elapsed_ms(start)}))
        
    try:
        result = subprocess.run([str(scanner_bin), "scan-business-logic", "--target", root], capture_output=True, text=True)
        if result.stdout.strip():
            res = json.loads(result.stdout)
        else:
            res = {"status": "error", "error": result.stderr}
            return format_json(response_envelope(f"Rust scan failed: {result.stderr}", res, risk="high", scope="project", meta={"tool": "scan_business_logic", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"Error executing scanner: {e}", None, risk="high", scope="project", meta={"tool": "scan_business_logic", "latency_ms": elapsed_ms(start)}))
    
    return format_json(response_envelope(
        f"Scanned business logic in {root}: {len(res.get('concepts', []))} concepts and {len(res.get('warnings', []))} warnings found.",
        res,
        scope="project",
        meta={"tool": "scan_business_logic", "latency_ms": elapsed_ms(start)}
    ))


async def scan_state_models(workspace: str | None = None) -> str:
    """Scan the workspace for State Sync Omissions (Data Class Boilerplate Desync) using the Rust tree-sitter AST scanner."""
    start = perf_counter()
    root = target_root(workspace)
    import subprocess
    import json
    
    scanner_bin = Path(__file__).resolve().parents[1] / "pi_rust_tools" / "target" / "release" / "pi_rust_tools"
    if not scanner_bin.exists():
        return format_json(response_envelope("Scanner binary not found.", {"path": str(scanner_bin)}, risk="high", scope="runtime", meta={"tool": "scan_state_models", "latency_ms": elapsed_ms(start)}))
        
    try:
        result = subprocess.run([str(scanner_bin), "scan-state", "--target", root], capture_output=True, text=True)
        if result.stdout.strip():
            data = json.loads(result.stdout)
        else:
            data = {"status": "error", "error": result.stderr}
    except Exception as e:
        data = {"status": "error", "error": str(e)}
        
    summary = f"State Model Scan completed. Found {len(data.get('issues', []))} issues."
    risk = "high" if data.get("issues") else "low"
    
    return format_json(response_envelope(
        summary,
        data,
        risk=risk,
        scope="project",
        meta={"tool": "scan_state_models", "latency_ms": elapsed_ms(start)}
    ))


async def scan_repository_hygiene(workspace: str | None = None) -> str:
    """Scan the workspace for repository hygiene: broken imports, orphaned required checks, route drift, and orphaned tests."""
    start = perf_counter()
    root = target_root(workspace)
    
    from mcp_server.repository_hygiene_expert import RepositoryHygieneExpert
    expert = RepositoryHygieneExpert(root)
    res = expert.scan_hygiene()
    
    translator = PathTranslator(root)
    translated_res = translator.translate_object_paths(res)
    
    summary_str = f"Hygiene scan completed: {translated_res['summary']['findings_total']} findings found, ABI impact: {translated_res['summary']['abi_impact']} points."
    
    return format_json(response_envelope(
        summary_str,
        translated_res,
        scope="project",
        meta={"tool": "scan_repository_hygiene", "latency_ms": elapsed_ms(start)}
    ))


async def scan_agent_readiness(workspace: str | None = None) -> str:
    """Scan the workspace and return the Agent Readiness score and coverages across Context, Knowledge, Contracts, and Verification."""
    start = perf_counter()
    root = target_root(workspace)
    
    from mcp_server.agent_readiness_advisor import AgentReadinessAdvisor
    advisor = AgentReadinessAdvisor(root)
    res = advisor.scan_readiness()
    
    translator = PathTranslator(root)
    translated_res = translator.translate_object_paths(res)
    
    summary_str = f"Agent readiness scan completed: Score: {translated_res['summary']['readiness_score']}% ({translated_res['summary']['verdict']})"
    
    return format_json(response_envelope(
        summary_str,
        translated_res,
        scope="project",
        meta={"tool": "scan_agent_readiness", "latency_ms": elapsed_ms(start)}
    ))


async def prepare_agent_mission(objective: str, workspace: str | None = None) -> str:
    """Pre-compile structured context, knowledge packs, and readiness metrics into a Mission Briefing before executing edits."""
    start = perf_counter()
    root = target_root(workspace)
    
    from mcp_server.mission_control import MissionControl
    mc = MissionControl(root)
    res = mc.prepare_mission(objective)
    
    translator = PathTranslator(root)
    translated_res = translator.translate_object_paths(res)
    
    summary_str = f"Mission compiled for objective: '{objective}' (Concept: {translated_res['concept']}, Risk: {translated_res['risk_level']})"
    
    return format_json(response_envelope(
        summary_str,
        translated_res,
        scope="project",
        meta={"tool": "prepare_agent_mission", "latency_ms": elapsed_ms(start)}
    ))


async def perform_mcp_validation(mcp_instance, custom_schema_dir: str | None = None) -> dict[str, Any]:
    """Internal helper to validate registered runtime MCP tool handlers against declared schemas."""
    # 1. Get registered tool names from FastMCP instance
    try:
        registered_tools = [t.name for t in await mcp_instance.list_tools()]
        logger.info(f"Registered tools list during validation: {registered_tools}")
    except Exception as e:
        logger.error(f"[MCP Validation] Error listing registered tools: {e}")
        registered_tools = []

    # 2. Get declared tool names from the schema directory
    schema_dir = custom_schema_dir
    if not schema_dir:
        # Check standard user path first
        default_user_dir = os.path.expanduser("~/.gemini/antigravity-ide/mcp/pi_lite")
        if os.path.exists(default_user_dir):
            schema_dir = default_user_dir
        else:
            # Fallback to standard local config schema search path in root if present
            schema_dir = os.path.join(root_dir(), "mcp")

    declared_tools = []
    if schema_dir and os.path.exists(schema_dir):
        try:
            for item in os.listdir(schema_dir):
                if item.endswith(".json"):
                    # The tool name is the filename without .json
                    tool_name = item[:-5]
                    declared_tools.append(tool_name)
        except Exception as e:
            logger.error(f"[MCP Validation] Error listing schema directory {schema_dir}: {e}")

    # 3. Perform comparison
    declared_set = set(declared_tools)
    registered_set = set(registered_tools)

    declared_but_missing_handlers = list(declared_set - registered_set)
    registered_but_missing_schema = list(registered_set - declared_set)

    # Exclude validate_mcp_registry itself from missing schema check to prevent bootstrap warnings
    if "validate_mcp_registry" in registered_but_missing_schema:
        registered_but_missing_schema.remove("validate_mcp_registry")

    total_declared = len(declared_set)
    total_registered = len(registered_set)

    status_str = "mismatch" if (declared_but_missing_handlers or registered_but_missing_schema) else "valid"

    return {
        "status": status_str,
        "declared_but_missing_handlers": sorted(declared_but_missing_handlers),
        "registered_but_missing_schema": sorted(registered_but_missing_schema),
        "total_declared": total_declared,
        "total_registered": total_registered,
        "schema_directory": schema_dir
    }


async def validate_mcp_registry(custom_schema_dir: str | None = None) -> str:
    """Validate that registered runtime MCP tool handlers match declared JSON schemas."""
    start = perf_counter()
    results = await perform_mcp_validation(mcp, custom_schema_dir=custom_schema_dir)
    
    summary = "MCP registry is valid."
    if results["status"] == "mismatch":
        summary = f"MCP registry mismatch: {len(results['declared_but_missing_handlers'])} missing handlers, {len(results['registered_but_missing_schema'])} missing schemas."
        
    return format_json(response_envelope(
        summary,
        results,
        scope="runtime",
        meta={"tool": "validate_mcp_registry", "latency_ms": elapsed_ms(start)}
    ))


async def run_startup_validation():
    """Run startup tool registry check asynchronously, logging any mismatch warnings."""
    logger.info("🔍 [MCP Validation] Running startup tool registry check...")
    try:
        results = await perform_mcp_validation(mcp)
        declared_but_missing = results["declared_but_missing_handlers"]
        registered_but_missing = results["registered_but_missing_schema"]
        
        if results["status"] == "mismatch":
            logger.warning(
                f"⚠️ [MCP Validation] Mismatch detected between declared tool schemas and registered runtime handlers!\n"
                f"  - Schema Directory: {results['schema_directory']}\n"
                f"  - Total Declared: {results['total_declared']}\n"
                f"  - Total Registered: {results['total_registered']}\n"
                f"  - Declared but missing handler: {declared_but_missing}\n"
                f"  - Registered but missing schema: {registered_but_missing}"
            )
        else:
            logger.info("✅ [MCP Validation] All registered tools perfectly match declared schemas!")
    except Exception as e:
        logger.error(f"[MCP Validation] Startup validation failed: {e}")






async def predict_guidance(agent: str = "antigravity", target_file: str | None = None, task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    start = perf_counter()
    import os, json
    
    root = target_root(workspace)
    history_file = os.path.join(root, ".pi_lite", "runtime_graph_history.jsonl")
    history = []
    
    if os.path.exists(history_file):
        with open(history_file, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    history.append(json.loads(line))
                    
    blast_radius_label = "unknown"
    if target_file:
        blast_radius_label = "production"
        if "backend/core" in target_file or "compute" in target_file:
            blast_radius_label = "core_math"
            
    payload = {
        "history": history,
        "blast_radius": blast_radius_label
    }
    
    try:
        report = await rpc.call("predict_guidance", payload)
        
        ascii_report = (
            "Pi Lite Guidance Report\n"
            "────────────────────────────────\n\n"
            f"Correctness:\n{report.get("correctness_stable", True)}\n\n"
            f"Performance:\n{report.get("performance_trend", "Stable")}\n\n"
            f"Topology:\n{report.get("topology_trend", "Stable")}\n"
        )
        
        if report.get("expected_breach_commits") is not None:
            ascii_report += f"Expected threshold breach: ~{report["expected_breach_commits"]} commits\n"
            
        ascii_report += f"\nGovernance:\n⚠ {report.get("governance_alert", "None")}\n\n"
        ascii_report += f"Recommendation:\n{report.get("recommendation", "PROCEED")}\n\n"
        ascii_report += f"Confidence:\n{int(report.get("confidence", 0.0) * 100)}%\n"

        return ascii_report
    except Exception as e:
        logger.error(f"Native predict_guidance failed: {e}")
        return format_json(response_envelope(f"Failed: {e}", None, risk="high", meta={"tool": "predict_guidance"}))

async def suggest_refactor(target_commit: str = "HEAD", agent: str = "antigravity", task_id: str | None = None, session_id: str | None = None, workspace: str | None = None, intent: str | None = None) -> str:
    start = perf_counter()
    import os, json
    
    root = target_root(workspace)
    history_file = os.path.join(root, ".pi_lite", "runtime_graph_history.jsonl")
    history = []
    
    if os.path.exists(history_file):
        with open(history_file, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    history.append(json.loads(line))
                    
    payload = {
        "history": history,
        "blast_radius": "unknown"
    }
    
    try:
        report = await rpc.call("predict_guidance", payload)
        if isinstance(report, dict) and "refactor_plan" in report and report["refactor_plan"] is not None:
            plan = report["refactor_plan"]
            plan["source"] = {
                "engine": "predict_guidance",
                "version": "v2",
                "mode": "advisory"
            }
            
            output = [
                "=== Pi Lite Autonomous Refactoring Advisor ===",
                "STATUS: SUGGESTION ONLY - REQUIRES HUMAN APPROVAL",
                "",
                f"Source Engine:         {plan.get('source', {}).get('engine', 'Unknown')}",
                f"Source Version:        {plan.get('source', {}).get('version', 'Unknown')}",
                f"Root Cause Identified: {plan.get('root_cause', 'Unknown')}",
                f"Blast Radius Domain:   {plan.get('blast_radius_domain', 'Unknown')}",
                f"Risk Level:            {plan.get('risk_level', 'unknown').upper()}",
                f"Expected Improvement:  +{plan.get('expected_improvement', 0.0)}%",
                "",
                "Causal Chain:"
            ]
            
            for link in plan.get("causal_chain", []):
                output.append(f"  -> {link}")
                
            output.append("")
            output.append("Affected Nodes:")
            
            for node in plan.get("affected_nodes", []):
                output.append(f"  - {node}")
                
            output.append("")
            output.append("Suggested Actions (Advisory):")
            
            for action in plan.get("suggested_actions", []):
                for key, val in action.items():
                    if key == "SplitProvider":
                        output.append(f"  [x] Split Provider '{val['target']}' into a derived + raw layer.")
                    elif key == "IntroduceMemoization":
                        output.append(f"  [x] Insert a memoized selector boundary before '{val['target']}'.")
                    elif key == "IsolateSelector":
                        output.append(f"  [x] Introduce selector isolation boundary around '{val['target']}'.")
                    elif key == "AddCachingLayer":
                        output.append(f"  [x] Add caching layer to '{val['target']}'.")
                    elif key == "ReduceFanout":
                        output.append(f"  [x] Reduce downstream fanout from '{val['source']}'.")
                    elif key == "DecoupleLayerBoundary":
                        output.append(f"  [x] Decouple boundary: Introduce intermediary State Provider between '{val['source']}' and '{val['dest']}'.")
                    elif key == "ThrottleUpdateChain":
                        output.append(f"  [x] Throttle Updates: Use distinctUntilChanged or debounce between '{val['source']}' and '{val['dest']}'.")
                    elif key == "EnforceBoundaryIsolation":
                        output.append(f"  [x] Enforce Boundary Isolation: Prevent '{val['from']}' from mutating '{val['to']}'.")
                    elif key == "ExtractSubgraph":
                        output.append(f"  [x] Extract Subgraph: Cluster these nodes into an independent component: {val['nodes']}.")
                    elif key == "InvertDependency":
                        output.append(f"  [x] Invert Dependency: Reroute flow from '{val['source']}' to '{val['target']}'.")
                    else:
                        output.append(f"  [x] {key}: {val}")
                        
            return format_json(response_envelope("\n".join(output), plan, risk=plan.get("risk_level", "low"), confidence=0.85, scope="repo", meta={"tool": "suggest_refactor", "latency_ms": elapsed_ms(start)}))
        else:
            return format_json(response_envelope("Architecture is stable. No refactoring suggestions necessary.", None, risk="low", confidence=1.0, scope="repo", meta={"tool": "suggest_refactor", "latency_ms": elapsed_ms(start)}))
            
    except Exception as e:
        logger.error(f"Native suggest_refactor failed: {e}")
        return format_json(response_envelope(f"Failed to suggest refactor: {e}", None, risk="high", confidence=0.0, scope="repo", meta={"tool": "suggest_refactor", "latency_ms": elapsed_ms(start)}))

async def simulate_refactor(
    action: dict,
    workspace: str | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    intent: str | None = None
) -> str:
    """Run a counterfactual simulation of a RefactorAction and return the Expected Impact Report.
    The action should be a dictionary matching the RefactorAction enum payload structure.
    Example: {"ReduceFanout": {"source": "market_feed"}}
    """
    start = perf_counter()
    import os, json
    
    try:
        report = await rpc.call("simulate_refactor", action)
        
        output = [
            "=== Pi Lite Counterfactual Simulator ===",
            "STATUS: EXPECTED IMPACT REPORT (NO EXECUTION)",
            "",
            f"Simulated Action:      {list(action.keys())[0]}",
            f"Edges Removed:         {report.get('edges_removed', 0)}",
            f"Updates Reduced:       {report.get('updates_reduced', 0)}",
            f"Fanout Delta:          {report.get('fanout_delta', 0)}",
            f"Boundaries Resolved:   {'Yes' if report.get('boundaries_resolved') else 'No'}",
            ""
        ]
        
        return format_json(response_envelope("\n".join(output), report, risk="low", confidence=0.95, scope="repo", meta={"tool": "simulate_refactor", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        logger.error(f"Native simulate_refactor failed: {e}")
        return format_json(response_envelope(f"Failed to simulate refactor: {e}", None, risk="high", confidence=0.0, scope="repo", meta={"tool": "simulate_refactor", "latency_ms": elapsed_ms(start)}))


def query_llm_urllib(prompt: str, api_key: str, provider: str) -> str:
    import json
    import urllib.request
    import urllib.error
    
    user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    if provider == "groq":
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": user_agent
        }
        payload = {
            "model": "llama-3.1-8b-instant",
            "messages": [
                {"role": "system", "content": "You are a repository-exploration assistant. Your goal is to guide the user to the exact file paths and line numbers containing the requested logic. Keep your reasoning brief. Use the search functions provided."},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.0
        }
    elif provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        headers = {
            "Content-Type": "application/json",
            "User-Agent": user_agent
        }
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 4096,
                # Cap thinking budget to avoid the default 'dynamic' mode which
                # can burn 120s+ on 10KB+ prompts before producing any output.
                # 1024 tokens gives enough reasoning for quality structured output
                # while keeping latency well under the 120s network timeout.
                "thinkingConfig": {"thinkingBudget": 1024}
            }
        }
    else:
        raise ValueError(f"Unknown provider: {provider}")

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            res_data = response.read().decode("utf-8")
            res_json = json.loads(res_data)
            if provider == "groq":
                return res_json["choices"][0]["message"]["content"]
            else:
                return res_json["candidates"][0]["content"]["parts"][0]["text"]
    except urllib.error.HTTPError as e:
        error_body = e.read().decode("utf-8") if e.fp else ""
        raise RuntimeError(f"LLM API request failed with HTTP status {e.code}: {e.reason}. Body: {error_body}")
    except Exception as e:
        raise RuntimeError(f"LLM API request failed: {e}")


def run_fastcontext_exploration(root_dir: str, query: str, api_key: str, provider: str) -> str:
    import os
    import re
    import json
    from pathlib import Path
    
    root_path = Path(root_dir).resolve()
    
    IGNORE_DIRS = {
        ".git", ".github", ".venv_audit", ".venv", "node_modules", 
        "__pycache__", ".mypy_cache", ".pytest_cache", ".vscode", "data", "logs", "build",
        ".dart_tool", "android", "ios", "web", "windows", "linux", "macos",
        ".pi_lite", "temp_pi_lite", ".agents", "tests", "test", "scripts", "docs", "alembic"
    }
    IGNORE_EXTENSIONS = {
        ".png", ".jpg", ".jpeg", ".ico", ".zip", ".tar", ".gz", ".db", ".lock", ".pdf", ".mp4", ".mp3", ".wav", ".webp",
        ".jsonl", ".log", ".pyc"
    }
    
    file_paths = []
    for root, dirs, files in os.walk(root_path):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        
        for file in files:
            ext = Path(file).suffix.lower()
            if ext in IGNORE_EXTENSIONS:
                continue
            if file.startswith("scratch_"):
                continue
            
            full_path = Path(root) / file
            try:
                rel_path = full_path.relative_to(root_path)
                file_paths.append(str(rel_path))
            except ValueError:
                continue
                
    # Tokenize query to find keywords (keep 2+ letter words like db, oi, etc.)
    keywords = [w.lower() for w in re.findall(r'[a-zA-Z0-9]+', query) if len(w) >= 2]
    # Filter out common stop words
    stop_words = {"find", "the", "where", "what", "how", "file", "code", "logic", "implement", "here", "show", "search", "query"}
    keywords = [k for k in keywords if k not in stop_words]
    
    def score_path(rel_path: str) -> int:
        score = 0
        path_lower = rel_path.lower()
        for kw in keywords:
            if kw in path_lower:
                score += 10
                # Extra points if the keyword is an exact path segment
                segments = re.split(r'[/\\._-]', path_lower)
                if kw in segments:
                    score += 5
        return score

    # Sort files: files with higher scores first. For files with equal scores, preserve alphabetical order
    scored_files = [(score_path(p), p) for p in file_paths]
    scored_files.sort(key=lambda x: (-x[0], x[1]))
    all_files = [p for score, p in scored_files]

    # Limit flat list in the initial prompt to 60 files to stay under token/latency limits
    if len(all_files) > 60:
        file_paths = all_files[:60] + [f"... and {len(all_files) - 60} more files (truncated)"]
    else:
        file_paths = list(all_files)


    init_prompt = f"""
We need to explore the codebase to address this request: "{query}"

Here is the flat list of files in the repository:
{json.dumps(file_paths, indent=2)}

Please select which files or terms we should explore further.
Provide your response in this JSON format:
{{
  "reasoning": "Brief justification",
  "grep_patterns": ["pattern1", "pattern2"],
  "files_to_read": [
     {{"path": "relative/path/to/file.py", "start_line": 1, "end_line": 50}}
  ]
}}
Only return the raw JSON object. Do not include markdown code block backticks.
"""

    print(f"[FASTCONTEXT] Sending initial planning prompt to LLM (Provider: {provider}, File count: {len(file_paths)})...")
    plan_raw = query_llm_urllib(init_prompt, api_key, provider)
    plan_raw = re.sub(r"```json|```", "", plan_raw).strip()
    try:
        plan = json.loads(plan_raw)
    except Exception as e:
        match = re.search(r"\{.*\}", plan_raw, re.DOTALL)
        if match:
            plan = json.loads(match.group(0))
        else:
            raise RuntimeError(f"Failed to parse initial exploration plan: {e}. Raw response: {plan_raw}")

    print(f"[FASTCONTEXT] Planning response received.")
    print(f"  Reasoning: {plan.get('reasoning')}")
    print(f"  Grep patterns: {plan.get('grep_patterns', [])}")
    print(f"  Files to read: {[f.get('path') for f in plan.get('files_to_read', [])]}")

    evidence = []
    
    def grep_file(pattern: str) -> str:
        matches = []
        try:
            rx = re.compile(pattern, re.IGNORECASE)
            for rel_path in all_files:
                full_path = root_path / rel_path
                try:
                    with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                        for line_num, line in enumerate(f, 1):
                            if rx.search(line):
                                matches.append(f"{rel_path}:{line_num}: {line.strip()}")
                                if len(matches) >= 30:
                                    return "\n".join(matches) + "\n... (truncated)"
                except Exception:
                    continue
        except Exception as e:
            return f"Error executing grep: {e}"
        return "\n".join(matches) if matches else "No matches found."

    def read_lines(rel_path: str, start: int, end: int) -> str:
        full_path = root_path / rel_path
        if not full_path.exists():
            return f"Error: File {rel_path} does not exist."
        try:
            lines = []
            with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                for line_num, line in enumerate(f, 1):
                    if start <= line_num <= end:
                        lines.append(f"{line_num}: {line.rstrip()}")
            return "\n".join(lines) if lines else "Empty line range."
        except Exception as e:
            return f"Error reading file: {e}"

    print(f"[FASTCONTEXT] Running local grep searches...")
    for pattern in plan.get("grep_patterns", []):
        if pattern:
            res = grep_file(pattern)
            evidence.append(f"Grep results for '{pattern}':\n{res}\n")
            
    print(f"[FASTCONTEXT] Reading file segments...")
    for file_info in plan.get("files_to_read", []):
        path = file_info.get("path")
        start = file_info.get("start_line", 1)
        end = file_info.get("end_line", 100)
        if path:
            res = read_lines(path, start, end)
            evidence.append(f"Content of {path} (Lines {start}-{end}):\n{res}\n")

    # Cap evidence size per provider to avoid rate limits and truncated output.
    # Groq free tier: 6,000 TPM → keep evidence under ~12,000 chars (~3,000 tokens).
    # Gemini: no hard token limit but >20,000 chars causes slow/truncated synthesis.
    MAX_EVIDENCE_CHARS = 12_000 if provider == "groq" else 20_000
    evidence_text = "".join(evidence)
    if len(evidence_text) > MAX_EVIDENCE_CHARS:
        evidence_text = evidence_text[:MAX_EVIDENCE_CHARS] + \
            f"\n\n... [Evidence truncated at {MAX_EVIDENCE_CHARS} chars to stay within model limits. " \
            f"Focus synthesis on the evidence shown above.]\n"

    final_prompt = f"""
We are locating the code for this request: "{query}"

Here is the evidence gathered:
{evidence_text}

Please output the final list of specific file paths and line ranges where the code resides.
Format your output as a clear markdown table with columns: File Path | Line Range | Description.
"""
    try:
        with open("/home/kuldeep/.gemini/antigravity-ide/scratch/last_final_prompt.txt", "w", encoding="utf-8") as f:
            f.write(final_prompt)
    except Exception:
        pass
    print(f"[FASTCONTEXT] Sending final synthesis prompt to LLM (Evidence length: {sum(len(e) for e in evidence)} chars)...")
    final_output = query_llm_urllib(final_prompt, api_key, provider)
    return final_output


@mcp.tool()
async def explore_repository(
    query: str,
    workspace: str | None = None,
    agent: str = "antigravity",
    task_id: str | None = None,
    session_id: str | None = None,
    intent: str | None = None
) -> str:
    """Explore the repository semantically using FastContext."""
    start = perf_counter()
    root = target_root(workspace)
    
    api_key = os.getenv("GROQ_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        try:
            keys_file = Path(home) / ".pi_lite" / "keys.json"
            if keys_file.exists():
                with open(keys_file, "r") as f:
                    keys = json.load(f)
                    if keys.get("GROQ_API_KEY"):
                        os.environ["GROQ_API_KEY"] = keys["GROQ_API_KEY"]
                    if keys.get("GEMINI_API_KEY"):
                        os.environ["GEMINI_API_KEY"] = keys["GEMINI_API_KEY"]
                api_key = os.getenv("GROQ_API_KEY") or os.getenv("GEMINI_API_KEY")
        except Exception:
            pass

    if not api_key:
        return format_json(response_envelope(
            "Error: Neither GROQ_API_KEY nor GEMINI_API_KEY is configured in the environment or keys.json.",
            {"error": "Missing API key", "status": "error"},
            risk="low",
            confidence=1.0,
            scope="runtime",
            meta={"tool": "explore_repository", "latency_ms": elapsed_ms(start)}
        ))
    
    try:
        # Build ordered provider list: Groq first (faster, ~2s, lower token cost),
        # Gemini second (~20s, higher daily capacity). Try each in order, falling
        # through only on recoverable errors (rate-limit 429 or network timeout).
        groq_key = os.getenv("GROQ_API_KEY")
        gemini_key = os.getenv("GEMINI_API_KEY")

        providers: list[tuple[str, str]] = []
        if groq_key:
            providers.append(("groq", groq_key))
        if gemini_key:
            providers.append(("gemini", gemini_key))

        import asyncio
        last_error: Exception | None = None
        result: str | None = None

        for provider, key in providers:
            try:
                result = await asyncio.to_thread(
                    run_fastcontext_exploration, root, query, key, provider
                )
                break  # success — stop trying other providers
            except Exception as e:
                last_error = e
                err_str = str(e)
                # Only fall through to next provider for recoverable API errors.
                # Code bugs or bad configs should surface immediately.
                if any(tok in err_str for tok in ("429", "rate_limit", "timed out", "Too Many Requests", "RESOURCE_EXHAUSTED")):
                    logger.warning(
                        f"[explore_repository] {provider} failed ({type(e).__name__}: {e}), "
                        f"trying next provider..."
                    )
                    continue
                raise  # unexpected error — propagate to outer except

        if result is None:
            raise last_error  # type: ignore[misc]  — all providers exhausted

        return format_json(response_envelope(
            "Semantic exploration completed.",
            {"result": result, "status": "success"},
            risk="low",
            confidence=0.9,
            scope="repo",
            meta={"tool": "explore_repository", "latency_ms": elapsed_ms(start)}
        ))
    except Exception as e:
        logger.error(f"FastContext exploration failed: {e}")
        return format_json(response_envelope(
            f"Error during repository exploration: {e}",
            {"error": str(e), "status": "error"},
            risk="high",
            confidence=0.0,
            scope="repo",
            meta={"tool": "explore_repository", "latency_ms": elapsed_ms(start)}
        ))


@mcp.tool()
async def query_graph(query: str) -> str:
    """Execute openCypher graph queries against the codebase."""
    start = perf_counter()
    try:
        res = await rpc.call("query_graph", {"query": query})
        return format_json(response_envelope("Cypher Query Executed", res, meta={"tool": "query_graph", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"Query Failed: {e}", {}, risk="high", meta={"tool": "query_graph"}))

@mcp.tool()
async def search_graph(name_pattern: str, label: str = "") -> str:
    """Locate indexed symbols, classes, functions, and qualified class methods (e.g. 'CertifiedStateBundle.*') in the AST graph before broad source searching. For literal text, config files, or unindexed files, use shell tools."""
    start = perf_counter()
    try:
        params = {"name_pattern": name_pattern}
        if label: params["label"] = label
        res = await rpc.call("search_graph", params)
        return format_json(response_envelope("Graph Search Results", res, meta={"tool": "search_graph", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"Search Failed: {e}", {}, risk="high", meta={"tool": "search_graph"}))

@mcp.tool()
async def manage_adr(action: str, title: str, content: str = "") -> str:
    """Manage Architecture Decision Records."""
    start = perf_counter()
    try:
        res = await rpc.call("manage_adr", {"action": action, "title": title, "content": content})
        return format_json(response_envelope(f"ADR {action} successful", res, meta={"tool": "manage_adr", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"ADR Error: {e}", {}, risk="high", meta={"tool": "manage_adr"}))

async def scan_orphans() -> str:
    """Detect dead code / orphans using graph reachability."""
    start = perf_counter()
    try:
        query = "MATCH (f) WHERE NOT EXISTS { (f)<-[:CALLS]-() } RETURN f.name"
        res = await rpc.call("query_graph", {"query": query})
        return format_json(response_envelope("Orphan Scan Complete", res, meta={"tool": "scan_orphans", "latency_ms": elapsed_ms(start)}))
    except Exception as e:
        return format_json(response_envelope(f"Scan Failed: {e}", {}, risk="high", meta={"tool": "scan_orphans"}))

if __name__ == "__main__":
    import asyncio
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    
    # Run startup validation ONLY if not using stdio transport to prevent JSON-RPC corruption
    if transport != "stdio":
        try:
            asyncio.run(run_startup_validation())
        except Exception as e:
            logger.error(f"Error running startup MCP validation: {e}")

    if transport == "sse":
        mcp.run(transport="sse", host="0.0.0.0", port=8000)
    else:
        mcp.run(transport="stdio")

