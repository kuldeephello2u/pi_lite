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

    let engine_raw = GraphEngine::new(PathBuf::from(&root_path), runtime_root);
    let initial_snapshot = Arc::new(engine_raw.create_default_snapshot(None));
    let initial_snapshot_swap = Arc::new(ArcSwap::from(initial_snapshot));
    let engine = Arc::new(RwLock::new(engine_raw));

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

    while !*shutdown_rx.borrow() { shutdown_rx.changed().await.ok(); }
    Ok(())
}
