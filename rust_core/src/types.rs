use arc_swap::ArcSwap;
use bytes::Bytes;
use serde::{Deserialize, Serialize};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use tokio::sync::{broadcast, Mutex, RwLock, Semaphore};

// Simplified Request/Response for the X-ray Engine
#[derive(Serialize, Deserialize, Debug)]
pub struct Request {
    pub id: serde_json::Value,
    #[serde(default)]
    pub trace_id: Option<String>,
    pub method: String,
    #[serde(default)]
    pub params: serde_json::Value,
    #[serde(default)]
    pub budget_ms: Option<u64>,
}

#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct Response {
    pub id: serde_json::Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub trace_id: Option<String>,
    pub status: String,
    #[serde(skip_serializing_if = "serde_json::Value::is_null")]
    pub result: serde_json::Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<RpcError>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub meta: Option<ResponseMeta>,
}

#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct RpcError {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub details: Option<serde_json::Value>,
}

#[derive(Serialize, Deserialize, Debug, Clone)]
pub struct ResponseMeta {
    pub instance_id: String,
    pub graph_version: u64,
    pub execution_time_ms: f64,
    pub generation_id: String,
    pub deterministic: bool,
}

// Bounded state for the deterministic core
pub struct ServerState {
    pub engine: Arc<RwLock<crate::graph::GraphEngine>>,
    pub snapshot: Arc<ArcSwap<crate::graph::GraphSnapshot>>,
    pub engine_id: String,
    pub generation_id: String,
    pub root: String,
    pub data_dir: String,
    pub start_time: std::time::Instant,
    pub shutting_down: Arc<AtomicBool>,
    pub indexer_active: Arc<AtomicBool>,
    pub rpc_path: String,
    pub query_semaphore: Arc<Semaphore>,
    pub runtime_topology: Arc<RwLock<crate::graph::runtime_topology::RuntimeTopology>>,
    // Telemetry and observability
    pub telemetry: crate::observability::telemetry_context::TelemetryContext,
    pub event_ring: Arc<EventRing>,
    pub trace_tx: broadcast::Sender<Bytes>,
    
    // Status export throttling, dirty tracking, and metrics
    pub last_status_export_at: std::sync::Mutex<Option<std::time::Instant>>,
    pub last_status_export_unix_ms: std::sync::atomic::AtomicU64,
    pub graph_version: std::sync::atomic::AtomicU64,
    pub last_exported_graph_version: std::sync::atomic::AtomicU64,
    pub status_dirty: std::sync::atomic::AtomicBool,
    pub min_export_interval: std::time::Duration,
    pub status_exports_total: std::sync::atomic::AtomicU64,
    pub status_exports_skipped_throttle: std::sync::atomic::AtomicU64,
    pub status_export_bytes_total: std::sync::atomic::AtomicU64,
    pub last_status_export_reason: std::sync::Mutex<Option<String>>,
}

pub struct EventRing {
    pub buffer: Mutex<std::collections::VecDeque<(u64, Bytes)>>,
    pub capacity: usize,
}

impl EventRing {
    pub fn new(capacity: usize) -> Self {
        Self {
            buffer: Mutex::new(std::collections::VecDeque::with_capacity(capacity)),
            capacity,
        }
    }

    pub async fn push(&self, seq: u64, data: Bytes) {
        let mut b = self.buffer.lock().await;
        if b.len() >= self.capacity {
            b.pop_front();
        }
        b.push_back((seq, data));
    }

    pub async fn since(&self, cursor: u64) -> Vec<Bytes> {
        let b = self.buffer.lock().await;
        b.iter()
            .filter(|(seq, _)| *seq > cursor)
            .map(|(_, data)| data.clone())
            .collect()
    }
}
