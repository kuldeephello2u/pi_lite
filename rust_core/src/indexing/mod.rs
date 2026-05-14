//! Indexing turns repository files into deterministic symbol and relationship inputs.
//! Keep parser behavior bounded, language-specific, and stable across identical inputs.

pub mod incremental;
pub mod parsers;
