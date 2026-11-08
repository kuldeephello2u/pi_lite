//! Integration test exercising OrderService::process_order.

use phase11_fixture_rust::order_service::OrderService;

#[test]
fn test_order_service_process_order() {
    let service = OrderService::new("rust_test_service");
    let result = service.process_order("ORD-RS-1");
    assert_eq!(result, "ORDER:rust_test_service:ORD-RS-1:PROCESSED");
}

#[test]
fn test_order_service_invariant() {
    let service = OrderService::new("default");
    assert_eq!(service.service_name, "default");
}

