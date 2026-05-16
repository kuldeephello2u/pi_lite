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
        "heartbeat" | "health_check" | "status" => (
            Some(serde_json::json!({"status": "ok", "substrate": "deterministic_xray"})),
            None,
        ),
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
            if let Err(e) = log_agent_outcome(&state, &req).await {
                (None, Some(format!("Failed to record outcome: {}", e)))
            } else {
                (
                    Some(serde_json::json!({"status": "ok", "message": "Outcome recorded"})),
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

    let _ = export_status(&state).await;
    let _ = log_mcp_call(&state, &req, &response, elapsed_ms).await;

    response
}

async fn log_mcp_call(
    state: &Arc<ServerState>,
    req: &Request,
    res: &Response,
    latency_ms: f64,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let telemetry_dir = state.telemetry.get_telemetry_path(&state.data_dir);
    let _ = std::fs::create_dir_all(&telemetry_dir);
    let log_path = telemetry_dir.join("mcp_tools.jsonl");

    let mut log_entry = serde_json::json!({
        "timestamp": chrono::Utc::now().to_rfc3339(),
        "context": state.telemetry,
        "tool": req.method,
        "latency_ms": latency_ms,
        "success": res.status == "ok",
        "result_size_bytes": serde_json::to_vec(&res.result).unwrap_or_default().len()
    });

    if let Some(obj) = log_entry.as_object_mut() {
        for field in &["agent", "task_id", "session_id", "workspace", "intent"] {
            if let Some(val) = req.params.get(*field) {
                obj.insert(field.to_string(), val.clone());
            }
        }
        if let Some(cached) = res.result.get("cached") {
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
}

async fn log_agent_outcome(
    state: &Arc<ServerState>,
    req: &Request,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let telemetry_dir = state.telemetry.get_telemetry_path(&state.data_dir);
    let _ = std::fs::create_dir_all(&telemetry_dir);
    let log_path = telemetry_dir.join("agent_outcomes.jsonl");

    let mut log_entry = serde_json::json!({
        "timestamp": chrono::Utc::now().to_rfc3339(),
        "context": state.telemetry,
        "event": req.params.get("event").and_then(|v| v.as_str()).unwrap_or("unknown"),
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
        ] {
            if let Some(val) = req.params.get(*field) {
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
}

async fn export_status(
    state: &Arc<ServerState>,
) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let engine = state.engine.read().await;
    let tele = engine.get_telemetry_snapshot_readonly();
    let topology = pi_core_lite::topology::scan_service_topology_cached(&state.root);
    let topology_cache = pi_core_lite::topology::get_topology_cache_stats();
    let snapshot_path = std::path::Path::new(&state.data_dir).join("snapshot.bin");
    let snapshot_size_kb = std::fs::metadata(snapshot_path)
        .map(|m| m.len() / 1024)
        .unwrap_or(0);
    let status_report = serde_json::json!({
        "pid": std::process::id(),
        "uptime_seconds": state.start_time.elapsed().as_secs(),
        "context": state.telemetry,
        "breakdown": tele.breakdown,
        "node_count": engine.node_count(),
        "edge_count": engine.get_edge_count(),
        "graph_nodes": engine.node_count(),
        "graph_edges": engine.get_edge_count(),
        "graph_version": engine.graph_version,
        "topology": topology,
        "topology_cache": topology_cache,
        "rss_mb": tele.rss_mb,
        "snapshot_size_kb": snapshot_size_kb,
        "impact_cache": tele.impact_cache,
        "watcher": tele.watcher,
        "invalidation": engine.invalidation,
        "security_topology": {
            "source_count": engine.security.nodes.values().filter(|n| n.kind == pi_core_lite::graph::security_topology::SecurityNodeKind::Source).count(),
            "sink_count": engine.security.nodes.values().filter(|n| n.kind == pi_core_lite::graph::security_topology::SecurityNodeKind::Sink).count(),
            "flow_count": engine.security.edges.len(),
            "boundary_violation_count": engine.security.detect_boundary_violations().len(),
            "nodes": engine.security.nodes.len(),
            "edges": engine.security.edges.len(),
            "total_flow_observations": engine.security.edges.values().map(|v| v.len()).sum::<usize>(),
        },
    });

    let reports_dir = std::path::Path::new(&state.data_dir).join("reports");
    let _ = std::fs::create_dir_all(&reports_dir);
    let report_path = reports_dir.join("latest_status.json");
    let mut file = std::fs::File::create(report_path)?;
    file.write_all(serde_json::to_string_pretty(&status_report)?.as_bytes())?;
    Ok(())
}
