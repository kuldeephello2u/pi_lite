//! Indirect dispatch via Rust trait.

pub trait OrderProcessor {
    fn process_order(&self, order_id: &str) -> String;
}

use crate::order_service::OrderService;

impl OrderProcessor for OrderService {
    fn process_order(&self, order_id: &str) -> String {
        self.process_order(order_id)
    }
}

pub struct PaymentProcessor {
    processor: Box<dyn OrderProcessor>,
}

impl PaymentProcessor {
    pub fn new(processor: Box<dyn OrderProcessor>) -> Self {
        Self { processor }
    }

    /// Indirect polymorphic dispatch via trait object.
    pub fn complete_payment(&self, order_id: &str) -> String {
        self.processor.process_order(order_id)
    }
}

