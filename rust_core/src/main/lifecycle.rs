use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::signal;

pub async fn shutdown_signal(tx: tokio::sync::watch::Sender<bool>, shutting_down: Arc<AtomicBool>) {
    let mut sig_int = signal::unix::signal(signal::unix::SignalKind::interrupt()).unwrap();
    let mut sig_term = signal::unix::signal(signal::unix::SignalKind::terminate()).unwrap();

    tokio::select! {
        _ = sig_int.recv() => {
            tracing::info!("[BOOT] Received SIGINT. Initiating graceful shutdown...");
        }
        _ = sig_term.recv() => {
            tracing::info!("[BOOT] Received SIGTERM. Initiating graceful shutdown...");
        }
    }

    if !shutting_down.swap(true, Ordering::SeqCst) {
        let _ = tx.send(true);
    }
}
