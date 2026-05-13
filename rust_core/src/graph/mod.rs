pub mod topology;
pub mod symbol_ids;

// Re-export core graph types for convenience
pub use topology::{
    GraphEngine, GraphSnapshot, GraphSnapshotEnvelope, FileFreshness,
    NodeKind, EdgeKind, EdgeMetadata, SemanticChunk,
};
pub use symbol_ids::{SymbolId, SymbolTable};
