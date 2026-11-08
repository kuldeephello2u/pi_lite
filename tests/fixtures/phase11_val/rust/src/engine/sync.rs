//! Database sync and dispatchers.

use crate::engine::storage::{MemoryEngine, StorageEngine, StorageError};

pub struct DatabaseSync<'a> {
    engine: &'a mut MemoryEngine,
}

impl<'a> DatabaseSync<'a> {
    pub fn new(engine: &'a mut MemoryEngine) -> Self {
        Self { engine }
    }

    /// Direct concrete caller of MemoryEngine::flush_buffer
    pub fn sync_now(&mut self) -> Result<usize, StorageError> {
        self.engine.flush_buffer()
    }
}

/// Generic bounded dispatch: fn sync_generic<S: StorageEngine>
pub fn sync_generic<S: StorageEngine>(engine: &mut S) -> Result<usize, StorageError> {
    engine.flush_buffer()
}

/// Dynamic trait-object dispatch: fn sync_dyn
pub fn sync_dyn(engine: &mut dyn StorageEngine) -> Result<usize, StorageError> {
    engine.flush_buffer()
}

