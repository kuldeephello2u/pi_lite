//! Order dispatch service directly invoking KafkaSink.
use crate::sinks::kafka::KafkaSink;

pub struct OrderDispatcher {
    pub sink: KafkaSink,
}

impl OrderDispatcher {
    pub fn new(topic: &str) -> Self {
        Self {
            sink: KafkaSink::new(topic),
        }
    }

    pub fn send_order_event(&mut self, order_id: &str) -> Result<usize, String> {
        // Direct concrete invocation on KafkaSink instance
        self.sink.dispatch_event(order_id)
    }
}
