use serde::Serialize;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};
use once_cell::sync::Lazy;

pub struct EngineMetrics {
    pub symbols_processed: AtomicU64,
    pub nodes_count: AtomicU32,
    pub edges_count: AtomicU32,
    pub query_count: AtomicU64,
}

pub static METRICS: Lazy<EngineMetrics> = Lazy::new(|| {
    EngineMetrics {
        symbols_processed: AtomicU64::new(0),
        nodes_count: AtomicU32::new(0),
        edges_count: AtomicU32::new(0),
        query_count: AtomicU64::new(0),
    }
});

impl EngineMetrics {
    pub fn record_query(&self) {
        self.query_count.fetch_add(1, Ordering::Relaxed);
    }
}

#[derive(Serialize)]
pub struct MetricsSnapshot {
    pub symbols_processed: u64,
    pub nodes_count: u32,
    pub edges_count: u32,
    pub query_count: u64,
}

pub fn get_snapshot() -> MetricsSnapshot {
    MetricsSnapshot {
        symbols_processed: METRICS.symbols_processed.load(Ordering::Relaxed),
        nodes_count: METRICS.nodes_count.load(Ordering::Relaxed),
        edges_count: METRICS.edges_count.load(Ordering::Relaxed),
        query_count: METRICS.query_count.load(Ordering::Relaxed),
    }
}
