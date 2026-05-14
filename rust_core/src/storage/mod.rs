//! Storage owns snapshot persistence and restore behavior for deterministic graph state.
//! Snapshot compatibility matters; avoid format changes without explicit migration notes.

pub mod snapshots;
