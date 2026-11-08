//! Integration test for KafkaSink event dispatching.
use event_broker_holdout::sinks::kafka::KafkaSink;

#[test]
fn test_kafka_sink_direct_dispatch() {
    let mut sink = KafkaSink::new("orders");
    let result = sink.dispatch_event("order_payload_123");
    assert!(result.is_ok());
    assert_eq!(result.unwrap(), 17);
    assert_eq!(sink.delivered, 17);
}
