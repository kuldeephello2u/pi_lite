//! Checkout controller with direct invocation of OrderService::process_order.

use crate::order_service::OrderService;

pub struct CheckoutController {
    order_service: OrderService,
}

impl CheckoutController {
    pub fn new(order_service: OrderService) -> Self {
        Self { order_service }
    }

    /// Direct caller of OrderService::process_order
    pub fn handle_checkout(&self, order_id: &str) -> String {
        // Direct method call
        self.order_service.process_order(order_id)
    }
}

