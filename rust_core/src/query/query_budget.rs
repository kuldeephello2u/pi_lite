use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct QueryBudget {
    pub max_depth: u32,
    pub max_nodes: u32,
    pub max_expansions: u32,
    pub timeout_ms: u64,
}

impl Default for QueryBudget {
    fn default() -> Self {
        Self {
            max_depth: 5,
            max_nodes: 500,
            max_expansions: 10000,
            timeout_ms: 1000,
        }
    }
}
