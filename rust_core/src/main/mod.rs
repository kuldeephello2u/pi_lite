use arc_swap::ArcSwap;
use bytes::Bytes;
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::{broadcast, RwLock, Semaphore};

mod lifecycle;
mod lock;
mod rpc;

// Use the library crate types
use pi_core_lite::graph::GraphEngine;
use pi_core_lite::types::*;
use rpc::*;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let _ = tracing_subscriber::fmt()
        .with_max_level(tracing::Level::DEBUG)
        .try_init();

    let args: Vec<String> = std::env::args().collect();
    let data_dir = args
        .iter()
        .position(|r| r == "--data-dir")
        .and_then(|i| args.get(i + 1))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp/pi_lite"));

    let _ = std::fs::create_dir_all(&data_dir);

    let lock_path = data_dir.join("substrate.lock");
    let _lock = match lock::LockGuard::acquire(&lock_path.to_string_lossy()) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("Failed to acquire lock: {}", e);
            std::process::exit(1);
        }
    };

    run_substrate().await
}

async fn run_substrate() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();

    let (shutdown_tx, mut shutdown_rx) = tokio::sync::watch::channel(false);
    let shutting_down_arc = Arc::new(AtomicBool::new(false));

    let rpc_path = args
        .iter()
        .position(|r| r == "--socket")
        .and_then(|i| args.get(i + 1))
        .map(|s| s.as_str())
        .unwrap_or("/tmp/pi_lite_xray.sock");

    if std::path::Path::new(rpc_path).exists() {
        if std::os::unix::net::UnixStream::connect(rpc_path).is_ok() {
            tracing::warn!(
                "[BOOT] WARNING: Socket path {} exists and appears live! Do not corrupt active service.",
                rpc_path
            );
            return Err(Box::new(std::io::Error::new(
                std::io::ErrorKind::AddrInUse,
                format!("Socket {} is already in use by a live service", rpc_path)
            )));
        } else {
            tracing::info!(
                "[BOOT] Recycling stale Unix socket at {}",
                rpc_path
            );
            let _ = std::fs::remove_file(rpc_path);
        }
    }

    let rpc_listener = tokio::net::UnixListener::bind(rpc_path)?;
    tracing::info!(
        "[BOOT] Deterministic X-ray Substrate active at {}",
        rpc_path
    );

    let root_path = args
        .iter()
        .position(|r| r == "--root")
        .and_then(|i| args.get(i + 1))
        .cloned()
        .unwrap_or_else(|| {
            std::env::current_dir()
                .unwrap()
                .to_string_lossy()
                .to_string()
        });

    let runtime_root = args
        .iter()
        .position(|r| r == "--data-dir")
        .and_then(|i| args.get(i + 1))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp/pi_lite"));

    let mut engine_raw = GraphEngine::new(PathBuf::from(&root_path), runtime_root.clone());

    // Attempt to load checkpoint first
    if let Err(e) = engine_raw.load_checkpoint() {
        tracing::info!(
            "[BOOT] No snapshot found or load failed ({}). Indexing repository at {}...",
            e,
            root_path
        );
        if let Err(e) = engine_raw.index_directory(&root_path) {
            tracing::error!("[BOOT] Failed to index repository: {}", e);
        } else {
            tracing::info!(
                "[BOOT] Repository indexed successfully. Nodes: {}, Edges: {}",
                engine_raw.node_count(),
                engine_raw.get_edge_count()
            );
            let _ = engine_raw.save_checkpoint();
        }
    } else {
        tracing::info!(
            "[BOOT] Snapshot loaded. Nodes: {}, Edges: {}",
            engine_raw.node_count(),
            engine_raw.get_edge_count()
        );
    }

    let initial_snapshot = Arc::new(engine_raw.create_default_snapshot(None));
    let initial_snapshot_swap = Arc::new(ArcSwap::from(initial_snapshot));
    let initial_graph_version = engine_raw.graph_version;
    let engine = Arc::new(RwLock::new(engine_raw));

    // Setup File Watcher
    let (watcher_tx, mut watcher_rx) = tokio::sync::mpsc::channel(100);
    let root_path_c = root_path.clone();

    let mut watcher = notify::recommended_watcher(move |res: notify::Result<notify::Event>| {
        if let Ok(event) = res {
            for path in event.paths {
                if path.is_file() && GraphEngine::should_index(&path) {
                    let _ = watcher_tx.blocking_send(path);
                }
            }
        }
    })?;

    use notify::Watcher;
    watcher.watch(
        std::path::Path::new(&root_path_c),
        notify::RecursiveMode::Recursive,
    )?;

    let engine_id = format!(
        "CORE-{}",
        uuid::Uuid::new_v4().to_string().split('-').next().unwrap()
    );
    let (trace_tx, _) = broadcast::channel::<Bytes>(1024);
    let telemetry =
        pi_core_lite::observability::telemetry_context::TelemetryContext::detect(&root_path);

    let state = Arc::new(ServerState {
        engine: engine.clone(),
        snapshot: initial_snapshot_swap,
        engine_id,
        generation_id: "GEN-1".into(),
        root: root_path,
        data_dir: runtime_root.to_string_lossy().to_string(),
        start_time: std::time::Instant::now(),
        shutting_down: shutting_down_arc.clone(),
        indexer_active: Arc::new(AtomicBool::new(false)),
        rpc_path: rpc_path.to_string(),
        query_semaphore: Arc::new(Semaphore::new(32)),
        runtime_topology: Arc::new(tokio::sync::RwLock::new(pi_core_lite::graph::runtime_topology::RuntimeTopology::new())),
        telemetry,
        event_ring: Arc::new(EventRing::new(100)),
        trace_tx,
        
        last_status_export_at: std::sync::Mutex::new(None),
        last_status_export_unix_ms: std::sync::atomic::AtomicU64::new(0),
        graph_version: std::sync::atomic::AtomicU64::new(initial_graph_version),
        last_exported_graph_version: std::sync::atomic::AtomicU64::new(0),
        status_dirty: std::sync::atomic::AtomicBool::new(true), // Dirty on startup
        min_export_interval: std::time::Duration::from_secs(300),
        status_exports_total: std::sync::atomic::AtomicU64::new(0),
        status_exports_skipped_throttle: std::sync::atomic::AtomicU64::new(0),
        status_export_bytes_total: std::sync::atomic::AtomicU64::new(0),
        last_status_export_reason: std::sync::Mutex::new(None),
    });

    let engine_c = engine.clone();
    let state_watcher = state.clone();
    tokio::spawn(async move {
        let mut changed_paths = std::collections::HashSet::new();
        let debounce_duration = tokio::time::Duration::from_millis(500);
        let mut timer = Box::pin(tokio::time::sleep(tokio::time::Duration::from_secs(86400)));
        let mut active = false;

        loop {
            tokio::select! {
                res = watcher_rx.recv() => {
                    if let Some(path) = res {
                        println!("DEBUG_WATCHER: received change for {}", path.display());
                        changed_paths.insert(path);
                        timer = Box::pin(tokio::time::sleep(debounce_duration));
                        active = true;
                    } else {
                        break;
                    }
                }
                _ = &mut timer, if active => {
                    active = false;
                    let paths: Vec<_> = changed_paths.drain().collect();
                    println!("DEBUG_WATCHER: processing {} paths", paths.len());

                    if !paths.is_empty() {
                        let mut eng = engine_c.write().await;
                        tracing::info!("[WATCHER] Processing batch of {} changes", paths.len());

                        let mut any_success = false;
                        for path in paths {
                            if let Some(path_str) = path.to_str() {
                                if let Err(e) = eng.index_file(path_str) {
                                    tracing::error!("[WATCHER] Failed to re-index {}: {}", path_str, e);
                                } else {
                                    tracing::info!("[WATCHER] Successfully re-indexed {}", path_str);
                                    any_success = true;
                                }
                            }
                        }

                        if any_success {
                            if let Err(e) = eng.save_checkpoint() {
                                tracing::error!("[WATCHER] Failed to save checkpoint: {}", e);
                            }
                            state_watcher.status_dirty.store(true, std::sync::atomic::Ordering::Relaxed);
                            state_watcher.graph_version.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                        }
                    }
                }
            }
        }
    });

    // Spawn startup export task
    let state_init = state.clone();
    tokio::spawn(async move {
        tokio::time::sleep(tokio::time::Duration::from_millis(100)).await;
        let _ = rpc::export_status_forced(&state_init, "startup").await;
    });

    // Background task to periodically check for dirty state and export status
    let state_bg = state.clone();
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(tokio::time::Duration::from_secs(5)).await;
            if state_bg.shutting_down.load(std::sync::atomic::Ordering::Relaxed) {
                break;
            }
            if state_bg.status_dirty.load(std::sync::atomic::Ordering::Relaxed) {
                let _ = rpc::export_status_throttled(&state_bg, "bg_task").await;
            }
        }
    });

    let state_rpc = state.clone();
    let mut shutdown_rpc = shutdown_rx.clone();
    tokio::spawn(async move {
        loop {
            tokio::select! {
                res = rpc_listener.accept() => {
                    match res {
                        Ok((stream, _)) => {
                            tokio::spawn(handle_rpc_conn(stream, state_rpc.clone()));
                        }
                        Err(e) => {
                            println!("DEBUG_RPC: Accept error: {}", e);
                            tokio::time::sleep(tokio::time::Duration::from_millis(100)).await;
                        }
                    }
                }
                _ = shutdown_rpc.changed() => { if *shutdown_rpc.borrow() { break; } }
            }
        }
    });

    tokio::spawn(lifecycle::shutdown_signal(shutdown_tx, shutting_down_arc));

    println!(
        r#"{{"event":"ready","timestamp":{}}}"#,
        Duration::from_secs(0).as_millis()
    );
    std::io::stdout().flush().ok();

    // Keep watcher alive
    let _watcher = watcher;

    while !*shutdown_rx.borrow() {
        shutdown_rx.changed().await.ok();
    }
    tracing::info!("[SHUTDOWN] Performing final status/topology export...");
    let _ = rpc::export_status_shutdown(&state).await;
    if std::path::Path::new(rpc_path).exists() {
        let _ = std::fs::remove_file(rpc_path);
    }
    Ok(())
}
