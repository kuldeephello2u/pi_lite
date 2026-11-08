//! Heuristic candidate: dynamic invocation via macro or any downcasting.

use std::any::Any;

pub struct DynamicDispatcher;

impl DynamicDispatcher {
    /// Ambiguous dispatch via Any downcasting; candidate only.
    pub fn invoke_dynamic(target: &dyn Any) -> Option<String> {
        // Dynamic downcast candidate
        if let Some(_s) = target.downcast_ref::<String>() {
            Some("downcast_ok".to_string())
        } else {
            None
        }
    }
}

