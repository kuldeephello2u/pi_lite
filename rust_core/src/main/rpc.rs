use std::sync::Arc;
use std::sync::atomic::Ordering;
use tokio::net::UnixStream;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use std::io::Write;
use pi_core_lite::types::*;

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
        if len > 10 * 1024 * 1024 { break; }

        let mut msg_buf = vec![0u8; len];
        if reader.read_exact(&mut msg_buf).await.is_err() { break; }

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
            id: req.id,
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
        "heartbeat" | "health_check" => (
            Some(serde_json::json!({"status": "ok", "substrate": "deterministic_xray"})),
            None,
        ),
        "query_symbol_graph" => {
            let symbol = req.params["symbol"].as_str().unwrap_or("");
            let depth = req.params["depth"].as_u64().unwrap_or(3) as u32;
            let mut budget = pi_core_lite::query::query_budget::QueryBudget::default();
            budget.max_depth = depth;
            let mut engine = state.engine.write().await;
            let nodes = engine.get_trace(symbol.to_string(), &budget);
            graph_version = engine.graph_version;
            (Some(serde_json::json!({"graph": nodes, "symbol": symbol})), None)
        }
        "analyze_impact" => {
            let symbol = req.params["symbol"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            let res = engine.analyze_impact_deterministic(symbol, 5);
            graph_version = engine.graph_version;
            (Some(serde_json::to_value(res).unwrap_or(serde_json::Value::Null)), None)
        }
        "get_operational_stats" => {
            let mut engine = state.engine.write().await;
            let tele = engine.get_telemetry_snapshot();
            graph_version = engine.graph_version;
            (Some(serde_json::to_value(tele).unwrap_or(serde_json::Value::Null)), None)
        }
        "index_directory" => {
            let path = req.params["path"].as_str().unwrap_or(&state.root);
            let mut engine = state.engine.write().await;
            if let Err(e) = engine.index_directory(path) {
                (None, Some(format!("Indexing failed: {}", e)))
            } else {
                graph_version = engine.graph_version;
                (Some(serde_json::json!({
                    "status": "indexed",
                    "path": path,
                    "node_count": engine.node_count(),
                    "edge_count": engine.get_edge_count()
                })), None)
            }
        }
        "inspect_file" => {
            let path = req.params["path"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            let inspection = engine.inspect_file(path);
            graph_version = engine.graph_version;
            (Some(serde_json::to_value(inspection).unwrap_or(serde_json::Value::Null)), None)
        }
        "perceive" => {
            let file_path = req.params["file_path"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            
            let file_key = pi_core_lite::graph::GraphEngine::canonical_file_key(std::path::Path::new(file_path));
            let symbols = engine.file_symbols.get(&file_key).cloned().unwrap_or_default();
            
            let mut aggregated_nodes = Vec::new();
            let mut max_risk = 0.0f32;
            
            for symbol in symbols {
                let res = engine.analyze_impact_deterministic(&symbol, 3);
                max_risk = max_risk.max(res.risk_score);
                aggregated_nodes.extend(res.impacted_nodes);
            }
            
            // Dedup impacted nodes
            aggregated_nodes.sort_by(|a, b| a.symbol.cmp(&b.symbol));
            aggregated_nodes.dedup_by(|a, b| a.symbol == b.symbol);
            
            graph_version = engine.graph_version;
            
            let decision = if max_risk > 0.8 { "BLOCK" } else if max_risk > 0.4 { "WARN" } else { "ALLOW" };
            (Some(serde_json::json!({
                "decision": decision,
                "reason": format!("Aggregate impact risk: {:.2}", max_risk),
                "confidence": 0.9,
                "impact_nodes": aggregated_nodes.len(),
                "generation_id": state.generation_id
            })), None)
        }
        "evaluate" => {
            let file_path = req.params["file_path"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            
            let file_key = pi_core_lite::graph::GraphEngine::canonical_file_key(std::path::Path::new(file_path));
            let symbols = engine.file_symbols.get(&file_key).cloned().unwrap_or_default();
            
            let mut max_risk = 0.0f32;
            for symbol in symbols {
                let res = engine.analyze_impact_deterministic(&symbol, 2);
                max_risk = max_risk.max(res.risk_score);
            }
            
            graph_version = engine.graph_version;
            
            let decision = if max_risk > 0.7 { "BLOCK" } else { "ALLOW" };
            (Some(serde_json::json!({
                "decision": decision,
                "risk_score": max_risk,
                "violations": []
            })), None)
        }
        "simulate" => {
            let file_path = req.params["file_path"].as_str().unwrap_or("");
            let mut engine = state.engine.write().await;
            
            let file_key = pi_core_lite::graph::GraphEngine::canonical_file_key(std::path::Path::new(file_path));
            let symbols = engine.file_symbols.get(&file_key).cloned().unwrap_or_default();
            
            let mut aggregated_nodes = Vec::new();
            let mut max_risk = 0.0f32;
            
            for symbol in symbols {
                let res = engine.analyze_impact_deterministic(&symbol, 5);
                max_risk = max_risk.max(res.risk_score);
                aggregated_nodes.extend(res.impacted_nodes);
            }
            
            aggregated_nodes.sort_by(|a, b| a.symbol.cmp(&b.symbol));
            aggregated_nodes.dedup_by(|a, b| a.symbol == b.symbol);
            
            graph_version = engine.graph_version;
            
            (Some(serde_json::json!({
                "impact": {
                    "symbol_id": file_path,
                    "risk_score": max_risk,
                    "impacted_nodes": aggregated_nodes
                },
                "severity": if max_risk > 0.5 { "high" } else { "low" }
            })), None)
        }
        "set_branch" => {
            let _branch = req.params["branch"].as_str().unwrap_or("main");
            // Placeholder: Branch switching logic would go here
            (Some(serde_json::json!({"status": "ok", "branch": _branch})), None)
        }
        "record_outcome" => {
            let _event_id = req.params["event_id"].as_u64().unwrap_or(0);
            let _accepted = req.params["accepted"].as_bool().unwrap_or(true);
            // Placeholder: Learning loop telemetry would go here
            (Some(serde_json::json!({"status": "recorded"})), None)
        }
        _ => (None, Some(format!("Unknown method: {}", req.method))),
    };

    let elapsed_ms = start_time.elapsed().as_secs_f64() * 1000.0;

    let (status, rpc_error) = match err_val {
        Some(e) => ("error".to_string(), Some(RpcError { code: "ENGINE_ERROR".into(), message: e, details: None })),
        None => ("ok".to_string(), None),
    };

    let response = Response {
        id: req.id,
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

    // [FIX] export_status moved to background 5s timer (off hot path)
    // [FIX] log_mcp_call moved to background task (prevent disk I/O blocking)
    let state_c = state.clone();
    let req_c = req.clone();
    let res_c = response.clone();
    tokio::spawn(async move {
        let _ = log_mcp_call(&state_c, &req_c, &res_c, elapsed_ms).await;
    });

    response
}

async fn log_mcp_call(state: &Arc<ServerState>, req: &Request, res: &Response, latency_ms: f64) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let logs_dir = std::path::Path::new(&state.data_dir).join("logs").join("current");
    let _ = std::fs::create_dir_all(&logs_dir);
    let log_path = logs_dir.join("mcp_tools.jsonl");

    let log_entry = serde_json::json!({
        "timestamp": chrono::Utc::now().to_rfc3339(),
        "tool": req.method,
        "latency_ms": latency_ms,
        "success": res.status == "ok",
        "result_size_bytes": serde_json::to_vec(&res.result).unwrap_or_default().len(),
        "context": state.telemetry,
        "abandoned": false,
        "followed_by_edit": false,
        "used_by_agent": true
    });

    use std::io::Write;
    let mut file = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_path)?;
    
    writeln!(file, "{}", serde_json::to_string(&log_entry)?)?;
    Ok(())
}

async fn export_status(state: &Arc<ServerState>) -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let mut engine = state.engine.write().await;
    let tele = engine.get_telemetry_snapshot();
    
    let snapshot_path = std::path::Path::new(&state.data_dir).join("snapshot.bin");
    let snapshot_size_kb = std::fs::metadata(snapshot_path).map(|m| m.len() / 1024).unwrap_or(0);
    
    let status_report = serde_json::json!({
        "pid": std::process::id(),
        "uptime_seconds": state.start_time.elapsed().as_secs(),
        "node_count": engine.node_count(),
        "edge_count": engine.get_edge_count(),
        "graph_nodes": engine.node_count(),
        "graph_edges": engine.get_edge_count(),
        "graph_version": engine.graph_version,
        "rss_mb": tele.rss_mb,
        "snapshot_size_kb": snapshot_size_kb,
        "impact_cache": tele.impact_cache,
        "watcher": tele.watcher,
        "invalidation": engine.invalidation,
        "context": state.telemetry,
        "security_topology": {
            "source_count": engine.security.nodes.values().filter(|n| n.kind == pi_core_lite::graph::security_topology::SecurityNodeKind::Source).count(),
            "sink_count": engine.security.nodes.values().filter(|n| n.kind == pi_core_lite::graph::security_topology::SecurityNodeKind::Sink).count(),
            "flow_count": engine.security.edges.len(),
            "boundary_violation_count": engine.security.detect_boundary_violations().len(),
            "nodes": engine.security.nodes.len(),
            "edges": engine.security.edges.len(),
        },
    });

    let reports_dir = std::path::Path::new(&state.data_dir).join("reports");
    let _ = std::fs::create_dir_all(&reports_dir);
    let report_path = reports_dir.join("latest_status.json");
    
    let mut file = std::fs::File::create(report_path)?;
    file.write_all(serde_json::to_string_pretty(&status_report)?.as_bytes())?;
    Ok(())
}

// [FIX] Spawn background status export task (off hot path, runs every 5s)
pub fn spawn_status_exporter(state: Arc<ServerState>) {
    tokio::spawn(async move {
        let mut interval = tokio::time::interval(std::time::Duration::from_secs(5));
        loop {
            interval.tick().await;
            if let Err(e) = export_status(&state).await {
                tracing::warn!("[STATUS] Export failed: {}", e);
            }
        }
    });
}
