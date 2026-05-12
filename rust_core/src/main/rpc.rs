use std::sync::Arc;
use std::sync::atomic::Ordering;
use tokio::net::UnixStream;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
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
            let engine = state.engine.read().await;
            let nodes = engine.get_trace(symbol.to_string(), &budget);
            (Some(serde_json::json!({"graph": nodes, "symbol": symbol})), None)
        }
        "analyze_impact" => {
            let symbol = req.params["symbol"].as_str().unwrap_or("");
            let engine = state.engine.read().await;
            let res = engine.analyze_impact_deterministic(symbol, 5);
            (Some(serde_json::to_value(res).unwrap_or(serde_json::Value::Null)), None)
        }
        "get_operational_stats" => {
            let engine = state.engine.read().await;
            let metrics = pi_core_lite::observability::metrics::get_snapshot();
            (Some(serde_json::json!({
                "node_count": engine.node_count(),
                "edge_count": engine.get_edge_count(),
                "indexing_status": "Idle",
                "resident_set_mb": metrics.resident_set_mb,
                "symbols_processed": metrics.symbols_processed,
                "query_count": metrics.query_count,
            })), None)
        }
        "index_directory" => {
            let path = req.params["path"].as_str().unwrap_or(&state.root);
            let mut engine = state.engine.write().await;
            if let Err(e) = engine.index_directory(path) {
                (None, Some(format!("Indexing failed: {}", e)))
            } else {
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
            let engine = state.engine.read().await;
            let inspection = engine.inspect_file(path);
            (Some(serde_json::to_value(inspection).unwrap_or(serde_json::Value::Null)), None)
        }
        _ => (None, Some(format!("Unknown method: {}", req.method))),
    };

    let elapsed_ms = start_time.elapsed().as_millis() as u64;

    let (status, rpc_error) = match err_val {
        Some(e) => ("error".to_string(), Some(RpcError { code: "ENGINE_ERROR".into(), message: e, details: None })),
        None => ("ok".to_string(), None),
    };

    Response {
        id: req.id,
        trace_id: Some(trace_id),
        status,
        result: res_val.unwrap_or(serde_json::Value::Null),
        error: rpc_error,
        meta: Some(ResponseMeta {
            instance_id: state.engine_id.clone(),
            graph_version: 0,
            execution_time_ms: elapsed_ms,
            generation_id: state.generation_id.clone(),
            deterministic: true,
        }),
    }
}
