//! Root crate definition and public API re-exports.

pub mod sinks;
pub mod dispatch;
pub mod router;
pub mod audit;
pub mod metrics;
pub mod macros;

// Public re-export exposing KafkaSink at the crate root
pub use sinks::kafka::KafkaSink;
