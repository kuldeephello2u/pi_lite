use std::sync::Arc;
use std::sync::atomic::AtomicBool;
use std::time::Duration;
use tokio::sync::{broadcast, RwLock, Semaphore};
use arc_swap::ArcSwap;
use bytes::Bytes;
use std::path::PathBuf;
use std::io::Write;

mod lock;
mod rpc;
mod lifecycle;

// Use the library crate types
use pi_core_lite::types::*;
use pi_core_lite::graph::GraphEngine;
use rpc::*;

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let _ = tracing_subscriber::fmt()
        .with_max_level(tracing::Level::INFO)
        .try_init();

    let args: Vec<String> = std::env::args().collect();
    let data_dir = args.iter().position(|r| r == "--data-dir")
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

    let rpc_path = args.iter().position(|r| r == "--socket")
        .and_then(|i| args.get(i + 1))
        .map(|s| s.as_str())
        .unwrap_or("/tmp/pi_lite_xray.sock");

    if std::path::Path::new(rpc_path).exists() { let _ = std::fs::remove_file(rpc_path); }

    let rpc_listener = tokio::net::UnixListener::bind(rpc_path)?;
    tracing::info!("[BOOT] Deterministic X-ray Substrate active at {}", rpc_path);

    let root_path = args.iter().position(|r| r == "--root")
        .and_then(|i| args.get(i + 1))
        .cloned()
        .unwrap_or_else(|| std::env::current_dir().unwrap().to_string_lossy().to_string());

    let runtime_root = args.iter().position(|r| r == "--data-dir")
        .and_then(|i| args.get(i + 1))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/tmp/pi_lite"));

    let mut engine_raw = GraphEngine::new(PathBuf::from(&root_path), runtime_root);
    
    // Attempt to load checkpoint first
    if let Err(e) = engine_raw.load_checkpoint() {
        tracing::info!("[BOOT] No snapshot found or load failed ({}). Indexing repository at {}...", e, root_path);
        if let Err(e) = engine_raw.index_directory(&root_path) {
            tracing::error!("[BOOT] Failed to index repository: {}", e);
        } else {
            tracing::info!("[BOOT] Repository indexed successfully. Nodes: {}, Edges: {}", engine_raw.node_count(), engine_raw.get_edge_count());
            let _ = engine_raw.save_checkpoint();
        }
    } else {
        tracing::info!("[BOOT] Snapshot loaded. Nodes: {}, Edges: {}", engine_raw.node_count(), engine_raw.get_edge_count());
    }

    let initial_snapshot = Arc::new(engine_raw.create_default_snapshot(None));
    let initial_snapshot_swap = Arc::new(ArcSwap::from(initial_snapshot));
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
    watcher.watch(std::path::Path::new(&root_path_c), notify::RecursiveMode::Recursive)?;

    let engine_c = engine.clone();
    tokio::spawn(async move {
        let mut last_path: Option<PathBuf> = None;
        let mut last_time = tokio::time::Instant::now();
        
        while let Some(path) = watcher_rx.recv().await {
            // Basic debounce: ignore same path if it came within 500ms
            if Some(path.clone()) == last_path && last_time.elapsed() < tokio::time::Duration::from_millis(500) {
                continue;
            }
            last_path = Some(path.clone());
            last_time = tokio::time::Instant::now();

            if let Some(path_str) = path.to_str() {
                let mut eng = engine_c.write().await;
                tracing::info!("[WATCHER] Change detected: {}", path_str);
                if let Err(e) = eng.index_file(path_str) {
                    tracing::error!("[WATCHER] Failed to re-index {}: {}", path_str, e);
                } else {
                    tracing::info!("[WATCHER] Successfully re-indexed {}", path_str);
                    let _ = eng.save_checkpoint();
                }
            }
        }
    });

    let engine_id = format!("CORE-{}", uuid::Uuid::new_v4().to_string().split('-').next().unwrap());
    let (trace_tx, _) = broadcast::channel::<Bytes>(1024);

    let state = Arc::new(ServerState {
        engine: engine.clone(),
        snapshot: initial_snapshot_swap,
        engine_id,
        generation_id: "GEN-1".into(),
        root: root_path,
        shutting_down: shutting_down_arc.clone(),
        indexer_active: Arc::new(AtomicBool::new(false)),
        rpc_path: rpc_path.to_string(),
        query_semaphore: Arc::new(Semaphore::new(32)),
        event_ring: Arc::new(EventRing::new(100)),
        trace_tx,
    });

    let state_rpc = state.clone();
    let mut shutdown_rpc = shutdown_rx.clone();
    tokio::spawn(async move {
        loop {
            tokio::select! {
                res = rpc_listener.accept() => {
                    if let Ok((stream, _)) = res {
                        tokio::spawn(handle_rpc_conn(stream, state_rpc.clone()));
                    }
                }
                _ = shutdown_rpc.changed() => { if *shutdown_rpc.borrow() { break; } }
            }
        }
    });

    tokio::spawn(lifecycle::shutdown_signal(shutdown_tx, shutting_down_arc));

    println!(r#"{{"event":"ready","timestamp":{}}}"#, Duration::from_secs(0).as_millis());
    std::io::stdout().flush().ok();

    // Keep watcher alive
    let _watcher = watcher;

    while !*shutdown_rx.borrow() { shutdown_rx.changed().await.ok(); }
    Ok(())
}
