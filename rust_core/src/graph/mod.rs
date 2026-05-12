pub mod topology;

// Re-export core graph types for convenience
pub use topology::{GraphEngine, GraphSnapshot, NodeKind, EdgeKind, EdgeMetadata, SemanticChunk};
