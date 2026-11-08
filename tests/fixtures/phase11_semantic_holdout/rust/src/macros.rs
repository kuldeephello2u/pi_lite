//! Macro definitions for storage operations.

#[macro_export]
macro_rules! flush_storage {
    ($engine:expr) => {
        $engine.flush_buffer()
    };
}

