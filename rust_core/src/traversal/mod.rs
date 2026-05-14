//! Traversal computes bounded, deterministic dependency and impact views over the graph.
//! Traversal outputs are advisory signals and must not become enforcement decisions.

pub mod impact;

pub use impact::{ImpactNode, ImpactResult};
