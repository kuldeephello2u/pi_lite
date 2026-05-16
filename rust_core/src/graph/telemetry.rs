use serde::{Deserialize, Serialize};
use std::time::{Duration, Instant};

use crate::graph::impact_cache::ImpactCacheMetrics;

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct QueryTelemetry {
    pub inspect_file_calls: u64,
    pub analyze_impact_calls: u64,
    pub trace_dependencies_calls: u64,
    pub inspect_file_total_ms: u128,
    pub analyze_impact_total_ms: u128,
    pub trace_dependencies_total_ms: u128,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct WatcherTelemetry {
    pub filesystem_events: u64,
    pub files_reindexed: u64,
    pub files_deleted: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SnapshotTelemetry {
    pub snapshot_writes: u64,
    pub snapshot_reads: u64,
    pub snapshot_write_total_ms: u128,
    pub snapshot_read_total_ms: u128,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct IndexingTelemetry {
    pub indexed_files: u64,
    pub indexed_symbols: u64,
    pub indexed_edges: u64,
    pub indexing_total_ms: u128,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct GraphBreakdown {
    pub file_nodes: usize,
    pub symbol_nodes: usize,
    pub module_nodes: usize,
    pub call_edges: usize,
    pub import_edges: usize,
    pub belongs_to_edges: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct TelemetrySnapshot {
    pub graph_nodes: usize,
    pub graph_edges: usize,
    pub symbol_table_size: usize,
    pub rss_mb: u64,
    pub query: QueryTelemetry,
    pub watcher: WatcherTelemetry,
    pub snapshots: SnapshotTelemetry,
    pub indexing: IndexingTelemetry,
    pub impact_cache: ImpactCacheMetrics,
    pub breakdown: GraphBreakdown,
}

#[derive(Debug)]
pub struct Stopwatch {
    started: Instant,
}

impl Stopwatch {
    pub fn start() -> Self {
        Self {
            started: Instant::now(),
        }
    }

    pub fn elapsed(&self) -> Duration {
        self.started.elapsed()
    }

    pub fn elapsed_ms(&self) -> u128 {
        self.elapsed().as_millis()
    }
}

impl Default for Stopwatch {
    fn default() -> Self {
        Self::start()
    }
}
