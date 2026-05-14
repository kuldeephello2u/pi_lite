//! Observability exposes runtime metrics and telemetry context for read-only reporting.
//! Metrics may inform dashboards, but they must not mutate graph semantics or agent authority.

pub mod metrics;
pub mod telemetry_context;
