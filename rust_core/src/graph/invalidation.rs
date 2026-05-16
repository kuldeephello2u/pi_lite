use serde::{Deserialize, Serialize};
use std::collections::{BTreeSet, VecDeque};
use std::path::Path;

use crate::graph::GraphEngine;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub enum InvalidationReason {
    FileChanged,
    FileDeleted,
    ParserVersionChanged,
    GraphSchemaChanged,
    Manual,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct DirtyFile {
    pub file_key: String,
    pub reason: InvalidationReason,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct DirtySymbol {
    pub symbol: String,
    pub reason: InvalidationReason,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct InvalidationState {
    pub dirty_files: BTreeSet<DirtyFile>,
    pub dirty_symbols: BTreeSet<DirtySymbol>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct InvalidationReport {
    pub files_invalidated: Vec<String>,
    pub symbols_invalidated: Vec<String>,
    pub reasons: Vec<InvalidationReason>,
}

impl InvalidationState {
    pub fn is_empty(&self) -> bool {
        self.dirty_files.is_empty() && self.dirty_symbols.is_empty()
    }

    pub fn clear(&mut self) {
        self.dirty_files.clear();
        self.dirty_symbols.clear();
    }
}

impl GraphEngine {
    pub fn mark_file_dirty(&mut self, file_path: &str, reason: InvalidationReason) {
        let file_key = GraphEngine::canonical_file_key(Path::new(file_path));
        self.invalidation
            .dirty_files
            .insert(DirtyFile { file_key, reason });
    }

    pub fn mark_symbol_dirty(&mut self, symbol: impl Into<String>, reason: InvalidationReason) {
        self.invalidation.dirty_symbols.insert(DirtySymbol {
            symbol: symbol.into(),
            reason,
        });
    }

    pub fn invalidation_state(&self) -> &InvalidationState {
        &self.invalidation
    }

    pub fn drain_invalidations(&mut self) -> InvalidationReport {
        let mut report = InvalidationReport::default();
        let mut files: VecDeque<_> = self.invalidation.dirty_files.iter().cloned().collect();
        let mut symbols: BTreeSet<DirtySymbol> = self.invalidation.dirty_symbols.clone();

        self.invalidation.clear();

        while let Some(dirty) = files.pop_front() {
            if !report.reasons.contains(&dirty.reason) {
                report.reasons.push(dirty.reason.clone());
            }
            report.files_invalidated.push(dirty.file_key.clone());

            if let Some(owned) = self.file_symbols.get(&dirty.file_key).cloned() {
                for symbol in owned {
                    symbols.insert(DirtySymbol {
                        symbol,
                        reason: dirty.reason.clone(),
                    });
                }
            }
        }

        for dirty_symbol in symbols {
            if !report.reasons.contains(&dirty_symbol.reason) {
                report.reasons.push(dirty_symbol.reason.clone());
            }
            report.symbols_invalidated.push(dirty_symbol.symbol);
        }

        report.files_invalidated.sort();
        report.files_invalidated.dedup();
        report.symbols_invalidated.sort();
        report.symbols_invalidated.dedup();
        report.reasons.sort();
        report.reasons.dedup();

        report
    }

    pub fn invalidate_file_exact(
        &mut self,
        file_path: &str,
        reason: InvalidationReason,
    ) -> InvalidationReport {
        self.mark_file_dirty(file_path, reason);
        let report = self.drain_invalidations();
        self.remove_file_nodes(file_path);
        report
    }
}
