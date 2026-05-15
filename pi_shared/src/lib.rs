//! Shared serializable contracts used by Pi Lite Rust crates and PyO3 bindings.
//! Treat these structs and enums as public schema unless a migration updates every consumer.

use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SymbolKind {
    Function,
    Struct,
    Module,
    Variable,
    Unknown,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum SourceType {
    Declared,
    Inferred,
    Observed,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SummaryConfidence {
    pub source: SourceType,
    pub freshness: f32, // 0.0 - 1.0 (version match)
    pub coverage: f32,  // 0.0 - 1.0 (paths represented)
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Range {
    pub start: usize,
    pub end: usize,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RemoteSummary {
    pub input_constraints_json: String,
    pub output_exprs_json: String,
    pub taint_flow_json: String,
    pub input_schema: Option<Schema>,
    pub output_schema: Option<Schema>,
    pub confidence: SummaryConfidence,
    pub commit_hash: String,
}

#[pymethods]
impl Range {
    #[new]
    pub fn new(start: usize, end: usize) -> Self {
        Self { start, end }
    }
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ContractKind {
    Http,
    Database,
    Event,
    UI,
    Internal,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Direction {
    Producer,
    Consumer,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Cardinality {
    Broadcast,
    Queue,
    Unknown,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Schema {
    pub fields: HashMap<String, String>,
    pub required: Vec<String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Contract {
    pub id: String,
    pub kind: ContractKind,
    pub name: String,
    pub direction: Direction,
    pub cardinality: Cardinality,
    pub schema: Option<Schema>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Symbol {
    pub id: String,
    pub name: String,
    pub kind: SymbolKind,
    pub file_path: String,
    pub line_start: usize,
    pub line_end: usize,
    pub signature: Option<String>,
    pub contracts: Vec<Contract>,
    pub remote_summary: Option<RemoteSummary>,
}
