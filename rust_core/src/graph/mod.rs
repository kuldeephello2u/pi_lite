//! Graph owns deterministic symbol topology, cache state, invalidation, and telemetry snapshots.
//! Treat exported graph types as substrate contracts; avoid schema changes without migration.

pub mod topology;
pub mod symbol_ids;
pub mod invalidation;
pub mod impact_cache;
pub mod telemetry;
pub mod security_topology;

// Re-export core graph types for convenience
pub use topology::{
    GraphEngine, GraphSnapshot, GraphSnapshotEnvelope, FileFreshness,
    NodeKind, EdgeKind, EdgeMetadata, SemanticChunk,
};
pub use symbol_ids::{SymbolId, SymbolTable};
pub use invalidation::{InvalidationReason, InvalidationState, InvalidationReport};
pub use impact_cache::{ImpactCache, ImpactCacheKey, ImpactCacheMetrics};
pub use telemetry::{TelemetrySnapshot, Stopwatch};
pub use security_topology::{SecurityTopology, SecurityNode, SecurityFlow, SecurityNodeKind, SecurityReport};
