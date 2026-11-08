//! OrderService implementation in Rust.

pub struct OrderService {
    pub service_name: String,
}

impl OrderService {
    pub fn new(service_name: &str) -> Self {
        Self {
            service_name: service_name.to_string(),
        }
    }

    /// Primary target function for Rust semantic dependency analysis.
    pub fn process_order(&self, order_id: &str) -> String {
        format!("ORDER:{}:{}:PROCESSED", self.service_name, order_id)
    }
}

