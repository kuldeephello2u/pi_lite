use pi_core_lite::types::*;
use std::io::Write;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;

pub async fn handle_rpc_conn(stream: UnixStream, state: Arc<ServerState>) {
    let (mut reader, mut writer) = stream.into_split();
    let (tx, mut rx) = tokio::sync::mpsc::channel::<Response>(256);
    let (cancel_tx, cancel_rx) = tokio::sync::watch::channel(false);

    tokio::spawn(async move {
        while let Some(res) = rx.recv().await {
            match serde_json::to_vec(&res) {
                Ok(res_bytes) => {
                    let len_bytes = (res_bytes.len() as u32).to_be_bytes();
                    if writer.write_all(&len_bytes).await.is_err()
                        || writer.write_all(&res_bytes).await.is_err()
                        || writer.flush().await.is_err()
                    {
                        break;
                    }
                }
                Err(_) => {}
            }
        }
        let _ = cancel_tx.send(true);
    });

    let mut len_buf = [0u8; 4];
    while !*cancel_rx.borrow() && reader.read_exact(&mut len_buf).await.is_ok() {
        let len = u32::from_be_bytes(len_buf) as usize;
        if len > 10 * 1024 * 1024 {
            break;
        }

        let mut msg_buf = vec![0u8; len];
        if reader.read_exact(&mut msg_buf).await.is_err() {
            break;
        }

        let st = state.clone();
        let tx_c = tx.clone();

        match serde_json::from_slice::<Request>(&msg_buf) {
            Ok(req) => {
                tokio::spawn(async move {
                    let res = handle_request(req, st).await;
                    let _ = tx_c.send(res).await;
                });
            }
            Err(_) => {}
        }
    }
}

pub async fn handle_request(req: Request, state: Arc<ServerState>) -> Response {
    let trace_id = req.trace_id.clone().unwrap_or_else(|| "unknown".into());
    let start_time = std::time::Instant::now();

    if state.shutting_down.load(Ordering::Relaxed) {
        return Response {
            id: req.id.clone(),
            trace_id: Some(trace_id),
            status: "error".into(),
            result: serde_json::Value::Null,
            error: Some(RpcError {
                code: "SHUTTING_DOWN".into(),
                message: "Server is shutting down".into(),
                details: None,
            }),
            meta: None,
        };
    }

    let mut graph_version = 0;
    let (res_val, err_val) = match req.method.as_str() {
        "heartbeat" | "health_check" | "status" => {
            let state_c = state.clone();
            tokio::spawn(async move {
                let _ = export_status_throttled(&state_c, "status_rpc").await;
            });
            let last_reason = {
                let guard = state.last_status_export_reason.lock().unwrap();
                guard.clone().unwrap_or_default()
            };
            let metrics = serde_json::json!({
                "status_exports_total": state.status_exports_total.load(Ordering::Relaxed),
                "status_exports_skipped_throttle": state.status_exports_skipped_throttle.load(Ordering::Relaxed),
                "status_export_bytes_total": state.status_export_bytes_total.load(Ordering::Relaxed),
                "last_status_export_reason": last_reason,
                "last_status_export_unix_ms": state.last_status_export_unix_ms.load(Ordering::Relaxed),
            });
            (
                Some(serde_json::json!({
                    "status": "ok",
                    "substrate": "deterministic_xray",
                    "metrics": metrics
                })),
                None,
            )
        }
        "query_symbol_graph" => {
            let symbol = req.params["symbol"].as_str().unwrap_or("");
            let depth = req.params["depth"].as_u64().unwrap_or(3) as u32;
            let mut budget = pi_core_lite::query::query_budget::QueryBudget::default();
            budget.max_depth = depth;
            let engine = state.engine.read().await;
            let nodes = engine.get_trace_readonly(symbol.to_string(), &budget);
            graph_version = engine.graph_version;
            (
                Some(serde_json::json!({"graph": nodes, "symbol": symbol})),
                None,
            )
        }
        "trace_file_dependencies" => {
            let file_path = req.params["file_path"]
                .as_str()
                .or_else(|| req.params["path"].as_str())
                .unwrap_or("");
            let max_depth = req.params["max_depth"]
                .as_u64()
                .or_else(|| req.params["depth"].as_u64())
                .map(|d| d as u32);
            let engine = state.engine.read().await;
            let res = engine.trace_file_dependencies_readonly(file_path, max_depth);
            graph_version = engine.graph_version;
            (Some(res), None)
        }
        "analyze_impact" => {
            let symbol = req.params["symbol"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            let res = engine.analyze_impact_deterministic(symbol, 5);
            graph_version = engine.graph_version;
            (
                Some(serde_json::to_value(res).unwrap_or(serde_json::Value::Null)),
                None,
            )
        }
        "analyze_file_impact" => {
            let file_path = req.params["file_path"]
                .as_str()
                .or_else(|| req.params["path"].as_str())
                .unwrap_or("");
            let max_depth = req.params["max_depth"]
                .as_u64()
                .or_else(|| req.params["depth"].as_u64())
                .map(|d| d as u32);
            let mut engine = state.engine.write().await;
            let res = engine.analyze_file_impact_deterministic(file_path, max_depth);
            graph_version = engine.graph_version;
            (Some(res), None)
        }
        "get_operational_stats" => {
            let engine = state.engine.read().await;
            let tele = engine.get_telemetry_snapshot_readonly();
            graph_version = engine.graph_version;
            let mut value = serde_json::to_value(tele).unwrap_or(serde_json::Value::Null);
            if let Some(obj) = value.as_object_mut() {
                obj.insert(
                    "topology_cache".to_string(),
                    serde_json::to_value(pi_core_lite::topology::get_topology_cache_stats())
                        .unwrap_or(serde_json::Value::Null),
                );
            }
            (Some(value), None)
        }
        "scan_topology" => {
            let path = req.params["root"].as_str().unwrap_or(&state.root);
            let topology = pi_core_lite::topology::scan_service_topology_cached(path);
            (
                Some(serde_json::to_value(topology).unwrap_or(serde_json::Value::Null)),
                None,
            )
        }
        "trace_service_flow" => {
            let path = req.params["root"].as_str().unwrap_or(&state.root);
            let service = req.params["service"].as_str();
            let flow = pi_core_lite::topology::trace_service_flow_cached(path, service);
            (
                Some(serde_json::to_value(flow).unwrap_or(serde_json::Value::Null)),
                None,
            )
        }
        "index_directory" => {
            let path = req.params["path"].as_str().unwrap_or(&state.root);
            let mut engine = state.engine.write().await;
            if let Err(e) = engine.index_directory(path) {
                (None, Some(format!("Indexing failed: {}", e)))
            } else {
                graph_version = engine.graph_version;
                (
                    Some(serde_json::json!({
                        "status": "indexed",
                        "path": path,
                        "node_count": engine.node_count(),
                        "edge_count": engine.get_edge_count()
                    })),
                    None,
                )
            }
        }
        "inspect_file" => {
            let path = req.params["path"].as_str().unwrap_or("");
            let engine = state.engine.read().await;
            let inspection = engine.inspect_file_readonly(path);
            graph_version = engine.graph_version;
            (
                Some(serde_json::to_value(inspection).unwrap_or(serde_json::Value::Null)),
                None,
            )
        }
        "ingest_runtime_topology" => {
            if let Ok(mut payload) = serde_json::from_value::<pi_core_lite::graph::runtime_topology::RuntimeTopologyPayload>(req.params.clone()) {
                {
                    let engine = state.engine.read().await;
                    let policy = pi_core_lite::policy::PolicyEngine::new(std::path::Path::new(&state.root));
                    for node in &mut payload.nodes {
                        let mut found_file = None;
                        
                        // Exact match
                        if let Some(file) = engine.symbol_to_file.get(&node.id) {
                            found_file = Some(file.clone());
                        } else {
                            // Suffix match
                            let suffix1 = format!("::{}", node.id);
                            let suffix2 = format!("::{}Provider", node.id);
                            let suffix3 = format!("::{}Notifier", node.id);
                            let suffix4 = if node.id.ends_with("Provider") {
                                format!("::{}", &node.id[..node.id.len() - 8])
                            } else {
                                "::IMPOSSIBLE_MATCH".to_string()
                            };
                            
                            for (sym, file) in engine.symbol_to_file.iter() {
                                if sym.ends_with(&suffix1) || sym.ends_with(&suffix2) || sym.ends_with(&suffix3) || sym.ends_with(&suffix4) {
                                    found_file = Some(file.clone());
                                    break;
                                }
                            }
                        }

                        if let Some(file) = found_file {
                            let br = policy.evaluate_blast_radius(&file);
                            node.blast_radius = Some(br.as_str().unwrap_or("unknown").to_string());
                            
                            if file.contains("frontend/lib/providers") {
                                node.category = Some("State".to_string());
                            } else if file.contains("frontend/lib/widgets") || file.contains("frontend/lib/screens") {
                                node.category = Some("Presentation".to_string());
                            } else if file.contains("backend/planes/compute") {
                                node.category = Some("Core Math".to_string());
                            } else if file.contains("backend/planes/feed") {
                                node.category = Some("Data Ingestion".to_string());
                            } else if file.contains("backend/planes/delivery") {
                                node.category = Some("Delivery".to_string());
                            } else if file.contains("backend/db") {
                                node.category = Some("Database".to_string());
                            } else {
                                node.category = Some("Component".to_string());
                            }
                        } else {
                            node.category = Some("Unknown".to_string());
                            node.blast_radius = Some("unknown".to_string());
                        }
                    }
                }
                let mut rt = state.runtime_topology.write().await;
                rt.ingest_payload(payload.clone());
                
                // Phase 53: Generate and persist SemanticGraphSnapshot
                let mut nodes_metrics = std::collections::HashMap::new();
                let mut fanout_counts = std::collections::HashMap::new();
                
                for edge in &payload.edges {
                    *fanout_counts.entry(edge.source.clone()).or_insert(0) += 1;
                }
                
                for node in &payload.nodes {
                    nodes_metrics.insert(node.id.clone(), pi_core_lite::prediction::SemanticNodeMetrics {
                        category: node.category.clone().unwrap_or("Unknown".to_string()),
                        blast_radius: node.blast_radius.clone().unwrap_or("unknown".to_string()),
                        fanout: *fanout_counts.get(&node.id).unwrap_or(&0),
                    });
                }
                
                let mut edges_metrics = std::collections::HashMap::new();
                for edge in &payload.edges {
                    edges_metrics.insert(format!("{}->{}", edge.source, edge.destination), pi_core_lite::prediction::SemanticEdgeMetrics {
                        updates: edge.update_count,
                        latency_ms: edge.latency_ms,
                    });
                }
                
                let snapshot = pi_core_lite::prediction::SemanticGraphSnapshot {
                    commit: "HEAD".to_string(),
                    timestamp: std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs(),
                    replay_fps: 60.0,
                    nodes: nodes_metrics,
                    edges: edges_metrics,
                };
                
                let history_file = std::path::Path::new(&state.root).join(".pi_lite").join("runtime_graph_history.jsonl");
                if let Ok(mut file) = std::fs::OpenOptions::new().create(true).append(true).open(history_file) {
                    use std::io::Write;
                    if let Ok(json) = serde_json::to_string(&snapshot) {
                        let _ = writeln!(file, "{}", json);
                    }
                }
                
                (
                    Some(serde_json::json!({"status": "ok", "nodes": rt.graph.node_count(), "edges": rt.graph.edge_count()})),
                    None,
                )
            } else {
                (None, Some("Invalid payload for RuntimeTopologyPayload".into()))
            }
        }
        "query_runtime_topology" => {
            let rt = state.runtime_topology.read().await;
            (
                Some(serde_json::json!({
                    "nodes": rt.graph.node_count(),
                    "edges": rt.graph.edge_count(),
                    "weights": rt.weights.clone()
                })),
                None,
            )
        }
        "predict_guidance" => {
            if let Ok(payload) = serde_json::from_value::<pi_core_lite::prediction::PredictionPayload>(req.params.clone()) {
                let rt = state.runtime_topology.read().await;
                let report = pi_core_lite::prediction::predict_guidance(&payload, &rt);
                (
                    Some(serde_json::to_value(report).unwrap_or(serde_json::Value::Null)),
                    None,
                )
            } else {
                (None, Some("Invalid payload for PredictionPayload".into()))
            }
        }
        "perceive" | "evaluate" => {
            let path = req.params["file_path"].as_str().unwrap_or("");
            let engine = state.engine.read().await;
            graph_version = engine.graph_version;
            (
                Some(serde_json::json!({
                    "status": "ok",
                    "file": path,
                    "insight": { "risk": "unknown", "confidence": 0.0 },
                    "summary": "Compatibility signal only; use inspect_file or analyze_impact for structural detail.",
                    "meta": { "version": graph_version, "compatibility_only": true }
                })),
                None,
            )
        }
        "simulate" => {
            let symbol = req.params["symbol"]
                .as_str()
                .or_else(|| req.params["file_path"].as_str())
                .unwrap_or("");
            if symbol.is_empty() {
                (
                    Some(serde_json::json!({
                        "status": "ok",
                        "impact": { "impacted_nodes": [], "risk_score": 0.0, "symbol_id": "" },
                        "advisory": "No symbol or file context provided for simulation."
                    })),
                    None,
                )
            } else {
                let mut engine = state.engine.write().await;
                let res = engine.analyze_impact_deterministic(symbol, 3);
                graph_version = engine.graph_version;
                (
                    Some(serde_json::json!({
                        "status": "ok",
                        "impact": res,
                        "advisory": "Impact is local and deterministic."
                    })),
                    None,
                )
            }
        }
        "simulate_refactor" => {
            if let Ok(action) = serde_json::from_value::<pi_core_lite::refactor::refactor_engine::RefactorAction>(req.params.clone()) {
                let rt = state.runtime_topology.read().await;
                let simulated_rt = pi_core_lite::refactor::simulator::simulate_refactor(&rt, &action);
                let impact = pi_core_lite::refactor::simulator::calculate_impact(&rt, &simulated_rt, &action);
                
                (
                    Some(serde_json::to_value(impact).unwrap_or(serde_json::Value::Null)),
                    None,
                )
            } else {
                (None, Some("Invalid payload for RefactorAction".into()))
            }
        }
        "set_branch" => (
            Some(serde_json::json!({
                "status": "ok",
                "context": "branch_observed",
                "persisted": false,
                "advisory": "Branch name observed for IDE context; graph semantics are unchanged."
            })),
            None,
        ),
        "record_outcome" => {
            let state_c = state.clone();
            let params = req.params.clone();
            tokio::spawn(async move {
                if let Err(e) = log_agent_outcome(state_c, params).await {
                    tracing::error!("Failed to record agent outcome in background: {}", e);
                }
            });
            (
                Some(serde_json::json!({"status": "ok", "message": "Outcome recorded"})),
                None,
            )
        }
        "export_status" => {
            let target = req.params["target"]
                .as_str()
                .or_else(|| req.params["type"].as_str())
                .unwrap_or("both");
            let (write_sum, write_full) = match target {
                "summary" => (true, false),
                "full" => (false, true),
                "both" => (true, true),
                _ => (true, true),
            };
            if let Err(e) = export_status_impl(&state, "explicit_rpc", write_sum, write_full).await {
                (None, Some(format!("Export failed: {}", e)))
            } else {
                (
                    Some(serde_json::json!({"status": "ok", "message": "Status exported successfully"})),
                    None,
                )
            }
        }
        _ => (None, Some(format!("Unknown method: {}", req.method))),
    };

    let elapsed_ms = start_time.elapsed().as_secs_f64() * 1000.0;

    let (status, rpc_error) = match err_val {
        Some(e) => (
            "error".to_string(),
            Some(RpcError {
                code: "ENGINE_ERROR".into(),
                message: e,
                details: None,
            }),
        ),
        None => ("ok".to_string(), None),
    };

    let response = Response {
        id: req.id.clone(),
        trace_id: Some(trace_id),
        status,
        result: res_val.unwrap_or(serde_json::Value::Null),
        error: rpc_error,
        meta: Some(ResponseMeta {
            instance_id: state.engine_id.clone(),
            graph_version,
            execution_time_ms: elapsed_ms,
            generation_id: state.generation_id.clone(),
            deterministic: true,
        }),
    };

    if graph_version > 0 {
        let old_ver = state.graph_version.load(Ordering::Relaxed);
        if graph_version > old_ver {
            state.graph_version.store(graph_version, Ordering::Relaxed);
            state.status_dirty.store(true, Ordering::Relaxed);
        }
    }

    let state_c = state.clone();
    let method = req.method.clone();
    let params = req.params.clone();
    let res_status = response.status.clone();
    let res_result = response.result.clone();
    tokio::spawn(async move {
        if let Err(e) = log_mcp_call(state_c, method, params, res_status, res_result, elapsed_ms).await {
            tracing::error!("Failed to log MCP call: {}", e);
        }
    });

    response
}

async fn log_mcp_call(
    state: Arc<ServerState>,
    method: String,
    params: serde_json::Value,
    res_status: String,
    res_result: serde_json::Value,
    latency_ms: f64,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let telemetry = state.telemetry.clone();
    let data_dir = state.data_dir.clone();
    tokio::task::spawn_blocking(move || {
        let telemetry_dir = telemetry.get_telemetry_path(&data_dir);
        let _ = std::fs::create_dir_all(&telemetry_dir);
        let log_path = telemetry_dir.join("mcp_tools.jsonl");

        let mut log_entry = serde_json::json!({
            "timestamp": chrono::Utc::now().to_rfc3339(),
            "context": telemetry,
            "tool": method,
            "latency_ms": latency_ms,
            "success": res_status == "ok",
            "result_size_bytes": serde_json::to_vec(&res_result).unwrap_or_default().len()
        });

        if let Some(obj) = log_entry.as_object_mut() {
            for field in &["agent", "task_id", "session_id", "workspace", "intent"] {
                if let Some(val) = params.get(*field) {
                    obj.insert(field.to_string(), val.clone());
                }
            }
            if let Some(cached) = res_result.get("cached") {
                obj.insert("cached".to_string(), cached.clone());
            }
        }

        use std::io::Write;
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(log_path)?;
        writeln!(file, "{}", serde_json::to_string(&log_entry)?)?;
        Ok(())
    }).await?
}

async fn log_agent_outcome(
    state: Arc<ServerState>,
    params: serde_json::Value,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let telemetry = state.telemetry.clone();
    let data_dir = state.data_dir.clone();
    tokio::task::spawn_blocking(move || {
        let telemetry_dir = telemetry.get_telemetry_path(&data_dir);
        let _ = std::fs::create_dir_all(&telemetry_dir);
        let log_path = telemetry_dir.join("agent_outcomes.jsonl");

        let mut log_entry = serde_json::json!({
            "timestamp": chrono::Utc::now().to_rfc3339(),
            "context": telemetry,
            "event": params.get("event").and_then(|v| v.as_str()).unwrap_or("unknown"),
        });

        if let Some(obj) = log_entry.as_object_mut() {
            for field in &[
                "agent",
                "task_id",
                "session_id",
                "workspace",
                "intent",
                "tool",
                "success",
                "files_changed",
                "initial_plan",
                "final_plan",
            ] {
                if let Some(val) = params.get(*field) {
                    obj.insert(field.to_string(), val.clone());
                }
            }
        }

        use std::io::Write;
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(log_path)?;
        writeln!(file, "{}", serde_json::to_string(&log_entry)?)?;
        Ok(())
    }).await?
}

fn write_atomic(path: &std::path::Path, data: &str) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let tmp_path = path.with_extension("tmp");
    {
        let mut file = std::fs::File::create(&tmp_path)?;
        file.write_all(data.as_bytes())?;
        file.sync_all()?;
    }
    std::fs::rename(tmp_path, path)?;
    Ok(())
}

pub async fn export_status_forced(
    state: &Arc<ServerState>,
    reason: &str,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    export_status_impl(state, reason, true, true).await
}

pub async fn export_status_shutdown(
    state: &Arc<ServerState>,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let current_version = state.graph_version.load(Ordering::Relaxed);
    let last_exported = state.last_exported_graph_version.load(Ordering::Relaxed);
    let full_needed = current_version > last_exported;

    export_status_impl(state, "shutdown", true, full_needed).await
}

pub async fn export_status_throttled(
    state: &Arc<ServerState>,
    reason: &str,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let current_version = state.graph_version.load(Ordering::Relaxed);
    let last_exported_version = state.last_exported_graph_version.load(Ordering::Relaxed);
    let version_changed = current_version > last_exported_version;
    let is_dirty = state.status_dirty.load(Ordering::Relaxed) || version_changed;

    if !is_dirty {
        return Ok(());
    }

    let now = std::time::Instant::now();
    let should_export = {
        let last_export = state.last_status_export_at.lock().unwrap();
        match *last_export {
            Some(last_time) => now.duration_since(last_time) >= state.min_export_interval,
            None => true,
        }
    };

    if !should_export {
        state.status_exports_skipped_throttle.fetch_add(1, Ordering::Relaxed);
        return Ok(());
    }

    export_status_impl(state, reason, true, version_changed).await
}

pub async fn export_status_impl(
    state: &Arc<ServerState>,
    reason: &str,
    write_summary: bool,
    write_full_topology: bool,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let now_instant = std::time::Instant::now();
    let current_version = {
        let eng = state.engine.read().await;
        eng.graph_version
    };

    let reports_dir = std::path::Path::new(&state.data_dir).join("reports");
    let _ = std::fs::create_dir_all(&reports_dir);

    let (node_count, edge_count, rss_mb, breakdown, topology_cache) = {
        let engine = state.engine.read().await;
        let tele = engine.get_telemetry_snapshot_readonly();
        let topology_cache = pi_core_lite::topology::get_topology_cache_stats();
        (engine.node_count(), engine.get_edge_count(), tele.rss_mb, tele.breakdown.clone(), topology_cache)
    };

    let snapshot_path = std::path::Path::new(&state.data_dir).join("snapshot.bin");
    let snapshot_size_kb = std::fs::metadata(snapshot_path)
        .map(|m| m.len() / 1024)
        .unwrap_or(0);

    let topology = pi_core_lite::topology::scan_service_topology_cached(&state.root);

    // Update state tracking
    if write_summary || write_full_topology {
        let mut last_export = state.last_status_export_at.lock().unwrap();
        *last_export = Some(now_instant);
    }
    
    if write_full_topology {
        state.last_exported_graph_version.store(current_version, Ordering::Relaxed);
    }
    
    if write_summary {
        state.status_dirty.store(false, Ordering::Relaxed);
    }

    {
        let mut last_reason = state.last_status_export_reason.lock().unwrap();
        *last_reason = Some(reason.to_string());
    }

    let now_unix_ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64;
    state.last_status_export_unix_ms.store(now_unix_ms, Ordering::Relaxed);

    if write_full_topology {
        let topology_report = serde_json::json!({
            "topology": topology,
            "version": current_version,
            "generated_at": chrono::Utc::now().to_rfc3339(),
        });
        let payload = serde_json::to_string_pretty(&topology_report)?;
        let full_path = reports_dir.join("topology_full.json");
        write_atomic(&full_path, &payload)?;
        state.status_export_bytes_total.fetch_add(payload.len() as u64, Ordering::Relaxed);
        state.status_exports_total.fetch_add(1, Ordering::Relaxed);
    }

    if write_summary {
        let summary_report = serde_json::json!({
            "pid": std::process::id(),
            "uptime_seconds": state.start_time.elapsed().as_secs(),
            "context": state.telemetry,
            "breakdown": breakdown,
            "node_count": node_count,
            "edge_count": edge_count,
            "graph_nodes": node_count,
            "graph_edges": edge_count,
            "graph_version": current_version,
            "rss_mb": rss_mb,
            "snapshot_size_kb": snapshot_size_kb,
            "topology_cache": topology_cache,
            "ready": topology.files_scanned > 0,
            "generation": current_version,
            "last_indexed_at": chrono::Utc::now().to_rfc3339(),
            "tool_count": 15,
            "topology_summary": {
                "files": topology.files_scanned,
                "routes": topology.http_routes.len(),
                "websockets": topology.websocket_messages.len(),
                "client_calls": topology.client_calls.len(),
            },
            "metrics": {
                "status_exports_total": state.status_exports_total.load(Ordering::Relaxed),
                "status_exports_skipped_throttle": state.status_exports_skipped_throttle.load(Ordering::Relaxed),
                "status_export_bytes_total": state.status_export_bytes_total.load(Ordering::Relaxed),
                "last_status_export_reason": reason,
                "last_status_export_unix_ms": now_unix_ms,
            }
        });

        let payload = serde_json::to_string_pretty(&summary_report)?;
        let summary_path = reports_dir.join("latest_status.json");
        write_atomic(&summary_path, &payload)?;
        state.status_export_bytes_total.fetch_add(payload.len() as u64, Ordering::Relaxed);
        state.status_exports_total.fetch_add(1, Ordering::Relaxed);
    }

    Ok(())
}
