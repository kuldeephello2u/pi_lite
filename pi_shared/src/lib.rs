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

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ContractScope {
    Internal,
    External,
    Unknown,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ParamKind {
    Int,
    String,
    Unknown,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct Segment {
    pub is_param: bool,
    pub value: Option<String>,
    pub param_kind: Option<ParamKind>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct Endpoint {
    pub segments: Vec<Segment>,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum CanonicalType {
    Int,
    Float,
    String,
    Bool,
    Object,
    Array,
    Unknown,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SchemaRelation {
    Compatible,
    Risky,
    Breaking,
}

impl CanonicalType {
    pub fn compatibility_with(&self, other: &Self) -> SchemaRelation {
        if self == other && *self != CanonicalType::Unknown { return SchemaRelation::Compatible; }
        match (self, other) {
            (CanonicalType::Unknown, _) | (_, CanonicalType::Unknown) => SchemaRelation::Risky,
            (CanonicalType::Int, CanonicalType::Float) | (CanonicalType::Float, CanonicalType::Int) => SchemaRelation::Risky,
            (CanonicalType::Int, CanonicalType::String) | (CanonicalType::String, CanonicalType::Int) => SchemaRelation::Breaking,
            _ => SchemaRelation::Risky,
        }
    }
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SchemaType {
    Int,
    String,
    Bool,
    Float,
    List,
    Object,
    Unknown,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Field {
    pub name: String,
    pub ty: SchemaType,
    pub canonical_type: CanonicalType,
    pub confidence: f32,
    pub required: bool,
    pub min_val: Option<f64>, // v18 value range
    pub max_val: Option<f64>, // v18 value range
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Schema {
    pub params: Vec<Field>,
    pub body_type: Option<SchemaType>,
    pub response_type: Option<SchemaType>,
    pub confidence: f32, 
    pub observation_count: u64, // Total observations (runtime)
    pub drift_detected: bool,    // True if runtime disagrees with inference
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FieldValue {
    pub name: String,
    pub observed_type: SchemaType,
    pub value_repr: Option<String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PayloadSummary {
    pub fields: Vec<FieldValue>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TraceEvent {
    pub timestamp: u64,
    pub contract_id: ContractId,
    pub direction: Direction,
    pub payload: PayloadSummary,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub struct Version {
    pub major: u16,
    pub minor: u16,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SchemaSource {
    Inferred,
    Annotated,
    OpenAPI,
    Protobuf,
}

#[pyclass(eq)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Channel {
    Http {
        path: Endpoint,
        method: String, 
    },
    Topic { 
        name: String, 
        base_name: String,
        version: Option<String>,
        schema_hash: Option<String>,
    },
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
pub struct BlastRadius {
    pub total_nodes: usize,
    pub max_depth: usize,
    pub service_boundaries: usize,
    pub risk_score: f32,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SubstratePhase {
    ColdStart,
    ReplayingWal,
    ReconcilingSnapshot,
    BootstrapScanning,
    Warm,
    Degraded,
    Recovering,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash, Default)]
pub enum AuthorityState {
    #[default]
    Unverified,      // Default upon ingestion
    SyntaxVerified,  // Parser stability confirmed
    TopologyVerified, // Fingerprint stable across generations
    SemanticVerified, // Semantic signals (contracts/schema) stable
    GovernanceVerified, // Replay behavior stable
    Invariant,        // Explicitly signed or invariant-governed
    Quarantined,      // Isolated due to instability or oscillation
    Contested,        // Identity ancestry ambiguity detected
    Stabilizing,      // Under observation for rehabilitation
    Rehabilitated,    // Reintroduced after quarantine (carries semantic scar)
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum InvariantSeverity {
    Fatal,       // Hard Panic: Historical Corruption, Causal Break.
    Operational, // Soft Panic: Snapshot mismatch (non-fatal if recoverable).
    Inconsistency, // Warning: Asynchronous drift.
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ExecutionContext {
    MainThread,
    Thread(u32),
    AsyncTask(u32),
    Process(u32),
    Startup,
    Shutdown,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum AccessType {
    Read,
    Write,
    Atomic,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum BoundaryKind {
    Api,
    Database,
    Event,
    UI,
    Internal,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum AnomalyKind {
    StructuralDrift,
    SemanticMismatch,
    LogicBreak,
    EntropyDecay,
    ConcurrencyHazard,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct StructuredEvidence {
    pub structural: Vec<String>, 
    pub contextual: Vec<String>, 
    pub confidence: Vec<String>, 
    pub missing: Vec<String>, 
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Schedule {
    PerRequest,
    Background,
    Cron(u32), 
    OneShot,
    Unknown,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq, Hash)]
pub struct DurationHints {
    pub has_network_call: bool,
    pub has_loop: bool,
    pub blocking_io: bool,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct OverlapFactors {
    pub lifecycle: f32,
    pub concurrency: f32,
    pub duration: f32,
    pub schedule: f32,
    pub sync_guard: f32,
    pub boundary_boost: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct BlindSpots {
    pub business_logic: bool,
    pub external_systems: bool,
    pub runtime_timing: bool,
    pub hidden_sync: bool,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct TrustMetrics {
    pub brier_score: f32,
    pub recent_accuracy: f32,
    pub calibration_drift: f32,
    pub trust_coverage: f32,
    pub observations: u64,
    pub question_budget_used: u32,
}
#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct LatencyMetrics {
    pub indexing_ms: f32,
    pub contract_ms: f32,
    pub symbolic_ms: f32,
    pub tracing_ms: f32,
    pub policy_ms: f32,
    pub total_ms: f32,
    pub num_traces: u32,
    pub num_rules: u32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AccuracyMetrics {
    pub precision: f32,
    pub recall: f32,
    pub f1_score: f32,
    pub calibration_error: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct BenchmarkResult {
    pub latency: LatencyMetrics,
    pub accuracy: AccuracyMetrics,
    pub timestamp: u64,
}
#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum RiskBand {
    Low,
    Medium,
    High,
    Critical,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum Action {
    Allow,
    Warn,
    Block,
    Review,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum DecisionKind {
    Allow,
    Warn,
    Block,
    Investigate,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Finding {
    pub symbol_id: String,
    pub kind: String,
    pub message: String,
    pub severity: RiskBand,
    pub confidence: f32,
    pub discovery_time: u64,
    pub evidence_json: Option<String>,
    pub logic_signals: Vec<LogicSignal>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EngineResult {
    pub latency_ms: u32,
    pub findings: Vec<Finding>,
    pub confidence: f32,
    pub decision: DecisionKind,
    pub affected_nodes: std::collections::HashSet<String>,
    pub affected_symbols: std::collections::HashSet<String>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExpectedOutcome {
    pub should_detect: bool,
    pub min_severity: Option<RiskBand>,
    pub decision: DecisionKind,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Scenario {
    pub name: String,
    pub file_path: String,
    pub patch_content: String,
    pub expected: ExpectedOutcome,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct AlphaMultipliers {
    pub lifecycle: f32,
    pub concurrency: f32,
    pub duration: f32,
    pub schedule: f32,
    pub sync_guard: f32,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub enum MissingSignal {
    NoLockDetected,
    NoImmutabilityGuarantee,
    UnknownExecutionOverlap,
    UntracedDataLineage,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LogicSignal {
    pub decision_id: String, 
    pub kind: AnomalyKind,
    pub boundary_kind: ContractKind, 
    pub score: f32,
    pub calibrated_score: f32, 
    pub calibrated_anchor: f32, 
    pub message: String,
    pub range: Range,
    pub evidence: Vec<String>, 
    pub structured_evidence: StructuredEvidence, 
    pub missing_signals: Vec<MissingSignal>, 
    pub reachability: f32,
    pub overlap_probability: f32, 
    pub factors: OverlapFactors, 
    pub interaction_multiplier: f32,
    pub alpha_multipliers: AlphaMultipliers, 
    pub confidence: f32, 
    pub calibrated_confidence: f32, 
    pub confidence_global: f32, 
    pub confidence_repo: f32,   
    pub trust_metrics: TrustMetrics, 
    pub blind_spots: BlindSpots,
    pub stability_band: bool, 
    pub needs_feedback: bool, 
    pub narrative: Option<String>, 
    pub certainty_narrative: Option<String>, 
    pub fix_suggestion: Option<String>, 
    pub semantic_blind_spot: bool, 
}

#[pymethods]
impl LogicSignal {
    #[new]
    pub fn new(kind: AnomalyKind, score: f32, message: String, range: Range) -> Self {
        Self {
            decision_id: "".to_string(), 
            kind,
            boundary_kind: ContractKind::Internal, 
            score,
            calibrated_score: score, 
            calibrated_anchor: 0.5, 
            message,
            range,
            evidence: Vec::new(),
            structured_evidence: StructuredEvidence::default(),
            missing_signals: Vec::new(),
            reachability: 1.0,
            overlap_probability: 1.0,
            factors: OverlapFactors::default(),
            interaction_multiplier: 1.0,
            alpha_multipliers: AlphaMultipliers::default(),
            confidence: 1.0,
            calibrated_confidence: 1.0,
            confidence_global: 1.0,
            confidence_repo: 1.0,
            trust_metrics: TrustMetrics::default(),
            blind_spots: BlindSpots::default(),
            stability_band: false,
            needs_feedback: false,
            narrative: None,
            certainty_narrative: None,
            fix_suggestion: None,
            semantic_blind_spot: false,
        }
    }
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IRNode {
    pub data_json: String, 
    pub range: Range,
    pub raw_text: String,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Protocol {
    HTTP,
    GRPC,
    Kafka,
    Internal,
    FFI,
    WebSocket,
    Event,
    Database,
    GraphQL,
    Web3,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum EdgeKind {
    Strong,   // contract match (spec)
    Semantic, // type/shape match
    Heuristic,// string/topic similarity
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CrossEdge {
    pub from: String,
    pub to: String,
    pub kind: EdgeKind,
    pub confidence: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EventEdge {
    pub publisher: String,
    pub topic: String,
    pub consumers: Vec<String>,
    pub cardinality: Cardinality,
}


#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CanonicalField {
    pub name: String,
    pub ty: CanonicalType,
    pub required: bool,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CanonicalSchema {
    pub fields: Vec<CanonicalField>,
    pub hash: u64,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, Hash, PartialEq, Eq)]
pub enum ContractSource {
    Spec,
    Generated,
    Code,
    Runtime,
    Heuristic,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Hash, PartialEq, Eq)]
pub struct ContractKey {
    pub protocol: Protocol,
    pub route_or_topic: String,
    pub operation: Option<String>,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, Hash, PartialEq, Eq)]
pub enum DriftDirection {
    ProducerToConsumer,
    ConsumerToProducer,
}


#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CoverageMetrics {
    pub edge_coverage: f32,
    pub contract_coverage: f32,
    pub schema_coverage: f32,
    pub drift_coverage: f32,
    pub prediction_reliability: f32,
    pub overall_score: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CoverageSignal {
    pub kind: String,
    pub level: f32,
    pub recommendation: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ContractNode {
    pub key: ContractKey,
    pub version: Option<String>,
    pub schema: CanonicalSchema,
    pub cardinality: Cardinality,
    pub producer_signature: Option<String>,
    pub source: ContractSource,
    pub source_confidence: f32, // Spec-vs-Code validation score
    pub reliability: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DataNode {
    pub id: u64,
    pub symbol: String,
    pub version: u32,
    pub context: String,
    pub range: Range,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DataEdge {
    pub from: u64,
    pub to: u64,
    pub kind_json: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct DataFlowGraph {
    pub nodes: Vec<DataNode>,
    pub edges: Vec<DataEdge>,
    pub latest_version: HashMap<String, u64>,
}


#[pyclass(get_all, set_all)]
#[derive(Serialize, Deserialize, Clone, Debug)]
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
    pub version: Option<Version>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Symbol {
    pub id: String,
    pub name: String,
    pub language: String,
    pub kind: SymbolKind,
    pub file: String,
    pub range: Range,
    pub body_range: Option<Range>,
    pub body_hash: String,
    pub schema: Option<String>,
    pub adapter_weight: f32,
    pub last_modified: u64,
    pub ir_nodes: Vec<IRNode>,
    pub logic_signals: Vec<LogicSignal>,
    pub behavioral_signals: Vec<LogicSignal>,
    pub contracts: Vec<Contract>,
    pub dfg: DataFlowGraph,
    pub confidence: f32,
    pub hit_frequency: u32,
    pub last_seen: u64,
    pub min_confidence: f32,
    pub authority_tier: AuthorityState,
    #[serde(default)]
    pub interpretation_version: Option<u32>,
    #[serde(default)]
    pub contested_since: Option<u64>,
    #[serde(default)]
    pub canonical_winner: Option<String>,
    #[serde(default)]
    pub canonicality_flaps: u32,
    #[serde(default)]
    pub quarantine_history_count: u32,
    #[serde(default)]
    pub last_state_change: u64,
}

#[pymethods]
impl Symbol {
    #[new]
    pub fn new(id: String, name: String, language: String, kind: SymbolKind, file: String, range: Range, authority_tier: AuthorityState) -> Self {
        Self {
            id,
            name,
            language,
            kind,
            file,
            range,
            body_range: None,
            body_hash: "".to_string(),
            schema: None,
            adapter_weight: 1.0,
            last_modified: 0,
            ir_nodes: Vec::new(),
            logic_signals: Vec::new(),
            behavioral_signals: Vec::new(),
            contracts: Vec::new(),
            dfg: DataFlowGraph::default(),
            confidence: 1.0,
            hit_frequency: 0,
            last_seen: 0,
            min_confidence: 0.1,
            authority_tier,
            interpretation_version: None,
            contested_since: None,
            canonical_winner: None,
            canonicality_flaps: 0,
            quarantine_history_count: 0,
            last_state_change: 0,
        }
    }
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum VerificationState {
    Unresolved,
    Verified,
    Broken,
    Shadowed,
    Mismatched,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum VisibilityTier {
    Optimal,
    High,
    Medium,
    Low,
    Blind,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum MatchTier {
    Exact,
    Fuzzy,
    Partial,
    None,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SchemaDiff {
    pub symbol: String,
    pub drift_score: f32,
    pub match_tier: MatchTier,
    pub reason: String,
    pub context: String,
    pub severity: String,
    pub resolution: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemStability {
    pub score: f32,
    pub unstable_scopes: Vec<String>,
}

#[pymethods]
impl SystemStability {
    #[staticmethod]
    #[allow(non_snake_case)]
    pub fn Stable() -> Self {
        Self { score: 1.0, unstable_scopes: Vec::new() }
    }
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImpactResult {
    pub decision: String,
    pub reason: String,
    pub raw_risk: f32,
    pub trust_confidence: f32,
    pub trust_coverage: f32,
    pub trust_score: f32,
    pub visibility_tier: VisibilityTier,
    pub boundary_score: f32,
    pub signal_conflict: bool,
    pub conflicts: Vec<String>,
    pub is_forced: bool,
    pub risk_score: f32,
    pub type_risk: f32,
    pub stability: SystemStability,
    pub semantic_blind_spot: bool,
    pub schema_drifts: Vec<SchemaDiff>,
    pub external_dependency: bool,
    pub external_direction: String,
    pub observation_count: u32,
    pub learned_from: Vec<String>,
    pub likely_causes: Vec<String>,
    pub trace: String,
    pub extraction_confidence: f32,
}

#[pymethods]
impl ImpactResult {
    #[new]
    #[pyo3(signature = (**_kwargs))]
    pub fn new(_kwargs: Option<&Bound<'_, pyo3::types::PyDict>>) -> Self {
        Self {
            decision: "PENDING".to_string(),
            reason: "".to_string(),
            raw_risk: 0.0,
            trust_confidence: 1.0,
            trust_coverage: 1.0,
            trust_score: 1.0,
            visibility_tier: VisibilityTier::Optimal,
            boundary_score: 0.0,
            signal_conflict: false,
            conflicts: Vec::new(),
            is_forced: false,
            risk_score: 0.0,
            type_risk: 0.0,
            stability: SystemStability::Stable(),
            semantic_blind_spot: false,
            schema_drifts: Vec::new(),
            external_dependency: false,
            external_direction: "".to_string(),
            observation_count: 0,
            learned_from: Vec::new(),
            likely_causes: Vec::new(),
            trace: "".to_string(),
            extraction_confidence: 1.0,
        }
    }
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SignalKind {
    Impact,
    Risk,
    Drift,
    Trace,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Signal {
    pub kind: SignalKind,
    pub severity: RiskBand,
    pub confidence: f32,
    pub message: String,
    pub explanation: String,
    pub fix_hint: Option<String>,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum RelationType {
    Reinforces,
    Conflicts,
    DependsOn,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct IntentEdge {
    pub from: IntentType,
    pub to: IntentType,
    pub relation: RelationType,
    pub weight: f32,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum ConfidenceBand {
    High,    // > 0.75
    Medium,  // 0.4 - 0.75
    Low,     // 0.2 - 0.4
    Noise,   // < 0.2
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum IntentType {
    DataAccessSafety,
    ContractStability,
    InputValidation,
    AsyncConsistency,
    CacheConsistency,
    PerformanceOptimization,
    None,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum SourceKind {
    UserDirect,
    Http,
    FileSystem,
    ExternalApi,
    UserInput,
    InternalState,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum SinkKind {
    DbQuery,
    OsCommand,
    Log,
    ExternalApi,
    SqlQuery,
    InternalState,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Source {
    pub kind: SourceKind,
    pub symbol_id: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Sink {
    pub kind: SinkKind,
    pub symbol_id: String,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Hash)]
pub enum SanitizerKind {
    TypeCast,
    SqlEscape,
    HtmlEscape,
    Escape,
    ParamBinding,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GovernanceReport {
    pub decision: Decision,
    pub rationale: String,
    pub total_score: f32,
    pub breakdown: HashMap<String, f32>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DecisionMemory {
    pub last_violation: Option<IntentType>,
    pub oscillation_count: u32,
    pub last_confidence: f32,
    pub symbol_id: String,
    pub last_decision: String,
    pub timestamp: u64,
    pub drift_delta: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ArchitecturalIntent {
    pub intent_type: IntentType,
    pub pattern: String,
    pub constraints: Vec<String>,
    pub is_learned: bool,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LearnedIntent {
    pub pattern_hash: u64,
    pub intent_type: IntentType,
    pub failure_count: u32,
    pub success_rate: f32,
    pub constraint_label: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PerceptionState {
    pub version: u64,
    pub file: String,
    pub decision: Action,
    pub signals: Vec<Signal>,
    pub predicted: Vec<FutureSignal>,
    pub root_cause: Option<String>,
    pub suggestions: Vec<FixSuggestion>,
    pub traces: Vec<TraceEvent>,
    pub affected_nodes: std::collections::HashSet<String>,
    pub affected_symbols: std::collections::HashSet<String>,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum ConfidenceLevel {
    Low,
    Medium,
    High,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum SignalSource {
    Heuristic,
    Ledger,
    Structural,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum UrgencyLevel {
    Immediate, // ACT NOW
    Planned,   // PLAN FOR THIS
    Ignore,    // IGNORE FOR NOW
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FutureSignal {
    pub intent: String,
    pub probability: f32,
    pub confidence: f32,
    pub confidence_level: ConfidenceLevel,
    pub urgency: UrgencyLevel,
    pub source: SignalSource,
    pub explanation: String,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum TriggerType {
    Typing,
    Save,
    PlanRequest,
    Validate,
    CriticalBreach,
    IdleWindow,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum EmissionDecision {
    Emit,
    Suppress,
    EmitDelta,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeltaState {
    pub changed_signals: Vec<Signal>,
    pub decision_changed: bool,
    pub new_predictions: Vec<FutureSignal>,
}

pub type TaskId = String;

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Task {
    pub id: TaskId,
    pub file_path: String,
    pub intent: IntentType,
    pub instructions: String,
    pub depends_on: Vec<TaskId>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChangePlan {
    pub root_cause: IntentType,
    pub tasks: Vec<Task>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BatchSimulationResult {
    pub success: bool,
    pub broken_contracts: Vec<String>,
    pub regressions: Vec<FutureSignal>,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum FeedbackType {
    Success,
    PartialSuccess,
    Failure,
    Regression,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum ApprovalState {
    Auto,
    RequiresApproval,
    Approved,
    Rejected,
}

#[pyclass(eq, eq_int)]
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub enum TaskPriority {
    Normal,
    High,
    Critical,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RevisionState {
    pub revision_count: u32,
    pub root_intent: IntentType,
    pub signature: u64,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProgressState {
    pub completed_tasks: usize,
    pub last_progress_tick: u64,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RevisionMeta {
    pub revision_count: u32,
    pub last_root_cause: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DriftCheck {
    pub user_modified: bool,
    pub contract_drifted: bool,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlanFeedback {
    pub completed: Vec<TaskId>,
    pub failed: Vec<TaskId>,
    pub new_signals: Vec<FutureSignal>,
    pub regressions: Vec<FutureSignal>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecutionBudget {
    pub max_parallel_agents: usize,
    pub cpu_budget_ms: u64,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SystemState {
    pub active_plans: Vec<ChangePlan>,
    pub pending_tasks: Vec<Task>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RefactorProposal {
    pub file_path: String,
    pub patch: String,
    pub new_source: String,
    pub intent: IntentType,
    pub explanation: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SimulationResult {
    pub success: bool,
    pub improvement_score: f32,
    pub regressions: Vec<FutureSignal>,
    pub blast_radius: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProposedAction {
    pub goal: String,
    pub target_symbols: Vec<String>,
    pub intended_change: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RootCause {
    pub trigger: String,
    pub missing_guard: String,    // V30.1: Deeper reasoning
    pub propagation: Vec<String>,
    pub broken_invariant: String, // V30.1: System state reason
    pub violation: IntentType,
    pub impact: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FixSuggestion {
    pub root_issue: String,
    pub required_change: String,
    pub safe_pattern: String,
    pub required_steps: Vec<String>, // V30.1: Procedural steps
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Decision {
    pub action: Action,
    pub confidence: f32,
    pub signals: Vec<Signal>,
    pub explanation: String,
    pub suggested_fix: Option<String>,
    pub fix_suggestion: Option<FixSuggestion>, // V30: Structured fix
    pub attempts: u8,
    pub intent_violation: Option<IntentType>,
    pub root_cause: Option<RootCause>,         // V30: Causal chain
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AgentSession {
    pub session_id: String,
    pub current_goal: String,
    pub attempts: u8,
    pub last_decision: Option<Decision>,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PlanContext {
    pub constraints: Vec<String>,
    pub risks: Vec<Signal>,
    pub impact_summary: String,
    pub past_failures: Vec<String>,
    pub past_successes: Vec<String>,
    pub tradeoffs: Vec<String>,    // V29: Intent tradeoffs
    pub resolutions: Vec<String>,  // V29: Conflict resolutions
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DecisionRecord {
    pub goal: String,
    pub symbol: String,
    pub decision_action: Action,
    pub signals: Vec<Signal>,
    pub fix: Option<String>,
    pub timestamp: u64,
}


#[pymodule]
fn pi_shared(_py: Python, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Action>()?;
    m.add_class::<SignalKind>()?;
    m.add_class::<Signal>()?;
    m.add_class::<Decision>()?;
    m.add_class::<AgentSession>()?;
    m.add_class::<PlanContext>()?;
    m.add_class::<DecisionRecord>()?;
    m.add_class::<ChangePlan>()?;
    m.add_class::<IntentType>()?;
    m.add_class::<RelationType>()?;
    m.add_class::<IntentEdge>()?;
    m.add_class::<ArchitecturalIntent>()?;
    m.add_class::<LearnedIntent>()?;
    m.add_class::<RootCause>()?;
    m.add_class::<FixSuggestion>()?;
    m.add_class::<DecisionKind>()?;
    m.add_class::<RiskBand>()?;
    m.add_class::<SymbolKind>()?;
    m.add_class::<Range>()?;
    m.add_class::<Protocol>()?;
    m.add_class::<Direction>()?;
    m.add_class::<ContractScope>()?;
    m.add_class::<ParamKind>()?;
    m.add_class::<SchemaType>()?;
    m.add_class::<Field>()?;
    m.add_class::<Schema>()?;
    m.add_class::<Version>()?;
    m.add_class::<SchemaSource>()?;
    m.add_class::<Segment>()?;
    m.add_class::<Endpoint>()?;
    m.add_class::<Channel>()?;
    m.add_class::<ContractKind>()?;
    m.add_class::<BoundaryKind>()?;
    m.add_class::<AnomalyKind>()?;
    m.add_class::<StructuredEvidence>()?;
    m.add_class::<OverlapFactors>()?;
    m.add_class::<AlphaMultipliers>()?;
    m.add_class::<TrustMetrics>()?;
    m.add_class::<BlindSpots>()?;
    m.add_class::<MissingSignal>()?;
    m.add_class::<LogicSignal>()?;
    m.add_class::<IRNode>()?;
    m.add_class::<DataNode>()?;
    m.add_class::<DataEdge>()?;
    m.add_class::<DataFlowGraph>()?;
    m.add_class::<Symbol>()?;
    m.add_class::<Contract>()?;
    m.add_class::<SourceType>()?;
    m.add_class::<SummaryConfidence>()?;
    m.add_class::<BlastRadius>()?;
    m.add_class::<RemoteSummary>()?;
    m.add_class::<VerificationState>()?;
    m.add_class::<VisibilityTier>()?;
    m.add_class::<MatchTier>()?;
    m.add_class::<SchemaDiff>()?;
    m.add_class::<SystemStability>()?;
    m.add_class::<ImpactResult>()?;
    m.add_class::<ContractId>()?;
    m.add_class::<TraceEvent>()?;
    m.add_class::<PayloadSummary>()?;
    m.add_class::<FieldValue>()?;
    m.add_class::<LatencyMetrics>()?;
    m.add_class::<AccuracyMetrics>()?;
    m.add_class::<BenchmarkResult>()?;
    m.add_class::<Finding>()?;
    m.add_class::<EngineResult>()?;
    m.add_class::<ExpectedOutcome>()?;
    m.add_class::<Scenario>()?;
    m.add_class::<SourceKind>()?;
    m.add_class::<SinkKind>()?;
    m.add_class::<Source>()?;
    m.add_class::<Sink>()?;
    m.add_class::<SanitizerKind>()?;
    m.add_class::<GovernanceReport>()?;
    m.add_class::<DecisionMemory>()?;
    m.add_class::<PerceptionState>()?;
    m.add_class::<ConfidenceLevel>()?;
    m.add_class::<SignalSource>()?;
    m.add_class::<UrgencyLevel>()?;
    m.add_class::<FutureSignal>()?;
    m.add_class::<TriggerType>()?;
    m.add_class::<EmissionDecision>()?;
    m.add_class::<DeltaState>()?;
    m.add_class::<Task>()?;
    m.add_class::<FeedbackType>()?;
    m.add_class::<ApprovalState>()?;
    m.add_class::<TaskPriority>()?;
    m.add_class::<RevisionState>()?;
    m.add_class::<ProgressState>()?;
    m.add_class::<RevisionMeta>()?;
    m.add_class::<DriftCheck>()?;
    m.add_class::<PlanFeedback>()?;
    m.add_class::<ExecutionBudget>()?;
    m.add_class::<SystemState>()?;
    m.add_class::<RefactorProposal>()?;
    m.add_class::<SimulationResult>()?;
    m.add_class::<ProposedAction>()?;
    Ok(())
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum Lifecycle {
    Startup,
    Shutdown,
    Request,
    Worker,
    Cron,
    Background,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct FidelityMultipliers {
    pub structural_fidelity: f32,
    pub contextual_fidelity: f32,
    pub path_fidelity: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct LanguagePrior {
    pub base: f32,
    pub learned_delta: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct BoundaryPrior {
    pub weight: f32,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Access {
    pub variable: String,
    pub kind: String, // READ / WRITE
    pub context: String, // THREAD / MAIN
    pub version: u64,
    pub last_write: Option<String>,
    pub file: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LockEdge {
    pub from: String,
    pub to: String,
    pub file: String,
}

#[pyclass(get_all, set_all)]
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CalleeRef {
    pub id: Option<String>,
    pub local_name: Option<String>,
    pub origin_module: Option<String>, // [V100] Import-aware resolution
    pub protocol: Option<Protocol>,
    pub endpoint: Option<String>,
}

#[pymethods]
impl CalleeRef {
    #[new]
    #[pyo3(signature = (id=None, local_name=None, origin_module=None, protocol=None, endpoint=None))]
    pub fn new(id: Option<String>, local_name: Option<String>, origin_module: Option<String>, protocol: Option<Protocol>, endpoint: Option<String>) -> Self {
        Self { id, local_name, origin_module, protocol, endpoint }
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
    pub caller_schema: Option<String>,
    pub response_expectation: Option<String>,
    pub dynamic_uncertainty: bool,
    pub semantic_markers: Vec<String>,
    pub signal_conflict: bool,
    pub dynamic_risk_level: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Hash)]
pub enum ConcurrencyKind {
    LockAcquire,
    LockRelease,
    ThreadSpawn,
    AsyncFunction,
    AtomicOp,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRAssignOp {
    pub target: String,
    pub value_repr: String,
    pub is_init: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRCallArgOp {
    pub function: String,
    pub arg: String,
    pub context: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRReturnOp {
    pub value: String,
    pub context: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRAccessOp {
    pub symbol: String,
    pub access_type: AccessType,
    pub context: String,
    pub exec_context: ExecutionContext,
    pub schedule: Schedule,
    pub duration: DurationHints,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRImport {
    pub module: String,
    pub symbol: Option<String>,
    pub alias: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct IRConcurrency {
    pub kind: ConcurrencyKind,
    pub symbol: Option<String>,
    pub context: ExecutionContext,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub enum IRData {
    Assignment(IRAssignOp),
    Import(IRImport),
    ControlFlow { kind: ControlFlowKind, condition: Option<String> },
    DataFlow { source: String, target: String, transformation: Option<String> },
    Concurrency(IRConcurrency),
    Call(IRCallArgOp),
    Return(IRReturnOp),
    Access(IRAccessOp),
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub enum ControlFlowKind {
    If,
    Loop,
    Return,
    Break,
    Continue,
}

#[derive(Debug, Clone)]
pub struct InternalIRNode {
    pub data: IRData,
    pub range: Range,
    pub raw_text: String,
}
