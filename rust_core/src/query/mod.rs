//! Query defines bounded read paths and budgets for agent-facing graph requests.
//! Keep query behavior deterministic for the same graph version and input parameters.

pub mod execution;
pub mod query_budget;

pub use query_budget::QueryBudget;
