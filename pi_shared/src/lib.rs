use pyo3::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SymbolKind {
    Function,
    Struct,
    Trait,
    Module,
    Unknown,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum SourceType {
    Declared,
    Inferred,
    Observed,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum AuthorityState {
    Verified,
    Unverified,
    Inferred,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum VerificationState {
    Resolved,
    Unresolved,
    Ambiguous,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SummaryConfidence {
    pub source: SourceType,
    pub freshness: f32,
    pub coverage: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct Range {
    pub start: usize,
    pub end: usize,
}

#[pymethods]
impl Range {
    #[new]
    pub fn new(start: usize, end: usize) -> Self {
        Self { start, end }
    }
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct Schema {
    pub fields: HashMap<String, String>,
    pub required: Vec<String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RemoteSummary {
    pub repo_url: String,
    pub summary: String,
    pub confidence: SummaryConfidence,
    pub last_updated: u64,
    pub commit_hash: String,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ContractKind {
    Inbound,
    Outbound,
    Internal,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Protocol {
    Http,
    Database,
    Event,
    Ui,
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
    OneToOne,
    OneToMany,
    ManyToOne,
    ManyToMany,
    Unknown,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ContractScope {
    Public,
    Internal,
    Private,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SchemaSource {
    Declared,
    Inferred,
    Observed,
}

#[pyclass]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Channel {
    Http { method: String, path: String },
    Event { topic: String },
    Database { table: String },
    Internal(),
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct ContractId {
    pub repo_id: String,
    pub symbol_id: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Contract {
    pub id: ContractId,
    pub protocol: Protocol,
    pub direction: Direction,
    pub cardinality: Cardinality,
    pub scope: ContractScope,
    pub channel: Channel,
    pub schema: Option<Schema>,
    pub schema_source: SchemaSource,
    pub extraction_confidence: f32,
    pub match_confidence: f32,
    pub version: Option<String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct CalleeRef {
    pub id: Option<String>,
    pub local_name: Option<String>,
    pub origin_module: Option<String>,
    pub receiver_type: Option<String>,
    pub trait_name: Option<String>,
}

impl CalleeRef {
    pub fn new(
        id: Option<String>,
        local_name: Option<String>,
        origin_module: Option<String>,
        receiver_type: Option<String>,
        trait_name: Option<String>,
    ) -> Self {
        Self { id, local_name, origin_module, receiver_type, trait_name }
    }
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Call {
    pub caller: String,
    pub caller_file: String,
    pub callee: CalleeRef,
    pub range: Range,
    pub confidence: f32,
    pub edge_confidence: f32,
    pub verification_status: VerificationState,
    pub last_verified: u64,
    pub reconfirmation_count: u32,
    pub caller_schema: Option<Schema>,
    pub response_expectation: Option<Schema>,
    pub dynamic_uncertainty: bool,
    pub semantic_markers: Vec<String>,
    pub signal_conflict: bool,
    pub dynamic_risk_level: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InternalIRNode {
    pub id: String,
    pub kind: String,
    pub range: Range,
    pub metadata: HashMap<String, String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Symbol {
    pub id: String,
    pub name: String,
    pub language: String,
    pub kind: SymbolKind,
    pub file_path: String,
    pub range: Range,
    pub body_range: Option<Range>,
    pub authority: AuthorityState,
    pub signature: Option<String>,
    pub contracts: Vec<Contract>,
    pub remote_summary: Option<RemoteSummary>,
}

impl Symbol {
    pub fn new(
        id: String,
        name: String,
        language: String,
        kind: SymbolKind,
        file_path: String,
        range: Range,
        authority: AuthorityState,
    ) -> Self {
        Self {
            id,
            name,
            language,
            kind,
            file_path,
            range,
            body_range: None,
            authority,
            signature: None,
            contracts: Vec::new(),
            remote_summary: None,
        }
    }

    pub fn line_start(&self) -> usize {
        self.range.start
    }

    pub fn line_end(&self) -> usize {
        self.range.end
    }
}
