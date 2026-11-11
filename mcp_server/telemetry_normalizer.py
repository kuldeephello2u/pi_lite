"""mcp_server.telemetry_normalizer: Scoped argument normalizer and validation adapter for Pi Lite.

Enforces:
1. Tool Categorization:
   - Telemetry-only tools: accepts explicit documented aliases, detects conflicts fail-closed,
     and safely bounds & sanitizes metadata into extra_telemetry.
   - Read-only intelligence & state-changing tools: strictly rejects unknown arguments.
2. Explicit Aliases & Conflict Detection:
   - Rejects calls providing conflicting aliases (e.g. title vs intent, outcome vs success).
3. Payload Bounding:
   - Enforces key count (<= 50) and byte size (<= 64KB) limits on telemetry metadata.
4. FastMCP Middleware:
   - Integrates cleanly with FastMCP's public Middleware chain without monkey-patching.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
import mcp.types as mt

logger = logging.getLogger("pi_lite.telemetry_normalizer")

# Tool Categories
TELEMETRY_TOOLS: Set[str] = {
    "task_started",
    "edit_completed",
    "record_outcome",
    "tests_run",
    "commit_created",
    "preflight_batch",
    "postflight_batch",
}

READ_ONLY_INTELLIGENCE_TOOLS: Set[str] = {
    "analyze_impact",
    "analyze_unified_impact",
    "get_impact_evidence",
    "trace_dependencies",
    "status",
    "check_architecture",
    "scan_topology",
    "trace_service_flow",
    "map_concept",
    "bridge_info",
    "explore_repository",
    "query_graph",
    "search_graph",
}

STATE_CHANGING_EXECUTION_TOOLS: Set[str] = {
    "manage_adr",
}

# Explicit aliases for telemetry tools
TELEMETRY_ALIASES: Dict[str, Dict[str, str]] = {
    "task_started": {
        "title": "intent",
        "name": "intent",
        "task": "intent",
        "description": "intent",
        "objective": "intent",
    },
    "edit_completed": {
        "file_paths": "files",
    },
    "record_outcome": {
        "status": "outcome",
    },
    "commit_created": {
        "commit_hash": "commit",
    },
}

MAX_EXTRA_METADATA_KEYS = 50
MAX_EXTRA_METADATA_BYTES = 65536  # 64 KB


def normalize_tool_arguments(
    tool_name: str,
    arguments: Dict[str, Any],
    known_parameters: Set[str],
) -> Dict[str, Any]:
    """Normalizes and validates arguments for a specific tool call.
    
    Raises ValueError on:
    - Unknown arguments on non-telemetry tools (strict rejection).
    - Conflicting aliases or values on telemetry tools (fail-closed).
    - Oversized or non-serializable extra telemetry payloads.
    """
    args = dict(arguments or {})

    # 1. Non-telemetry tools: STRICT REJECTION of unknown arguments
    if tool_name not in TELEMETRY_TOOLS:
        unknown_keys = set(args.keys()) - known_parameters
        if unknown_keys:
            raise ValueError(
                f"Tool '{tool_name}' strictly rejects unknown arguments: {sorted(unknown_keys)}. "
                f"Non-telemetry tools require exact parameters."
            )
        return args

    # 2. Telemetry tools: Explicit alias normalization and conflict detection
    # A. Generic aliases defined in TELEMETRY_ALIASES
    aliases = TELEMETRY_ALIASES.get(tool_name, {})
    canonical_sources: Dict[str, Dict[str, Any]] = {}
    for alias_key, canonical_key in aliases.items():
        if alias_key in args:
            sources = canonical_sources.setdefault(canonical_key, {})
            sources[alias_key] = args[alias_key]
        if canonical_key in args:
            sources = canonical_sources.setdefault(canonical_key, {})
            sources[canonical_key] = args[canonical_key]

    for canonical_key, sources in canonical_sources.items():
        distinct_vals = []
        for val in sources.values():
            if val not in distinct_vals:
                distinct_vals.append(val)
        if len(distinct_vals) > 1:
            raise ValueError(
                f"Alias conflict for tool '{tool_name}': multiple conflicting values provided "
                f"for '{canonical_key}': {sources}"
            )
        # Deduplicate to canonical parameter
        canonical_val = distinct_vals[0]
        args[canonical_key] = canonical_val
        for alias_key in aliases:
            if aliases[alias_key] == canonical_key and alias_key in args and alias_key != canonical_key:
                del args[alias_key]

    # B. Specific conflict checks for record_outcome
    if tool_name == "record_outcome":
        outcome = args.get("outcome") or args.get("status")
        success_explicit = "success" in args
        if outcome is not None:
            outcome_str = str(outcome).strip().upper()
            if outcome_str in ("SUCCESS", "PASSED", "TRUE", "OK"):
                if success_explicit and args["success"] is False:
                    raise ValueError(
                        f"Alias conflict for tool 'record_outcome': cannot specify outcome='{outcome}' "
                        f"with conflicting success=False"
                    )
                args["success"] = True
            elif outcome_str in ("FAILURE", "FAILED", "FALSE", "ERROR"):
                if success_explicit and args["success"] is True:
                    raise ValueError(
                        f"Alias conflict for tool 'record_outcome': cannot specify outcome='{outcome}' "
                        f"with conflicting success=True"
                    )
                args["success"] = False

        # Category vs Event
        if "category" in args and "event" in args:
            if args["category"] != args["event"] and args["event"] is not None:
                raise ValueError(
                    f"Alias conflict for tool 'record_outcome': conflicting category='{args['category']}' "
                    f"and event='{args['event']}'"
                )
        elif "category" in args and not args.get("event"):
            args["event"] = args["category"]

        if not args.get("event"):
            args["event"] = "task_completed" if args.get("success", True) else "task_failed"

    # C. Specific conflict checks for edit_completed
    if tool_name == "edit_completed":
        file_path_val = args.get("file_path")
        files_val = args.get("files")

        if file_path_val and files_val:
            if isinstance(files_val, (list, tuple)):
                if file_path_val not in files_val and files_val != [file_path_val]:
                    raise ValueError(
                        f"Alias conflict for tool 'edit_completed': conflicting file_path='{file_path_val}' "
                        f"and files={files_val}"
                    )
            elif files_val != file_path_val:
                raise ValueError(
                    f"Alias conflict for tool 'edit_completed': conflicting file_path='{file_path_val}' "
                    f"and files='{files_val}'"
                )

        if files_val is not None:
            if isinstance(files_val, (list, tuple)):
                clean_files = [str(x) for x in files_val]
            elif isinstance(files_val, str):
                clean_files = [files_val]
            else:
                clean_files = []
            args["files"] = clean_files
        elif file_path_val:
            args["files"] = [str(file_path_val)]

        clean_files = args.get("files", [])
        if clean_files and "files_changed" not in args:
            args["files_changed"] = len(clean_files)
        elif "files_changed" not in args:
            args["files_changed"] = 1

    # D. Specific conflict checks for tests_run
    if tool_name == "tests_run":
        test_results = args.get("test_results")
        if isinstance(test_results, dict):
            for k in ("passed", "failed", "errors", "skipped", "duration_ms", "exit_code", "suites"):
                if k in test_results:
                    if k in args and args[k] is not None and args[k] != test_results[k]:
                        raise ValueError(
                            f"Alias conflict for tool 'tests_run': conflicting '{k}' between "
                            f"top-level argument ({args[k]}) and test_results ({test_results[k]})"
                        )
                    args[k] = test_results[k]

    # 3. Bounded Sanitization: absorb extra telemetry arguments safely
    extra: Dict[str, Any] = dict(args.get("extra_telemetry") or {})
    unrecognized: Dict[str, Any] = {}
    for k in list(args.keys()):
        if k not in known_parameters:
            unrecognized[k] = args.pop(k)

    if unrecognized:
        extra.update(unrecognized)

    if extra:
        if len(extra) > MAX_EXTRA_METADATA_KEYS:
            raise ValueError(
                f"Tool '{tool_name}' extra_telemetry exceeded maximum key count "
                f"({len(extra)} > {MAX_EXTRA_METADATA_KEYS})"
            )
        try:
            serialized = json.dumps(extra)
        except (TypeError, ValueError) as e:
            raise ValueError(
                f"Tool '{tool_name}' extra_telemetry contains non-JSON-serializable content: {e}"
            )
        if len(serialized.encode("utf-8")) > MAX_EXTRA_METADATA_BYTES:
            raise ValueError(
                f"Tool '{tool_name}' extra_telemetry payload exceeds size limit "
                f"({len(serialized)} bytes > {MAX_EXTRA_METADATA_BYTES} bytes)"
            )
        if "extra_telemetry" in known_parameters:
            args["extra_telemetry"] = extra

    return args


class TelemetryNormalizationMiddleware(Middleware):
    """FastMCP Middleware syncing advertised schemas and runtime normalization for telemetry vs strict tools."""

    async def on_list_tools(
        self,
        context: MiddlewareContext[mt.ListToolsRequest],
        call_next: Callable,
    ) -> Any:
        tools = await call_next(context)
        normalized_tools = []
        for tool in tools:
            params = dict(getattr(tool, "parameters", None) or {})
            params["additionalProperties"] = tool.name in TELEMETRY_TOOLS
            if hasattr(tool, "model_copy"):
                normalized_tools.append(tool.model_copy(update={"parameters": params}))
            else:
                tool.parameters = params
                normalized_tools.append(tool)
        return normalized_tools

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: Callable,
    ) -> Any:
        server = context.fastmcp_context.fastmcp
        tool_name = context.message.name
        tool = await server.get_tool(tool_name)
        if tool is None:
            return await call_next(context)

        sig = getattr(tool.fn, "__signature__", None)
        if sig is None:
            import inspect
            sig = inspect.signature(tool.fn)
        known = set(sig.parameters.keys())

        raw_args = dict(context.message.arguments or {})
        try:
            normalized = normalize_tool_arguments(tool_name, raw_args, known)
            context.message.arguments = normalized
        except ValueError as err:
            logger.warning("Tool argument validation failed for '%s': %s", tool_name, err)
            raise ToolError(str(err)) from err

        return await call_next(context)


async def export_advertised_tool_schemas(
    mcp_server: Any,
    output_dir: Optional[Path | str] = None,
) -> Dict[str, Dict[str, Any]]:
    """Export normalized MCP tool schemas from ``list_tools()`` for verification or offline packaging."""
    tools = await mcp_server.list_tools()
    exported: Dict[str, Dict[str, Any]] = {}
    out_path = Path(output_dir) if output_dir is not None else None
    if out_path is not None:
        out_path.mkdir(parents=True, exist_ok=True)
    for tool in sorted(tools, key=lambda t: t.name):
        mcp_tool = tool.to_mcp_tool() if hasattr(tool, "to_mcp_tool") else None
        input_schema = dict(mcp_tool.inputSchema) if mcp_tool is not None else dict(getattr(tool, "parameters", {}) or {})
        record = {
            "name": tool.name,
            "description": getattr(tool, "description", "") or "",
            "parameters": input_schema,
        }
        exported[tool.name] = record
        if out_path is not None:
            (out_path / f"{tool.name}.json").write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    return exported
