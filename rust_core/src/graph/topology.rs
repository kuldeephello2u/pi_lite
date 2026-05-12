use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use petgraph::stable_graph::{StableGraph, NodeIndex};
use std::path::PathBuf;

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

pub struct GraphSnapshot {
    pub graph: StableGraph<String, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
}

pub struct GraphEngine {
    pub graph: StableGraph<String, EdgeMetadata>,
    pub index: HashMap<String, NodeIndex>,
    pub root: PathBuf,
    pub data_dir: PathBuf,
}

impl GraphEngine {
    pub fn new(root: PathBuf, data_dir: PathBuf) -> Self {
        Self {
            graph: StableGraph::new(),
            index: HashMap::new(),
            root,
            data_dir,
        }
    }

    pub fn create_default_snapshot(&self, _version: Option<u64>) -> GraphSnapshot {
        GraphSnapshot {
            graph: self.graph.clone(),
            index: self.index.clone(),
        }
    }

    pub fn get_or_create_node(&mut self, id: &str) -> NodeIndex {
        if let Some(&idx) = self.index.get(id) {
            idx
        } else {
            let idx = self.graph.add_node(id.to_string());
            self.index.insert(id.to_string(), idx);
            idx
        }
    }

    pub fn node_count(&self) -> usize {
        self.graph.node_count()
    }

    pub fn get_edge_count(&self) -> usize {
        self.graph.edge_count()
    }
}
