import asyncio
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any, Optional
from mcp_server.working_tree_overlay import WorkingTreeOverlay
from mcp_server.cbm_sqlite import SQLiteReadAdapter, CBMDatabaseError
from mcp_server.worktree_resolver import resolve_database_route, RouteType, DatabaseRoute
from mcp_server.cbm_shadow import (
    ShadowAuditLedger,
    ShadowComparisonResult,
    compare_inspect_results,
    compare_analyze_impact_results,
)

logger = logging.getLogger("pi_lite.mcp_server.cbm_client")

_DEFAULT_MAX_CONCURRENCY = 4
_GLOBAL_PROCESS_SEMAPHORE = asyncio.Semaphore(_DEFAULT_MAX_CONCURRENCY)

_env_read = os.environ.get("CBM_SQLITE_READ_ENABLED")
_env_shadow = os.environ.get("CBM_SQLITE_SHADOW_ENABLED")

if _env_read is not None:
    CBM_SQLITE_READ_ENABLED = _env_read.lower() in ("true", "1", "yes")
else:
    # GA Default: SQLite Read Enabled by default, unless shadow mode is explicitly enabled
    CBM_SQLITE_READ_ENABLED = not (_env_shadow and _env_shadow.lower() in ("true", "1", "yes"))

CBM_SQLITE_SHADOW_ENABLED = (_env_shadow.lower() in ("true", "1", "yes")) if _env_shadow else False


def normalize_and_sanitize_path(raw_path: str, target_ws: str | Path | None = None) -> tuple[str, str]:
    """
    Normalizes path to POSIX forward slashes, strips leading './' or '/',
    computes workspace-relative path, and escapes quotes/backslashes for Cypher.
    Returns (clean_raw_path, clean_rel_path).
    """
    norm_raw = str(raw_path).replace("\\", "/").strip()
    norm_rel = norm_raw
    if target_ws:
        norm_ws = str(target_ws).replace("\\", "/").rstrip("/")
        if norm_rel.startswith(norm_ws):
            norm_rel = norm_rel[len(norm_ws):].lstrip("/")
    norm_rel = norm_rel.lstrip("./").lstrip("/")
    clean_raw = norm_raw.replace('"', '\\"')
    clean_rel = norm_rel.replace('"', '\\"')
    return clean_raw, clean_rel


class CBMClient:
    def __init__(
        self,
        semaphore: asyncio.Semaphore | None = None,
        telemetry_db_path: Path | str | None = None,
        log_dir: Path | str | None = None,
    ):
        home = Path(__file__).resolve().parents[1]
        self.bin_path = home / ".pi_lite" / "bin" / "codebase-memory-mcp"
        self._last_index_time = 0.0
        self._index_lock = asyncio.Lock()
        self.max_concurrency = _DEFAULT_MAX_CONCURRENCY
        self._process_semaphore = semaphore or _GLOBAL_PROCESS_SEMAPHORE
        self.subprocess_timeout = 8.0
        self.sqlite_adapter = SQLiteReadAdapter(
            max_workers=self.max_concurrency,
            busy_timeout_ms=5000,
        )
        self.shadow_ledger = ShadowAuditLedger(max_records=1000)
        self.log_dir = Path(log_dir) if log_dir else (home / "logs")
        self.telemetry_db_path = Path(telemetry_db_path) if telemetry_db_path else (self.log_dir / "telemetry_events.db")
        self._ensure_telemetry_db_initialized()

    def _ensure_telemetry_db_initialized(self) -> None:
        """Initializes durable SQLite telemetry deduplication database with WAL mode."""
        try:
            self.telemetry_db_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(self.telemetry_db_path), timeout=5.0) as conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA busy_timeout=5000;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS telemetry_events (
                        event_id TEXT PRIMARY KEY,
                        payload_hash TEXT NOT NULL,
                        receipt_json TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_telemetry_events_hash ON telemetry_events (payload_hash);"
                )
                conn.commit()
        except Exception as e:
            logger.warning(f"Failed to initialize telemetry database at {self.telemetry_db_path}: {e}")

    def get_shadow_summary(self) -> dict:
        """Returns the summary statistics of all recorded shadow comparative runs."""
        return self.shadow_ledger.get_summary()

    def get_shadow_records(self) -> list[ShadowComparisonResult]:
        """Returns the full list of shadow comparison records."""
        return self.shadow_ledger.get_records()

    def clear_shadow_records(self) -> None:
        """Clears recorded shadow comparison history."""
        self.shadow_ledger.clear()

    def get_db_path(self, project_id: str) -> Path:
        """Returns the canonical path to the project's CBM SQLite database."""
        return Path.home() / ".cache" / "codebase-memory-mcp" / f"{project_id}.db"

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

    async def build_generation(self, target_ws: str, generation_id: str, custom_cache_root: Optional[Path] = None) -> Path:
        """
        Builds a new database generation using the real CBM indexer binary.
        Directs CBM to write exclusively to a generation-isolated cache directory
        using the CBM_CACHE_DIR environment variable.
        Ensures the active database is completely unmodified during indexing.
        """
        project_id = str(target_ws).replace("/", "-").strip("-")
        canon_path = self.get_db_path(project_id)
        parent_cache = custom_cache_root or canon_path.parent
        gen_cache_dir = parent_cache / f"gen_{generation_id}"
        gen_cache_dir.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["CBM_CACHE_DIR"] = str(gen_cache_dir)

        cmd = [str(self.bin_path), "cli", "index_repository", json.dumps({"repo_path": str(target_ws)})]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"CBM generation indexer failed ({proc.returncode}): {stderr.decode()}")

        gen_db_path = gen_cache_dir / f"{project_id}.db"
        if not gen_db_path.exists():
            raise FileNotFoundError(f"CBM indexer did not produce expected database at {gen_db_path}")

        return gen_db_path

    async def execute(self, tool_name: str, payload: dict | None = None, **kwargs) -> dict:
        payload = dict(payload or {})

        # 1. Telemetry Logger & Receiver-Side Durable Idempotent Deduplication
        if tool_name == "record_outcome":
            log_dir = self.log_dir
            event_id = payload.get("event_id")

            if event_id:
                canonical = {k: v for k, v in payload.items() if k not in ("client_sent_at", "transient_meta")}
                payload_hash = hashlib.sha256(json.dumps(canonical, sort_keys=True).encode("utf-8")).hexdigest()

                try:
                    with sqlite3.connect(str(self.telemetry_db_path), timeout=5.0) as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "SELECT payload_hash, receipt_json FROM telemetry_events WHERE event_id = ?",
                            (str(event_id),),
                        )
                        row = cursor.fetchone()
                        if row is not None:
                            existing_hash, receipt_json_str = row
                            if existing_hash == payload_hash:
                                # Same event_id + same payload -> return existing receipt, skip append
                                receipt = json.loads(receipt_json_str)
                                receipt["idempotent_replay"] = True
                                return receipt
                            else:
                                # Same event_id + different payload -> reject as integrity conflict
                                logger.warning(
                                    "Integrity conflict: event_id '%s' received with differing payload hash (%s != %s)",
                                    event_id, payload_hash, existing_hash,
                                )
                                return {
                                    "status": "rejected",
                                    "event": payload.get("event"),
                                    "event_id": event_id,
                                    "error": f"Integrity conflict: event_id '{event_id}' already registered with different payload",
                                    "success": False,
                                    "data": payload,
                                }
                except Exception as db_err:
                    logger.warning(f"Durable dedup query error: {db_err}")

            try:
                log_dir.mkdir(exist_ok=True)
                telemetry_log = log_dir / "telemetry.log"
                with open(telemetry_log, "a") as f:
                    f.write(json.dumps(payload) + "\n")

                res = {
                    "status": "recorded",
                    "event": payload.get("event"),
                    "success": payload.get("success", True),
                    "data": payload,
                }
                if event_id:
                    res["event_id"] = event_id
                    try:
                        with sqlite3.connect(str(self.telemetry_db_path), timeout=5.0) as conn:
                            conn.execute(
                                """
                                INSERT INTO telemetry_events (event_id, payload_hash, receipt_json)
                                VALUES (?, ?, ?)
                                """,
                                (str(event_id), payload_hash, json.dumps(res)),
                            )
                            conn.commit()
                    except sqlite3.IntegrityError:
                        # Concurrent race: another worker persisted this event_id
                        try:
                            with sqlite3.connect(str(self.telemetry_db_path), timeout=5.0) as conn:
                                cursor = conn.cursor()
                                cursor.execute(
                                    "SELECT payload_hash, receipt_json FROM telemetry_events WHERE event_id = ?",
                                    (str(event_id),),
                                )
                                race_row = cursor.fetchone()
                                if race_row and race_row[0] == payload_hash:
                                    race_receipt = json.loads(race_row[1])
                                    race_receipt["idempotent_replay"] = True
                                    return race_receipt
                        except Exception:
                            pass
                    except Exception as db_err:
                        logger.warning(f"Durable dedup insert error: {db_err}")

                return res
            except Exception as e:
                logger.error(f"Failed to write telemetry: {e}")
                return {
                    "status": "failed",
                    "event": payload.get("event"),
                    "event_id": event_id,
                    "success": False,
                    "error": f"Failed to write telemetry: {e}",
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

        # Validate Feature-Flag Precedence Matrix
        if "use_sqlite" in kwargs:
            read_flag = bool(kwargs["use_sqlite"])
        elif kwargs.get("shadow_mode"):
            read_flag = False
        else:
            read_flag = CBM_SQLITE_READ_ENABLED

        if "shadow_mode" in kwargs:
            shadow_flag = bool(kwargs["shadow_mode"])
        else:
            shadow_flag = CBM_SQLITE_SHADOW_ENABLED

        if read_flag and shadow_flag:
            raise ValueError(
                "Unsupported configuration: both CBM_SQLITE_READ_ENABLED and CBM_SQLITE_SHADOW_ENABLED "
                "are enabled. Precedence between SQLite authority and shadow comparison is undefined. "
                "Select either READ_ENABLED=true (authoritative SQLite with CLI fallback) or "
                "SHADOW_ENABLED=true (authoritative CLI with SQLite shadow comparison)."
            )

        # 2. inspect_file Adapter (Queries CBM Cypher or direct SQLite for symbols in file, with AST fallback)
        if tool_name == "inspect_file":
            t_mcp_start = time.perf_counter()
            adapter_total_ms = 0.0
            queue_wait_ms = 0.0
            sqlite_exec_ms = 0.0
            raw_path = payload.get("path", "")
            clean_raw, clean_rel = normalize_and_sanitize_path(raw_path, target_ws)
            rel_path = clean_rel

            symbols: list[str] = []
            outgoing_calls: list[str] = []
            symbols_data: list[dict] = []

            # Fast Path: Direct Read-Only SQLite if enabled or explicitly requested
            use_sqlite = read_flag
            shadow_mode = shadow_flag
            sqlite_success = False

            route = resolve_database_route(target_ws)
            explicit_project = payload.get("project")
            if explicit_project and explicit_project not in (route.target_project_id, route.effective_project_id):
                active_project_id = explicit_project
                active_ws = target_ws
                active_db_path = self.get_db_path(explicit_project)
                is_safe = active_db_path.exists()
            else:
                active_db_path = route.db_path
                active_project_id = route.effective_project_id
                active_ws = route.effective_workspace
                is_safe = route.is_safe and bool(active_db_path)

            if use_sqlite and is_safe and active_db_path:
                t_adapt_start = time.perf_counter()
                try:
                    await self.sqlite_adapter.validate_schema(str(active_db_path), str(active_ws), active_project_id)
                    res_sqlite = await self.sqlite_adapter.inspect_file(
                        str(active_db_path), active_project_id, clean_rel, clean_raw, limit_calls=50
                    )
                    adapter_total_ms = (time.perf_counter() - t_adapt_start) * 1000.0
                    symbols = res_sqlite.get("symbols", [])
                    symbols_data = res_sqlite.get("symbols_data", [])
                    outgoing_calls = res_sqlite.get("outgoing_calls", [])
                    sqlite_success = True
                    snap = self.sqlite_adapter.get_telemetry_snapshot()
                    queue_wait_ms = snap["queue_wait_ms"]["p50"]
                    sqlite_exec_ms = snap["sqlite_exec_ms"]["p50"]
                except Exception as e:
                    adapter_total_ms = (time.perf_counter() - t_adapt_start) * 1000.0
                    logger.warning("Direct SQLite inspect_file fast path failed (%s), falling back to CBM CLI", e)
                    symbols = []
                    outgoing_calls = []
                    symbols_data = []
            elif use_sqlite and not is_safe:
                logger.debug(
                    "SQLite fast path not safe for workspace %s (%s); using CBM CLI fallback",
                    target_ws, route.divergence_reason or "unknown"
                )

            if not sqlite_success:
                t_cli_start = time.perf_counter()
                cypher_project = active_project_id if route.is_aliased else project_id
                # A & B. Query CBM graph for indexed symbols and outgoing calls concurrently
                # Enforce exact match or directory-boundary suffix match to prevent substring collisions
                sym_query = (
                    f'MATCH (n) WHERE (n.file_path = "{clean_rel}" OR n.file_path = "{clean_raw}" OR n.file_path ENDS WITH "/{clean_rel}") '
                    'RETURN n.name as name, n.qualified_name as qualified_name, n.label as kind'
                )
                call_query = (
                    f'MATCH (n)-[:CALLS]->(m) WHERE (n.file_path = "{clean_rel}" OR n.file_path = "{clean_raw}" OR n.file_path ENDS WITH "/{clean_rel}") '
                    'RETURN m.name as name, m.qualified_name as qualified_name LIMIT 50'
                )

                res_sym, res_calls = await asyncio.gather(
                    self.execute("query_graph", {"query": sym_query, "project": cypher_project}),
                    self.execute("query_graph", {"query": call_query, "project": cypher_project}),
                    return_exceptions=True,
                )
                cli_latency_ms = (time.perf_counter() - t_cli_start) * 1000.0

                if isinstance(res_sym, Exception):
                    logger.debug("Failed Cypher query for inspect_file symbols: %s", res_sym)
                elif isinstance(res_sym, dict):
                    rows = res_sym.get("rows", [])
                    for r in rows:
                        if len(r) > 1 and r[1]:
                            symbols.append(str(r[1]))
                            symbols_data.append({
                                "name": r[0] if len(r) > 0 else "",
                                "qualified_name": r[1],
                                "kind": r[2] if len(r) > 2 else "Symbol",
                            })

                cli_calls_count = 0
                if isinstance(res_calls, Exception):
                    logger.debug("Failed Cypher query for inspect_file outgoing calls: %s", res_calls)
                elif isinstance(res_calls, dict):
                    c_rows = res_calls.get("rows", [])
                    cli_calls_count = len(c_rows)
                    for r in c_rows:
                        if len(r) > 1 and r[1]:
                            outgoing_calls.append(str(r[1]))

                # Deterministic sorting
                symbols = sorted(list(dict.fromkeys(symbols)))
                outgoing_calls = sorted(list(dict.fromkeys(outgoing_calls)))

                # Shadow execution & comparative verification
                if shadow_mode:
                    t_sql_start = time.perf_counter()
                    try:
                        db_target = active_db_path or self.get_db_path(project_id)
                        if not is_safe or not db_target or not db_target.exists():
                            raise CBMDatabaseError(f"Database route unsafe for workspace: {route.divergence_reason or 'database not found'}")
                        await self.sqlite_adapter.validate_schema(str(db_target), str(active_ws), active_project_id)
                        res_sqlite = await self.sqlite_adapter.inspect_file(
                            str(db_target), active_project_id, clean_rel, clean_raw, limit_calls=50
                        )
                        sql_latency_ms = (time.perf_counter() - t_sql_start) * 1000.0
                        cli_trunc = cli_calls_count >= 50
                        sql_trunc = bool(res_sqlite.get("is_truncated", False))
                        comp = compare_inspect_results(
                            raw_path=raw_path,
                            cli_symbols=symbols,
                            cli_calls=outgoing_calls,
                            sqlite_symbols=res_sqlite.get("symbols", []),
                            sqlite_calls=res_sqlite.get("outgoing_calls", []),
                            cli_latency_ms=cli_latency_ms,
                            sqlite_latency_ms=sql_latency_ms,
                            limit_calls=50,
                            cli_truncated=cli_trunc,
                            sqlite_truncated=sql_trunc,
                        )
                        self.shadow_ledger.record(comp)
                        if not comp.is_equivalent:
                            logger.warning("Shadow divergence in inspect_file for %s: %s", raw_path, comp.differences)
                        else:
                            logger.debug("Shadow match in inspect_file for %s (CLI: %.2fms, SQLite: %.2fms)", raw_path, cli_latency_ms, sql_latency_ms)
                    except Exception as e:
                        sql_latency_ms = (time.perf_counter() - t_sql_start) * 1000.0
                        logger.warning("Shadow SQLite execution failed for inspect_file %s: %s", raw_path, e)
                        err_comp = ShadowComparisonResult(
                            tool="inspect_file",
                            target=raw_path,
                            is_equivalent=False,
                            cli_latency_ms=cli_latency_ms,
                            sqlite_latency_ms=sql_latency_ms,
                            differences=[f"SQLite shadow execution exception: {e}"],
                        )
                        self.shadow_ledger.record(err_comp)

            # C. Working-Tree Symbol Graph Overlay (P2)
            # Evaluates working-tree, staged, and untracked changes, taking precedence over stale committed symbols
            t_overlay_start = time.perf_counter()
            overlay = WorkingTreeOverlay(target_ws or os.getcwd())
            analysis = await overlay.get_effective_file_analysis_async(
                raw_path=raw_path,
                cbm_symbols=symbols,
                cbm_calls=outgoing_calls,
            )
            overlay_ms = (time.perf_counter() - t_overlay_start) * 1000.0
            mcp_request_total_ms = (time.perf_counter() - t_mcp_start) * 1000.0

            effective_symbols = [s["qualified_name"] for s in analysis.get("symbols", [])]
            effective_calls = analysis.get("outgoing_calls", outgoing_calls)

            resp_warnings = list(analysis.get("warnings", []))
            if analysis.get("parse_error"):
                resp_warnings.append(f"Working-tree parser error: {analysis['parse_error']}")

            overlay_timings = analysis.get("_timings", {})
            return {
                "file": raw_path,
                "symbols": effective_symbols,
                "symbols_data": analysis.get("symbols", []),
                "outgoing_calls": effective_calls,
                "total_symbols": len(effective_symbols),
                "total_calls": len(effective_calls),
                "status": analysis.get("status", "COMMITTED"),
                "source_layer": analysis.get("source_layer", "committed"),
                "is_deleted": analysis.get("is_deleted", False),
                "overlay_available": analysis.get("overlay_available", True),
                "is_partial": analysis.get("is_partial", False),
                "parse_error": analysis.get("parse_error"),
                "warnings": resp_warnings,
                "_timings": {
                    "queue_wait_ms": queue_wait_ms,
                    "sqlite_exec_ms": sqlite_exec_ms,
                    "adapter_total_ms": adapter_total_ms,
                    "git_status_ms": overlay_timings.get("git_status_ms", 0.0),
                    "ast_ms": overlay_timings.get("ast_ms", 0.0),
                    "overlay_ms": overlay_ms,
                    "cbm_client_total_ms": mcp_request_total_ms,
                    "tool_handler_total_ms": mcp_request_total_ms,
                    "mcp_request_total_ms": mcp_request_total_ms,
                },
            }

        # 3. analyze_file_impact (Analyzes symbol impact across an entire file via fast batched Cypher)
        if tool_name in ("analyze_file_impact", "analyze_impact") and payload.get("file_path"):
            t_mcp_start = time.perf_counter()
            adapter_total_ms = 0.0
            queue_wait_ms = 0.0
            sqlite_exec_ms = 0.0
            file_path = payload["file_path"]
            clean_file, clean_rel = normalize_and_sanitize_path(file_path, target_ws)
            rel_path = clean_rel

            use_sqlite = read_flag
            shadow_mode = shadow_flag

            extra_kwargs = {}
            if "use_sqlite" in kwargs:
                extra_kwargs["use_sqlite"] = kwargs["use_sqlite"]
            if "shadow_mode" in kwargs:
                extra_kwargs["shadow_mode"] = kwargs["shadow_mode"]

            insp = await self.execute(
                "inspect_file",
                {"path": file_path, "project": project_id, "workspace": target_ws},
                **extra_kwargs,
            )
            symbols = insp.get("symbols", [])
            symbols_data = insp.get("symbols_data", [])
            sym_meta = {s["qualified_name"]: s for s in symbols_data}

            # If deleted on disk, report DELETED state with obsolete symbols removed
            if insp.get("is_deleted"):
                mcp_request_total_ms = (time.perf_counter() - t_mcp_start) * 1000.0
                return {
                    "file": file_path,
                    "file_key": file_path,
                    "symbols": [],
                    "per_symbol_summary": {},
                    "impacted_nodes": [],
                    "aggregate_risk_score": 0.0,
                    "status": "DELETED",
                    "source_layer": "working_tree",
                    "warnings": [f"File {file_path} is deleted in working tree; obsolete symbols removed."],
                    "is_truncated": False,
                    "partial_failure": False,
                    "_timings": {
                        "queue_wait_ms": queue_wait_ms,
                        "sqlite_exec_ms": sqlite_exec_ms,
                        "adapter_total_ms": adapter_total_ms,
                        "overlay_ms": 0.0,
                        "mcp_request_total_ms": mcp_request_total_ms,
                    },
                }

            per_symbol_summary = {
                sym: {
                    "qualified_id": sym,
                    "impacted_count": 0,
                    "risk_score": 0.0,
                    "source_layer": sym_meta.get(sym, {}).get("source_layer", insp.get("source_layer", "working_tree")),
                    "status": sym_meta.get(sym, {}).get("status", insp.get("status", "COMMITTED")),
                }
                for sym in symbols
            }
            all_impacted_nodes = []
            seen_nodes = set()
            query_warnings: list[str] = []
            partial_failure = False
            is_truncated = False

            limit = payload.get("limit")
            limit_clause = f" LIMIT {int(limit)}" if limit else ""

            # Fast Path: Direct Read-Only SQLite if enabled or explicitly requested
            use_sqlite = read_flag
            sqlite_success = False

            route = resolve_database_route(target_ws)
            explicit_project = payload.get("project")
            if explicit_project and explicit_project not in (route.target_project_id, route.effective_project_id):
                active_project_id = explicit_project
                active_ws = target_ws
                active_db_path = self.get_db_path(explicit_project)
                is_safe = active_db_path.exists()
            else:
                active_db_path = route.db_path
                active_project_id = route.effective_project_id
                active_ws = route.effective_workspace
                is_safe = route.is_safe and bool(active_db_path)

            if use_sqlite and is_safe and active_db_path:
                t_adapt_start = time.perf_counter()
                try:
                    await self.sqlite_adapter.validate_schema(str(active_db_path), str(active_ws), active_project_id)
                    parsed_limit = int(limit) if limit is not None else None
                    rows_ext, rows_int, is_truncated_sql = await self.sqlite_adapter.get_dependencies(
                        str(active_db_path), active_project_id, clean_rel, clean_file, limit=parsed_limit
                    )
                    adapter_total_ms = (time.perf_counter() - t_adapt_start) * 1000.0
                    snap = self.sqlite_adapter.get_telemetry_snapshot()
                    queue_wait_ms = snap["queue_wait_ms"]["p50"]
                    sqlite_exec_ms = snap["sqlite_exec_ms"]["p50"]
                    is_truncated = is_truncated_sql
                    if limit and is_truncated:
                        query_warnings.append(f"Inbound callers analysis truncated at limit {limit}.")

                    for row in rows_ext:
                        if len(row) >= 4:
                            caller_sym, caller_file, relation, target_sym = row[0], row[1], row[2], row[3]
                            key = (caller_sym, caller_file)
                            if key not in seen_nodes:
                                seen_nodes.add(key)
                                all_impacted_nodes.append({
                                    "symbol": caller_sym,
                                    "file": caller_file,
                                    "file_path": caller_file,
                                    "relation": relation,
                                    "distance": 1,
                                    "source_layer": "committed",
                                })
                            if target_sym in per_symbol_summary:
                                per_symbol_summary[target_sym]["impacted_count"] += 1
                                per_symbol_summary[target_sym]["risk_score"] = min(
                                    1.0, per_symbol_summary[target_sym]["impacted_count"] * 0.1
                                )

                    for row in rows_int:
                        if len(row) >= 4:
                            source_sym, source_file, relation, target_sym = row[0], row[1], row[2], row[3]
                            key = (source_sym, source_file)
                            if key not in seen_nodes:
                                seen_nodes.add(key)
                                all_impacted_nodes.append({
                                    "symbol": source_sym,
                                    "file": source_file,
                                    "file_path": source_file,
                                    "relation": relation,
                                    "distance": 1,
                                    "source_layer": "committed",
                                })

                    sqlite_success = True
                except Exception as e:
                    logger.warning("Direct SQLite analyze_file_impact fast path failed (%s), falling back to CBM CLI", e)
                    seen_nodes.clear()
                    all_impacted_nodes.clear()
                    for sym in per_symbol_summary:
                        per_symbol_summary[sym]["impacted_count"] = 0
                        per_symbol_summary[sym]["risk_score"] = 0.0
            elif use_sqlite and not is_safe:
                logger.debug(
                    "SQLite fast path not safe for workspace %s (%s); using CBM CLI fallback",
                    target_ws, route.divergence_reason or "unknown"
                )

            if not sqlite_success:
                t_cli_start = time.perf_counter()
                cypher_project = active_project_id if route.is_aliased else project_id
                # Exact path matching prevents cross-package leakage
                ext_query = (
                    f'MATCH (n)<-[r]-(caller) '
                    f'WHERE (n.file_path = "{clean_rel}" OR n.file_path = "{clean_file}" OR n.file_path ENDS WITH "/{clean_rel}") '
                    f'AND caller.file_path <> "" AND caller.file_path <> "{clean_file}" AND caller.file_path <> "{clean_rel}" '
                    f'RETURN caller.name, caller.file_path, type(r), n.name{limit_clause}'
                )
                # Query 2: Internal definitions and calls within this file
                int_query = (
                    f'MATCH (n)-[r]->(m) '
                    f'WHERE (n.file_path = "{clean_rel}" OR n.file_path = "{clean_file}" OR n.file_path ENDS WITH "/{clean_rel}") '
                    f'RETURN n.name, n.file_path, type(r), m.name'
                )

                # Optimization B: Execute independent queries in parallel via asyncio.gather
                res_ext, res_int = await asyncio.gather(
                    self.execute("query_graph", {"query": ext_query, "project": cypher_project}),
                    self.execute("query_graph", {"query": int_query, "project": cypher_project}),
                    return_exceptions=True,
                )
                cli_latency_ms = (time.perf_counter() - t_cli_start) * 1000.0

                if isinstance(res_ext, Exception):
                    err_msg = str(res_ext)
                    if "project not found or not indexed" in err_msg:
                        logger.debug("Project %s not indexed in CBM, falling back to overlay", project_id)
                    else:
                        logger.warning("Inbound callers query failed in analyze_file_impact: %s", res_ext)
                        query_warnings.append(f"Inbound callers query failed: {res_ext}")
                        partial_failure = True
                elif isinstance(res_ext, dict):
                    rows_ext = res_ext.get("rows", [])
                    if limit and len(rows_ext) >= int(limit):
                        is_truncated = True
                        query_warnings.append(f"Inbound callers analysis truncated at limit {limit}.")
                    for row in rows_ext:
                        if len(row) >= 4:
                            caller_sym, caller_file, relation, target_sym = row[0], row[1], row[2], row[3]
                            key = (caller_sym, caller_file)
                            if key not in seen_nodes:
                                seen_nodes.add(key)
                                all_impacted_nodes.append({
                                    "symbol": caller_sym,
                                    "file": caller_file,
                                    "file_path": caller_file,
                                    "relation": relation,
                                    "distance": 1,
                                })
                            if target_sym in per_symbol_summary:
                                per_symbol_summary[target_sym]["impacted_count"] += 1
                                per_symbol_summary[target_sym]["risk_score"] = min(
                                    1.0, per_symbol_summary[target_sym]["impacted_count"] * 0.1
                                )

                if isinstance(res_int, Exception):
                    err_msg = str(res_int)
                    if "project not found or not indexed" in err_msg:
                        logger.debug("Project %s not indexed in CBM (internal calls)", project_id)
                    else:
                        logger.warning("Internal calls query failed in analyze_file_impact: %s", res_int)
                        query_warnings.append(f"Internal calls query failed: {res_int}")
                        partial_failure = True
                elif isinstance(res_int, dict):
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
                                    "file_path": source_file,
                                    "relation": relation,
                                    "distance": 1,
                                })

                # Shadow execution & comparative verification
                if shadow_mode:
                    t_sql_start = time.perf_counter()
                    try:
                        db_target = active_db_path or self.get_db_path(project_id)
                        if not is_safe or not db_target or not db_target.exists():
                            raise CBMDatabaseError(f"Database route unsafe for workspace: {route.divergence_reason or 'database not found'}")
                        await self.sqlite_adapter.validate_schema(str(db_target), str(active_ws), active_project_id)
                        parsed_limit = int(limit) if limit is not None else None
                        rows_ext_sql, rows_int_sql, is_truncated_sql = await self.sqlite_adapter.get_dependencies(
                            str(db_target), active_project_id, clean_rel, clean_file, limit=parsed_limit
                        )
                        sql_latency_ms = (time.perf_counter() - t_sql_start) * 1000.0

                        sqlite_impacted = []
                        seen_sql = set()
                        for r in rows_ext_sql:
                            if len(r) >= 4:
                                k = (r[0], r[1])
                                if k not in seen_sql:
                                    seen_sql.add(k)
                                    sqlite_impacted.append({
                                        "symbol": r[0],
                                        "file": r[1],
                                        "file_path": r[1],
                                        "relation": r[2],
                                        "distance": 1,
                                    })
                        for r in rows_int_sql:
                            if len(r) >= 4:
                                k = (r[0], r[1])
                                if k not in seen_sql:
                                    seen_sql.add(k)
                                    sqlite_impacted.append({
                                        "symbol": r[0],
                                        "file": r[1],
                                        "file_path": r[1],
                                        "relation": r[2],
                                        "distance": 1,
                                    })

                        comp = compare_analyze_impact_results(
                            file_path=file_path,
                            cli_nodes=all_impacted_nodes,
                            sqlite_nodes=sqlite_impacted,
                            cli_latency_ms=cli_latency_ms,
                            sqlite_latency_ms=sql_latency_ms,
                            limit=parsed_limit,
                        )
                        self.shadow_ledger.record(comp)
                        if not comp.is_equivalent:
                            logger.warning("Shadow divergence in analyze_file_impact for %s: %s", file_path, comp.differences)
                        else:
                            logger.debug("Shadow match in analyze_file_impact for %s (CLI: %.2fms, SQLite: %.2fms)", file_path, cli_latency_ms, sql_latency_ms)
                    except Exception as e:
                        sql_latency_ms = (time.perf_counter() - t_sql_start) * 1000.0
                        logger.warning("Shadow SQLite execution failed for analyze_file_impact %s: %s", file_path, e)
                        err_comp = ShadowComparisonResult(
                            tool="analyze_file_impact",
                            target=file_path,
                            is_equivalent=False,
                            cli_latency_ms=cli_latency_ms,
                            sqlite_latency_ms=sql_latency_ms,
                            differences=[f"SQLite shadow execution exception: {e}"],
                        )
                        self.shadow_ledger.record(err_comp)

            # Deterministic sorting of impacted nodes across file, symbol, and relation
            all_impacted_nodes.sort(key=lambda x: (x.get("file", ""), x.get("symbol", ""), x.get("relation", "")))

            warnings = list(query_warnings)
            if insp.get("parse_error"):
                warnings.append(f"Working-tree parser error: {insp['parse_error']}")
            if insp.get("warnings"):
                warnings.extend(insp["warnings"])
            if partial_failure:
                warnings.append("Partial analysis warning: one or more graph queries failed.")

            mcp_request_total_ms = (time.perf_counter() - t_mcp_start) * 1000.0
            overlay_ms = max(0.0, mcp_request_total_ms - adapter_total_ms)

            return {
                "file": file_path,
                "file_key": file_path,
                "symbols": symbols,
                "per_symbol_summary": per_symbol_summary,
                "impacted_nodes": all_impacted_nodes,
                "aggregate_risk_score": min(1.0, len(all_impacted_nodes) * 0.05),
                "status": insp.get("status", "COMMITTED"),
                "source_layer": insp.get("source_layer", "working_tree"),
                "warnings": warnings,
                "is_truncated": is_truncated,
                "partial_failure": partial_failure or insp.get("is_partial", False),
                "overlay_available": insp.get("overlay_available", True),
                "is_partial": is_truncated or partial_failure or insp.get("is_partial", False),
                "_timings": {
                    "queue_wait_ms": queue_wait_ms,
                    "sqlite_exec_ms": sqlite_exec_ms,
                    "adapter_total_ms": adapter_total_ms,
                    "overlay_ms": overlay_ms,
                    "cbm_client_total_ms": mcp_request_total_ms,
                    "tool_handler_total_ms": mcp_request_total_ms,
                    "mcp_request_total_ms": mcp_request_total_ms,
                },
            }

        # 4. trace_file_dependencies (Traces union dependencies across all symbols in a file via fast batched Cypher)
        if tool_name in ("trace_file_dependencies", "trace_dependencies") and (
            payload.get("file_path") or (payload.get("function_name") and ("/" in str(payload.get("function_name")) or str(payload.get("function_name")).endswith(".py")))
        ):
            file_path = payload.get("file_path") or payload.get("function_name")
            rel_path = file_path
            if target_ws and rel_path.startswith(str(target_ws)):
                rel_path = os.path.relpath(rel_path, str(target_ws))
            rel_path = rel_path.lstrip("./").lstrip("/")

            use_sqlite = read_flag
            shadow_mode = shadow_flag

            extra_kwargs = {}
            if "use_sqlite" in kwargs:
                extra_kwargs["use_sqlite"] = kwargs["use_sqlite"]
            if "shadow_mode" in kwargs:
                extra_kwargs["shadow_mode"] = kwargs["shadow_mode"]

            insp = await self.execute(
                "inspect_file",
                {"path": file_path, "project": project_id, "workspace": target_ws},
                **extra_kwargs,
            )
            if insp.get("is_deleted"):
                return {
                    "file": file_path,
                    "file_key": file_path,
                    "symbols_analyzed": [],
                    "per_symbol_dependency_traces": {},
                    "union_dependencies": [],
                    "status": "DELETED",
                    "source_layer": "working_tree",
                    "warnings": [f"File {file_path} is deleted in working tree; obsolete symbols removed."],
                }

            symbols = insp.get("symbols", [])
            per_symbol_traces = {sym: [] for sym in symbols}
            union_deps = set()

            # Fast native Cypher query in batch: direct calls and usages from symbols in this file
            dep_query = (
                f'MATCH (n)-[r]->(m) '
                f'WHERE (n.file_path = "{file_path}" OR n.file_path = "{rel_path}" OR n.file_path ENDS WITH "{rel_path}") AND m.file_path <> "" '
                f'RETURN n.name, m.qualified_name, m.file_path, m.name'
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
                "warnings": insp.get("warnings", []),
            }

        # 5. analyze_impact for a specific symbol
        if tool_name == "analyze_impact" and payload.get("symbol"):
            sym = payload["symbol"]
            impacted_nodes = []
            try:
                # Query inbound edges anchored on target node first
                inbound_query = (
                    f'MATCH (n)<-[r]-(m) WHERE n.name = "{sym}" or n.qualified_name ENDS WITH "{sym}" '
                    'RETURN m.name as caller, m.file_path as file, type(r) as relation LIMIT 50'
                )
                res_in = await self.execute("query_graph", {"query": inbound_query, "project": project_id})
                rows = res_in.get("rows", [])
                for row in rows:
                    if len(row) >= 3:
                        impacted_nodes.append({
                            "symbol": row[0],
                            "file": row[1],
                            "file_path": row[1],
                            "relation": row[2],
                            "distance": 1,
                        })
            except Exception as e:
                logger.debug("Cypher inbound impact query failed: %s", e)

            # Deterministic sorting
            impacted_nodes.sort(key=lambda x: (x.get("file", ""), x.get("symbol", ""), x.get("relation", "")))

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

        # 8. search_graph Adapter (Qualified-name matching for dotted patterns)
        if tool_name == "search_graph":
            name_pattern = payload.get("name_pattern") or ""
            label = payload.get("label") or ""
            target_limit = int(payload.get("limit", 50))

            # Case A: If dotted pattern is supplied, query qualified_name via Cypher first
            if "." in name_pattern:
                q_regex = self._build_qualified_regex(name_pattern).replace('"', '\\"')
                clean_label = label.replace('"', '\\"') if label else ""
                label_clause = f' AND n.label = "{clean_label}"' if clean_label else ""
                cypher = (
                    f'MATCH (n) WHERE n.qualified_name =~ "{q_regex}"{label_clause} '
                    f'RETURN n.name as name, n.qualified_name as qualified_name, n.label as label, '
                    f'n.file_path as file_path, n.start_line as start_line, n.end_line as end_line '
                    f'ORDER BY n.file_path, n.name, n.qualified_name LIMIT {target_limit + 1}'
                )
                cypher_res = await self._exec_raw("query_graph", {"query": cypher, "project": project_id})
                if isinstance(cypher_res, dict):
                    rows = cypher_res.get("rows", [])
                    if rows:
                        has_more = len(rows) > target_limit
                        rows = rows[:target_limit]
                        results = [
                            {
                                "name": r[0] if len(r) > 0 and r[0] is not None else "",
                                "qualified_name": r[1] if len(r) > 1 and r[1] is not None else "",
                                "label": r[2] if len(r) > 2 and r[2] is not None else "",
                                "file_path": r[3] if len(r) > 3 and r[3] is not None else "",
                                "start_line": int(r[4]) if len(r) > 4 and r[4] is not None and str(r[4]).isdigit() else 0,
                                "end_line": int(r[5]) if len(r) > 5 and r[5] is not None and str(r[5]).isdigit() else 0,
                            }
                            for r in rows
                        ]
                        return {
                            "total": len(results),
                            "results": results,
                            "has_more": has_more,
                        }

            # Case B: Standard name_pattern execution via CBM CLI (also serves as fallback if qualified regex had 0 rows)
            return await self._exec_raw("search_graph", payload)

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
        async with self._process_semaphore:
            process = None
            try:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(), timeout=self.subprocess_timeout
                )

                if process.returncode != 0:
                    error_msg = stderr.decode().strip()
                    logger.error(f"CBM tool {actual_tool} failed (exit {process.returncode}): {error_msg}")
                    raise RuntimeError(f"CBM error in {actual_tool}: {error_msg}")

                out_str = stdout.decode().strip()
                if not out_str:
                    return {}
                return json.loads(out_str)
            except asyncio.TimeoutError:
                if process is not None:
                    try:
                        process.kill()
                        await asyncio.wait_for(process.communicate(), timeout=1.0)
                    except Exception:
                        try:
                            await process.wait()
                        except Exception:
                            pass
                logger.error(f"CBM tool {actual_tool} timed out after {self.subprocess_timeout}s")
                raise TimeoutError(f"CBM tool {actual_tool} timed out after {self.subprocess_timeout}s")
            except asyncio.CancelledError:
                if process is not None:
                    try:
                        process.kill()
                        await asyncio.wait_for(process.communicate(), timeout=1.0)
                    except Exception:
                        try:
                            await process.wait()
                        except Exception:
                            pass
                raise
            except Exception as e:
                logger.error(f"Failed to execute CBM tool {actual_tool}: {e}")
                raise

    @staticmethod
    def _build_qualified_regex(pattern: str) -> str:
        clean = pattern.strip()
        if clean.endswith(".*"):
            prefix = clean[:-2]
            parts = prefix.split(".")
            joined = "\\.".join(re.escape(p) for p in parts if p)
            return f".*(\\.|^){joined}(\\..*|$)"
        else:
            parts = clean.split(".")
            joined = "\\.".join(re.escape(p) for p in parts if p)
            return f".*(\\.|^){joined}$"


cbm = CBMClient()
