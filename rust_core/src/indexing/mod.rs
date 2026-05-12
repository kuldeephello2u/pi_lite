pub mod incremental;
pub mod parsers;

// Simplified BuildMode for deterministic core
pub enum BuildMode {
    Bootstrap,
    Incremental,
}
