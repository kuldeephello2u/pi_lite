//! Public Rust library entry for Pi Lite's deterministic X-ray substrate.
//! Exposes graph, indexing, traversal, topology, observability, and PyO3 bindings.

use pyo3::prelude::*;
use pyo3::types::PyModule;
use std::path::PathBuf;

pub mod ast_utils;
pub mod graph;
pub mod indexing;
pub mod observability;
pub mod query;
pub mod storage;
pub mod topology;
pub mod traversal;
pub mod refactor;
pub mod types;
pub mod policy;
pub mod prediction;

extern crate pi_shared;
pub use pi_shared::{Symbol, SymbolKind};

use crate::graph::GraphEngine;

#[pyclass(name = "GraphEngine")]
pub struct PyEngine {
    inner: GraphEngine,
}

#[pymethods]
impl PyEngine {
    #[new]
    #[pyo3(signature = (root=None))]
    pub fn new(root: Option<String>) -> Self {
        let path = root
            .map(PathBuf::from)
            .unwrap_or_else(|| std::env::current_dir().unwrap());
        let inner = GraphEngine::new(path.clone(), path);
        Self { inner }
    }

    pub fn index_directory(&mut self, path: String) -> PyResult<()> {
        self.inner
            .index_directory(&path)
            .map_err(|e| pyo3::exceptions::PyRuntimeError::new_err(e))
    }

    pub fn analyze_impact(&mut self, symbol_id: String) -> PyResult<String> {
        let res = self.inner.analyze_impact_deterministic(&symbol_id, 5);
        serde_json::to_string(&res)
            .map_err(|e| pyo3::exceptions::PyRuntimeError::new_err(e.to_string()))
    }

    pub fn get_trace(&mut self, symbol_id: String, max_depth: u32) -> PyResult<Vec<String>> {
        let mut budget = crate::query::query_budget::QueryBudget::default();
        budget.max_depth = max_depth;
        Ok(self.inner.get_trace(symbol_id, &budget))
    }

    pub fn node_count(&self) -> usize {
        self.inner.node_count()
    }

    #[getter]
    pub fn get_edge_count(&self) -> usize {
        self.inner.get_edge_count()
    }
}

#[pymodule]
fn pi_core_lite(_py: Python, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyEngine>()?;
    Ok(())
}
