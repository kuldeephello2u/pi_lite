use petgraph::stable_graph::{NodeIndex, StableGraph};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum RuntimeNodeKind {
    Provider,
    Widget,
    Unknown,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RuntimeNode {
    pub id: String,
    pub kind: RuntimeNodeKind,
    #[serde(default)]
    pub category: Option<String>,
    #[serde(default)]
    pub blast_radius: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RuntimeEdge {
    pub source: String,
    pub destination: String,
    pub update_count: u32,
    pub latency_ms: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RuntimeTopologyPayload {
    pub nodes: Vec<RuntimeNode>,
    pub edges: Vec<RuntimeEdge>,
    pub weights: HashMap<String, u32>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RuntimeTopology {
    pub graph: StableGraph<RuntimeNode, RuntimeEdge>,
    pub index: HashMap<String, NodeIndex>,
    pub weights: HashMap<String, u32>,
}

impl RuntimeTopology {
    pub fn new() -> Self {
        Self {
            graph: StableGraph::new(),
            index: HashMap::new(),
            weights: HashMap::new(),
        }
    }

    pub fn get_or_add_node(&mut self, id: String, kind: RuntimeNodeKind) -> NodeIndex {
        if let Some(&idx) = self.index.get(&id) {
            // Update kind if it was previously Unknown
            if self.graph[idx].kind == RuntimeNodeKind::Unknown && kind != RuntimeNodeKind::Unknown {
                self.graph[idx].kind = kind;
            }
            idx
        } else {
            let node = RuntimeNode {
                id: id.clone(),
                kind,
                category: None,
                blast_radius: None,
            };
            let idx = self.graph.add_node(node);
            self.index.insert(id, idx);
            idx
        }
    }

    pub fn add_edge(&mut self, source: String, dest: String, update_count: u32, latency_ms: f32) {
        let s_idx = self.get_or_add_node(source.clone(), RuntimeNodeKind::Unknown);
        let d_idx = self.get_or_add_node(dest.clone(), RuntimeNodeKind::Unknown);
        
        let edge = RuntimeEdge {
            source,
            destination: dest,
            update_count,
            latency_ms,
        };
        self.graph.add_edge(s_idx, d_idx, edge);
    }

    pub fn ingest_payload(&mut self, payload: RuntimeTopologyPayload) {
        self.graph.clear();
        self.index.clear();
        self.weights = payload.weights;

        for node in payload.nodes {
            if let Some(&idx) = self.index.get(&node.id) {
                self.graph[idx] = node;
            } else {
                let id = node.id.clone();
                let idx = self.graph.add_node(node);
                self.index.insert(id, idx);
            }
        }

        for edge in payload.edges {
            self.add_edge(edge.source, edge.destination, edge.update_count, edge.latency_ms);
        }
    }
}
