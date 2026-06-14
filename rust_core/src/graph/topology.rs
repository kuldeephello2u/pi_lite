use crate::graph::impact_cache::ImpactCache;
use crate::graph::invalidation::InvalidationState;
use crate::graph::security_topology::SecurityTopology;
use crate::graph::telemetry::{GraphBreakdown, TelemetrySnapshot};
use crate::graph::{SymbolId, SymbolTable};
use crate::traversal::impact::ImpactResult;
use petgraph::stable_graph::{NodeIndex, StableGraph};
use petgraph::visit::EdgeRef;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;

pub const GRAPH_SCHEMA_VERSION: u32 = 3;
pub const PARSER_ADAPTER_VERSION: u32 = 1;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub enum NodeKind {
    Symbol,
    File,
    Module,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub enum EdgeKind {
    Call,
    Import,
    BelongsTo,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EdgeMetadata {
    pub kind: EdgeKind,
    pub weight: f32,
}

impl EdgeMetadata {
    pub fn new(kind: EdgeKind, weight: f32) -> Self {
        Self { kind, weight }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SemanticChunk {
    pub id: String,
    pub name: String,
    pub range: pi_shared::Range,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct FileFreshness {
    pub mtime_ns: u128,
    pub size_bytes: u64,
    pub content_hash: String,
    pub parser_adapter_version: u32,
    pub graph_schema_version: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GraphSnapshotEnvelope {
    pub graph_schema_version: u32,
    pub parser_adapter_version: u32,
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub symbol_table: SymbolTable,
    pub file_symbols: HashMap<String, Vec<String>>,
    pub file_freshness: HashMap<String, FileFreshness>,
    pub invalidation: InvalidationState,
    pub impact_cache: ImpactCache<ImpactResult>,
    pub telemetry: TelemetrySnapshot,
    pub security: SecurityTopology,
}

pub struct GraphSnapshot {
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
}

pub struct GraphEngine {
    pub graph: StableGraph<SymbolId, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub symbol_table: SymbolTable,
    pub root: PathBuf,
    pub data_dir: PathBuf,
    pub file_symbols: HashMap<String, Vec<String>>,
    pub symbol_to_file: HashMap<String, String>,
    pub file_freshness: HashMap<String, FileFreshness>,
    pub adapters: Arc<crate::indexing::parsers::AdapterManager>,
    pub invalidation: InvalidationState,
    pub impact_cache: ImpactCache<ImpactResult>,
    pub graph_version: u64,
    pub telemetry: TelemetrySnapshot,
    pub security: SecurityTopology,
}

impl GraphEngine {
    pub fn canonical_file_key(path: &Path) -> String {
        path.canonicalize()
            .unwrap_or_else(|_| path.to_path_buf())
            .to_string_lossy()
            .to_string()
    }

    pub fn compute_file_freshness(path: &Path, source: &str) -> Result<FileFreshness, String> {
        let metadata = std::fs::metadata(path).map_err(|e| e.to_string())?;
        let mtime_ns = metadata
            .modified()
            .ok()
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| d.as_nanos())
            .unwrap_or(0);

        Ok(FileFreshness {
            mtime_ns,
            size_bytes: metadata.len(),
            content_hash: blake3::hash(source.as_bytes()).to_hex().to_string(),
            parser_adapter_version: PARSER_ADAPTER_VERSION,
            graph_schema_version: GRAPH_SCHEMA_VERSION,
        })
    }

    pub fn should_index(path: &Path) -> bool {
        let s = path.to_string_lossy();
        if s.contains("/.git/")
            || s.contains("/target/")
            || s.contains("/node_modules/")
            || s.contains("/.pi_lite/")
            || s.contains("/venv/")
            || s.contains("/.venv/")
            || s.contains("/.venv_audit/")
            || s.contains("/__pycache__/")
            || s.contains("/.ruff_cache/")
            || s.contains("/.mypy_cache/")
            || s.contains("/.dart_tool/")
            || s.contains("/dist/")
            || s.contains("/build/")
            || s.contains("/coverage/")
            || s.contains("/.pytest_cache/")
            || s.contains("/tmp/")
            || s.contains("/logs/")
            || s.contains("/.pub-cache/")
            || s.contains("/.symlinks/")
        {
            return false;
        }
        matches!(
            path.extension().and_then(|e| e.to_str()),
            Some("rs" | "py" | "ts" | "tsx" | "js" | "jsx" | "go" | "dart")
        )
    }

    pub fn new(root: PathBuf, data_dir: PathBuf) -> Self {
        Self {
            graph: StableGraph::new(),
            index: HashMap::new(),
            symbol_table: SymbolTable::new(),
            root,
            data_dir,
            file_symbols: HashMap::new(),
            symbol_to_file: HashMap::new(),
            file_freshness: HashMap::new(),
            adapters: Arc::new(crate::indexing::parsers::AdapterManager::new()),
            invalidation: InvalidationState::default(),
            impact_cache: ImpactCache::default(),
            graph_version: 0,
            telemetry: TelemetrySnapshot::default(),
            security: SecurityTopology::default(),
        }
    }

    pub fn create_default_snapshot(&self, _version: Option<u64>) -> GraphSnapshot {
        GraphSnapshot {
            graph: self.graph.clone(),
            index: self.index.clone(),
        }
    }

    pub fn snapshot_envelope(&self) -> GraphSnapshotEnvelope {
        let mut tele = self.telemetry.clone();
        tele.graph_nodes = self.node_count();
        tele.graph_edges = self.get_edge_count();
        tele.symbol_table_size = self.symbol_table_len();
        tele.impact_cache = self.impact_cache.metrics();

        GraphSnapshotEnvelope {
            graph_schema_version: GRAPH_SCHEMA_VERSION,
            parser_adapter_version: PARSER_ADAPTER_VERSION,
            graph: self.graph.clone(),
            index: self.index.clone(),
            symbol_table: self.symbol_table.clone(),
            file_symbols: self.file_symbols.clone(),
            file_freshness: self.file_freshness.clone(),
            invalidation: self.invalidation.clone(),
            impact_cache: self.impact_cache.clone(),
            telemetry: tele,
            security: self.security.clone(),
        }
    }

    pub fn restore_from_envelope(&mut self, envelope: GraphSnapshotEnvelope) -> Result<(), String> {
        if envelope.graph_schema_version != GRAPH_SCHEMA_VERSION {
            return Err(format!(
                "snapshot graph schema version mismatch: found {}, expected {}",
                envelope.graph_schema_version, GRAPH_SCHEMA_VERSION
            ));
        }
        if envelope.parser_adapter_version != PARSER_ADAPTER_VERSION {
            return Err(format!(
                "snapshot parser adapter version mismatch: found {}, expected {}",
                envelope.parser_adapter_version, PARSER_ADAPTER_VERSION
            ));
        }
        self.graph = envelope.graph;
        self.index = envelope.index;
        self.symbol_table = envelope.symbol_table;
        self.file_symbols = envelope.file_symbols;
        self.file_freshness = envelope.file_freshness;
        self.invalidation = envelope.invalidation;
        self.impact_cache = envelope.impact_cache;
        self.telemetry = envelope.telemetry;
        self.security = envelope.security;
        Ok(())
    }

    pub fn get_or_create_node(&mut self, id: &str) -> NodeIndex {
        if let Some(&idx) = self.index.get(id) {
            idx
        } else {
            let symbol_id = self.symbol_table.get_or_insert(id);
            let idx = self.graph.add_node(symbol_id);
            self.index.insert(id.to_string(), idx);
            self.telemetry.indexing.indexed_symbols += 1;
            idx
        }
    }

    pub fn resolve_node(&self, idx: NodeIndex) -> Option<String> {
        self.graph
            .node_weight(idx)
            .and_then(|id| self.symbol_table.get(*id))
            .map(|s| s.to_string())
    }

    pub fn add_edge_dedup(&mut self, from: NodeIndex, to: NodeIndex, metadata: EdgeMetadata) {
        let exists = self
            .graph
            .edges_connecting(from, to)
            .any(|edge| edge.weight().kind == metadata.kind);
        if !exists {
            self.graph.add_edge(from, to, metadata.clone());
            self.graph_version += 1;
            self.telemetry.indexing.indexed_edges += 1;

            if metadata.kind == EdgeKind::Call {
                if let (Some(f), Some(t)) = (self.resolve_node(from), self.resolve_node(to)) {
                    self.security.register_flow_edge(f, t);
                }
            }
        }
    }

    pub fn node_count(&self) -> usize {
        self.graph.node_count()
    }
    pub fn get_edge_count(&self) -> usize {
        self.graph.edge_count()
    }
    pub fn symbol_table_len(&self) -> usize {
        self.symbol_table.len()
    }

    pub fn inspect_file_readonly(&self, file_path: &str) -> serde_json::Value {
        let file_key = Self::canonical_file_key(Path::new(file_path));
        let symbol_ids = self
            .file_symbols
            .get(&file_key)
            .cloned()
            .unwrap_or_default();
        let mut outgoing_calls = Vec::new();

        for symbol_id in &symbol_ids {
            if let Some(node_idx) = self.index.get(symbol_id) {
                for edge in self
                    .graph
                    .edges_directed(*node_idx, petgraph::Direction::Outgoing)
                {
                    if edge.weight().kind == EdgeKind::Call {
                        if let Some(target_weight) = self.resolve_node(edge.target()) {
                            outgoing_calls.push(serde_json::json!({
                                "caller": symbol_id,
                                "callee": target_weight
                            }));
                        }
                    }
                }
            }
        }

        serde_json::json!({
            "file": file_path,
            "file_key": file_key,
            "symbols": symbol_ids,
            "outgoing_calls": outgoing_calls,
            "freshness": self.file_freshness.get(&file_key)
        })
    }

    pub fn inspect_file(&mut self, file_path: &str) -> serde_json::Value {
        let sw = crate::graph::telemetry::Stopwatch::start();
        self.telemetry.query.inspect_file_calls += 1;
        let res = self.inspect_file_readonly(file_path);
        self.telemetry.query.inspect_file_total_ms += sw.elapsed_ms();
        res
    }

    pub fn remove_file_nodes(&mut self, file_path: &str) {
        let file_key = Self::canonical_file_key(Path::new(file_path));

        if let Some(symbols) = self.file_symbols.remove(&file_key) {
            for symbol_id in symbols {
                if let Some(node_idx) = self.index.remove(&symbol_id) {
                    self.graph.remove_node(node_idx);
                }
                self.impact_cache.invalidate_symbols(&[symbol_id.clone()]);
                self.security.nodes.remove(&symbol_id);
                self.security.edges.remove(&symbol_id);
                for edges in self.security.edges.values_mut() {
                    edges.remove(&symbol_id);
                }
            }
        }

        self.file_freshness.remove(&file_key);
        self.invalidate_dependent_caches(&file_key);
        self.graph_version += 1;
        self.rebuild_symbol_to_file_index();
    }

    fn invalidate_dependent_caches(&mut self, _file_key: &str) {}

    pub fn get_telemetry_snapshot_readonly(&self) -> TelemetrySnapshot {
        let mut tele = self.telemetry.clone();
        tele.graph_nodes = self.node_count();
        tele.graph_edges = self.get_edge_count();
        tele.symbol_table_size = self.symbol_table_len();
        tele.impact_cache = self.impact_cache.metrics();

        let mut breakdown = GraphBreakdown::default();
        for edge in self.graph.edge_weights() {
            match edge.kind {
                EdgeKind::Call => breakdown.call_edges += 1,
                EdgeKind::Import => breakdown.import_edges += 1,
                EdgeKind::BelongsTo => breakdown.belongs_to_edges += 1,
            }
        }
        // Heuristic for nodes since we don't store kind in weight
        for idx in self.graph.node_indices() {
            if let Some(id) = self.resolve_node(idx) {
                let id_lower = id.to_lowercase();
                if id.contains('/') || id.contains('\\') || id_lower.ends_with(".py") || id_lower.ends_with(".rs") || id_lower.ends_with(".ts") || id_lower.ends_with(".js") || id_lower.ends_with(".go") || id_lower.ends_with(".dart") {
                    breakdown.file_nodes += 1;
                } else if id.contains(':') || id.contains('.') {
                    breakdown.symbol_nodes += 1;
                } else {
                    breakdown.module_nodes += 1;
                }
            }
        }
        tele.breakdown = breakdown;

        let metrics = crate::observability::metrics::get_snapshot();
        tele.rss_mb = metrics.resident_set_mb as u64;
        tele
    }

    pub fn get_telemetry_snapshot(&mut self) -> TelemetrySnapshot {
        self.get_telemetry_snapshot_readonly()
    }

    pub fn rebuild_symbol_to_file_index(&mut self) {
        self.symbol_to_file.clear();
        let mut pairs = Vec::new();
        for (file, symbols) in &self.file_symbols {
            for symbol in symbols {
                pairs.push((symbol.clone(), file.clone()));
            }
        }
        pairs.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
        for (symbol, file) in pairs {
            self.symbol_to_file.entry(symbol).or_insert(file);
        }
    }
}
