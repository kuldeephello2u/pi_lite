//! Batch dispatch service using fully qualified syntax.
use crate::sinks::kafka::{KafkaSink, MessageSink};

pub struct BatchDispatcher {
    pub sink: KafkaSink,
}

impl BatchDispatcher {
    pub fn new(topic: &str) -> Self {
        Self {
            sink: KafkaSink::new(topic),
        }
    }

    pub fn flush_kafka_batch(&mut self, batch_id: &str) -> Result<usize, String> {
        // Fully qualified syntax invocation: <KafkaSink as MessageSink>::dispatch_event
        <KafkaSink as MessageSink>::dispatch_event(&mut self.sink, batch_id)
    }
}
