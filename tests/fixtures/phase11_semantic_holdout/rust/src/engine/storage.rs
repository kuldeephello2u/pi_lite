//! Storage engine implementations.

#[derive(Debug, PartialEq, Eq)]
pub enum StorageError {
    DiskFull,
    Corrupted,
}

pub trait StorageEngine {
    fn flush_buffer(&mut self) -> Result<usize, StorageError>;
}

pub struct MemoryEngine {
    pub buffered_bytes: usize,
}

impl MemoryEngine {
    pub fn new(initial_bytes: usize) -> Self {
        Self { buffered_bytes: initial_bytes }
    }

    /// Target function: MemoryEngine::flush_buffer
    pub fn flush_buffer(&mut self) -> Result<usize, StorageError> {
        let flushed = self.buffered_bytes;
        self.buffered_bytes = 0;
        Ok(flushed)
    }
}

impl StorageEngine for MemoryEngine {
    fn flush_buffer(&mut self) -> Result<usize, StorageError> {
        self.flush_buffer()
    }
}

