//! Graph owns deterministic symbol topology, cache state, invalidation, and telemetry snapshots.
//! Treat exported graph types as substrate contracts; avoid schema changes without migration.

pub mod impact_cache;
pub mod invalidation;
pub mod security_topology;
pub mod symbol_ids;
pub mod telemetry;
pub mod topology;
pub mod runtime_topology;

// Re-export core graph types for convenience
pub use impact_cache::{ImpactCache, ImpactCacheKey, ImpactCacheMetrics};
pub use invalidation::{InvalidationReason, InvalidationReport, InvalidationState};
pub use security_topology::{
    SecurityFlow, SecurityNode, SecurityNodeKind, SecurityReport, SecurityTopology,
};
pub use symbol_ids::{SymbolId, SymbolTable};
pub use telemetry::{Stopwatch, TelemetrySnapshot};
pub use topology::{
    EdgeKind, EdgeMetadata, FileFreshness, GraphEngine, GraphSnapshot, GraphSnapshotEnvelope,
    NodeKind, SemanticChunk,
};
