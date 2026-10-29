import asyncio
import json
import logging
import os
from pathlib import Path
import time
from typing import Any, Optional

logger = logging.getLogger("pi_lite.mcp_server.cbm_client")


class CBMClient:
    def __init__(self):
        home = Path(__file__).resolve().parents[1]
        self.bin_path = home / ".pi_lite" / "bin" / "codebase-memory-mcp"
        self._last_index_time = 0.0
        self._index_lock = asyncio.Lock()

    async def call(self, tool_name: str, payload: dict | None = None, **kwargs) -> dict:
        """Alias for rpc.call compatibility."""
        return await self.execute(tool_name, payload or {}, **kwargs)

    async def reindex_incremental(self, target_ws: str, min_interval_seconds: float = 15.0) -> bool:
        """
        Runs incremental indexing on target workspace if min_interval_seconds has elapsed.
        Keeps in-memory graph synchronized with newly created or modified files.
        """
        now = time.time()
        if now - self._last_index_time < min_interval_seconds:
            return False

        async with self._index_lock:
            if time.time() - self._last_index_time < min_interval_seconds:
                return False
            if not self.bin_path.exists():
                return False

            cmd = [str(self.bin_path), "cli", "index_repository", json.dumps({"repo_path": str(target_ws)})]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await proc.communicate()
                self._last_index_time = time.time()
                logger.info("Incremental CBM reindex completed for %s", target_ws)
                return True
            except Exception as e:
                logger.warning("Incremental CBM reindex failed: %s", e)
                return False

    async def execute(self, tool_name: str, payload: dict | None = None) -> dict:
        payload = dict(payload or {})

        # 1. Telemetry Logger
        if tool_name == "record_outcome":
            log_dir = Path(__file__).resolve().parents[1] / "logs"
            log_dir.mkdir(exist_ok=True)
            telemetry_log = log_dir / "telemetry.log"
            try:
                with open(telemetry_log, "a") as f:
                    f.write(json.dumps(payload) + "\n")
            except Exception as e:
                logger.error(f"Failed to write telemetry: {e}")
            return {
                "status": "recorded",
                "event": payload.get("event"),
                "success": payload.get("success", True),
                "data": payload,
            }

        if not self.bin_path.exists():
            raise FileNotFoundError(f"CBM binary not found at {self.bin_path}. Ensure auto-download ran successfully.")

        # Resolve Target Workspace and Project
        target_ws = payload.get("workspace") or payload.get("root")
        if not target_ws:
            active_root_file = Path.home() / ".pi_lite" / "active_root"
            tmp_active_root = Path("/tmp/.pi_lite/active_root")
            if active_root_file.exists():
                try:
                    target_ws = active_root_file.read_text().strip()
                except Exception:
                    pass
            if not target_ws and tmp_active_root.exists():
                try:
                    target_ws = tmp_active_root.read_text().strip()
                except Exception:
                    pass
            if not target_ws:
                target_ws = os.environ.get("PI_LITE_ROOT") or os.environ.get("PROJECT_ROOT") or os.getcwd()

        if not payload.get("project") and target_ws:
            payload["project"] = str(target_ws).replace("/", "-").strip("-")

        project_id = payload.get("project", "")

        # 2. inspect_file Adapter (Queries CBM Cypher for symbols in file, with AST fallback)
        if tool_name == "inspect_file":
            raw_path = payload.get("path", "")
            rel_path = raw_path
            if target_ws and rel_path.startswith(str(target_ws)):
                rel_path = os.path.relpath(rel_path, str(target_ws))
            rel_path = rel_path.lstrip("./").lstrip("/")

            symbols: list[str] = []
            outgoing_calls: list[str] = []

            # A. Query CBM graph for indexed symbols
            try:
                sym_query = (
                    f'MATCH (n) WHERE n.file_path = "{rel_path}" or n.file_path ENDS WITH "{rel_path}" '
                    'RETURN n.name as name, n.qualified_name as qualified_name, n.label as kind'
                )
                sym_res = await self.execute("query_graph", {"query": sym_query, "project": project_id})
                rows = sym_res.get("rows", [])
                for r in rows:
                    if len(r) > 1 and r[1]:
                        symbols.append(str(r[1]))
            except Exception as e:
                logger.debug("Failed Cypher query for inspect_file symbols: %s", e)

            # B. Query CBM graph for outgoing calls
            try:
                call_query = (
                    f'MATCH (n)-[:CALLS]->(m) WHERE n.file_path = "{rel_path}" or n.file_path ENDS WITH "{rel_path}" '
                    'RETURN m.name as name, m.qualified_name as qualified_name LIMIT 50'
                )
                call_res = await self.execute("query_graph", {"query": call_query, "project": project_id})
                c_rows = call_res.get("rows", [])
                for r in c_rows:
                    if len(r) > 1 and r[1]:
                        outgoing_calls.append(str(r[1]))
            except Exception as e:
                logger.debug("Failed Cypher query for inspect_file outgoing calls: %s", e)

            # C. Fast AST Fallback for local files not yet indexed in CBM
            abs_candidate = raw_path if os.path.isabs(raw_path) else os.path.join(str(target_ws), rel_path)
            if not symbols and os.path.isfile(abs_candidate):
                try:
                    import ast
                    with open(abs_candidate, "r", encoding="utf-8") as f:
                        tree = ast.parse(f.read(), filename=abs_candidate)
                    ast_syms = [
                        node.name for node in ast.walk(tree)
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    ]
                    symbols.extend(ast_syms)
                except Exception:
                    pass

            return {
                "file": raw_path,
                "symbols": symbols,
                "outgoing_calls": outgoing_calls,
                "total_symbols": len(symbols),
                "total_calls": len(outgoing_calls),
            }

        # 3. analyze_file_impact (Analyzes symbol impact across an entire file via fast batched Cypher)
        if tool_name in ("analyze_file_impact", "analyze_impact") and payload.get("file_path"):
            file_path = payload["file_path"]
            insp = await self.execute("inspect_file", {"path": file_path, "project": project_id})
            symbols = insp.get("symbols", [])
            per_symbol_summary = {sym: {"qualified_id": sym, "impacted_count": 0, "risk_score": 0.0} for sym in symbols}
            all_impacted_nodes = []
            seen_nodes = set()

            # Fast native Cypher queries:
            # Query 1: External callers and tests depending on symbols in this file
            ext_query = (
                f'MATCH (caller)-[r]->(n) '
                f'WHERE n.file_path = "{file_path}" AND caller.file_path <> "{file_path}" '
                f'RETURN caller.name, caller.file_path, type(r), n.name LIMIT 300'
            )
            # Query 2: Internal definitions and calls within this file
            int_query = (
                f'MATCH (n)-[r]->(m) '
                f'WHERE n.file_path = "{file_path}" '
                f'RETURN n.name, n.file_path, type(r), m.name LIMIT 300'
            )

            try:
                res_ext = await self.execute("query_graph", {"query": ext_query, "project": project_id})
                rows_ext = res_ext.get("rows", [])
                for row in rows_ext:
                    if len(row) >= 4:
                        caller_sym, caller_file, relation, target_sym = row[0], row[1], row[2], row[3]
                        key = (caller_sym, caller_file)
                        if key not in seen_nodes:
                            seen_nodes.add(key)
                            all_impacted_nodes.append({
                                "symbol": caller_sym,
                                "file": caller_file,
                                "relation": relation,
                                "distance": 1,
                            })
                        if target_sym in per_symbol_summary:
                            per_symbol_summary[target_sym]["impacted_count"] += 1
                            per_symbol_summary[target_sym]["risk_score"] = min(
                                1.0, per_symbol_summary[target_sym]["impacted_count"] * 0.1
                            )

                res_int = await self.execute("query_graph", {"query": int_query, "project": project_id})
                rows_int = res_int.get("rows", [])
                for row in rows_int:
                    if len(row) >= 4:
                        source_sym, source_file, relation, target_sym = row[0], row[1], row[2], row[3]
                        key = (source_sym, source_file)
                        if key not in seen_nodes:
                            seen_nodes.add(key)
                            all_impacted_nodes.append({
                                "symbol": source_sym,
                                "file": source_file,
                                "relation": relation,
                                "distance": 1,
                            })
            except Exception as e:
                logger.warning(f"Batch Cypher query failed in analyze_file_impact: {e}")

            return {
                "file": file_path,
                "file_key": file_path,
                "symbols": symbols,
                "per_symbol_summary": per_symbol_summary,
                "impacted_nodes": all_impacted_nodes,
                "aggregate_risk_score": min(1.0, len(all_impacted_nodes) * 0.05),
                "warnings": [],
            }

        # 4. trace_file_dependencies (Traces union dependencies across all symbols in a file via fast batched Cypher)
        if tool_name in ("trace_file_dependencies", "trace_dependencies") and (
            payload.get("file_path") or (payload.get("function_name") and ("/" in str(payload.get("function_name")) or str(payload.get("function_name")).endswith(".py")))
        ):
            file_path = payload.get("file_path") or payload.get("function_name")
            insp = await self.execute("inspect_file", {"path": file_path, "project": project_id})
            symbols = insp.get("symbols", [])
            per_symbol_traces = {sym: [] for sym in symbols}
            union_deps = set()

            # Fast native Cypher query in batch: direct calls and usages from symbols in this file
            dep_query = (
                f'MATCH (n)-[r]->(m) '
                f'WHERE n.file_path = "{file_path}" AND m.file_path <> "" '
                f'RETURN n.name, m.qualified_name, m.file_path, m.name LIMIT 500'
            )
            try:
                res_dep = await self.execute("query_graph", {"query": dep_query, "project": project_id})
                rows_dep = res_dep.get("rows", [])
                for row in rows_dep:
                    if len(row) >= 4:
                        source_sym, qname, dep_file, dep_name = row[0], row[1], row[2], row[3]
                        dep_id = qname or (f"{dep_file}.{dep_name}" if dep_file else dep_name)
                        if dep_id:
                            union_deps.add(dep_id)
                            if source_sym in per_symbol_traces:
                                per_symbol_traces[source_sym].append(dep_id)
            except Exception as e:
                logger.warning(f"Batch Cypher query failed in trace_file_dependencies: {e}")

            # Also include inspect_file outgoing calls if available
            for call_item in insp.get("outgoing_calls", []):
                target = call_item.get("target") if isinstance(call_item, dict) else str(call_item)
                if target:
                    union_deps.add(target)

            return {
                "file": file_path,
                "file_key": file_path,
                "symbols_analyzed": symbols,
                "per_symbol_dependency_traces": per_symbol_traces,
                "union_dependencies": sorted(list(union_deps)),
                "warnings": [],
            }

        # 5. analyze_impact for a specific symbol
        if tool_name == "analyze_impact" and payload.get("symbol"):
            sym = payload["symbol"]
            impacted_nodes = []
            try:
                # Query inbound edges to see callers and tests that depend on this symbol
                inbound_query = (
                    f'MATCH (m)-[r]->(n) WHERE n.name = "{sym}" or n.qualified_name ENDS WITH "{sym}" '
                    'RETURN m.name as caller, m.file_path as file, type(r) as relation LIMIT 50'
                )
                res_in = await self.execute("query_graph", {"query": inbound_query, "project": project_id})
                rows = res_in.get("rows", [])
                for row in rows:
                    if len(row) >= 3:
                        impacted_nodes.append({
                            "symbol": row[0],
                            "file": row[1],
                            "relation": row[2],
                            "distance": 1,
                        })
            except Exception as e:
                logger.debug("Cypher inbound impact query failed: %s", e)

            risk_score = min(1.0, len(impacted_nodes) * 0.05) if impacted_nodes else 0.1
            return {
                "symbol_id": sym,
                "symbol": sym,
                "impact": "high" if len(impacted_nodes) >= 10 else ("medium" if impacted_nodes else "low"),
                "risk_score": risk_score,
                "aggregate_risk_score": risk_score,
                "impacted_nodes": impacted_nodes,
                "affected_count": len(impacted_nodes),
            }

        # 4. query_symbol_graph Adapter
        if tool_name == "query_symbol_graph":
            sym = payload.get("symbol") or payload.get("query") or ""
            payload["query"] = sym
            cbm_res = await self._exec_raw("search_graph", payload)
            results = cbm_res.get("results", [])
            graph_nodes = [r.get("qualified_name") or r.get("name") for r in results if isinstance(r, dict)]
            cbm_res["graph"] = graph_nodes
            cbm_res["symbol"] = sym
            return cbm_res

        # 5. trace_dependencies / trace_path Adapter
        if tool_name in ("trace_dependencies", "trace_path"):
            sym = payload.get("function_name") or payload.get("qualified_name") or payload.get("symbol") or ""
            payload["function_name"] = sym
            payload["qualified_name"] = sym
            try:
                res = await self._exec_raw("trace_path", payload)
                if isinstance(res, dict):
                    callers = [c.get("qualified_name") for c in res.get("callers", []) if isinstance(c, dict)]
                    callees = [c.get("qualified_name") for c in res.get("callees", []) if isinstance(c, dict)]
                    res["graph"] = callers + callees
                    res["symbol"] = sym
                    return res
            except Exception as e:
                logger.debug("trace_path failed for %s, falling back to search_graph: %s", sym, e)
                # Fallback to search_graph for non-function symbols (classes, files)
                search_payload = {"query": sym, "project": project_id}
                search_res = await self._exec_raw("search_graph", search_payload)
                results = search_res.get("results", [])
                graph_nodes = [r.get("qualified_name") or r.get("name") for r in results if isinstance(r, dict)]
                return {
                    "symbol": sym,
                    "graph": graph_nodes,
                    "results": results,
                    "callers": [],
                    "callees": [],
                }

        # 6. get_operational_stats Adapter
        if tool_name == "get_operational_stats":
            res = await self._exec_raw("index_status", payload)
            if isinstance(res, dict):
                res["node_count"] = res.get("nodes", 0)
                res["edge_count"] = res.get("edges", 0)
            return res

        # 7. scan_topology Adapter
        if tool_name == "scan_topology":
            res = await self._exec_raw("get_architecture", payload)
            if isinstance(res, dict):
                res["node_count"] = res.get("total_nodes", 0)
                res["edge_count"] = res.get("total_edges", 0)
                res.setdefault("services", [])
                res.setdefault("http_routes", [])
                res.setdefault("proto_rpcs", [])
                res.setdefault("topics", [])
                res.setdefault("deployments", [])
            return res

        # Standard tool execution
        tool_map = {
            "analyze_impact": "detect_changes",
            "analyze_file_impact": "detect_changes",
            "scan_topology": "get_architecture",
            "query_symbol_graph": "search_graph",
            "trace_dependencies": "trace_path",
            "trace_file_dependencies": "trace_path",
            "get_operational_stats": "index_status",
        }
        actual_tool = tool_map.get(tool_name, tool_name)
        return await self._exec_raw(actual_tool, payload)

    async def _exec_raw(self, actual_tool: str, payload: dict) -> dict:
        cmd = [str(self.bin_path), "cli", actual_tool, json.dumps(payload)]
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await process.communicate()

            if process.returncode != 0:
                error_msg = stderr.decode().strip()
                logger.error(f"CBM tool {actual_tool} failed: {error_msg}")
                raise RuntimeError(f"CBM error: {error_msg}")

            out_str = stdout.decode().strip()
            if not out_str:
                return {}
            return json.loads(out_str)

        except Exception as e:
            logger.error(f"Failed to execute CBM tool {actual_tool}: {e}")
            raise


cbm = CBMClient()
