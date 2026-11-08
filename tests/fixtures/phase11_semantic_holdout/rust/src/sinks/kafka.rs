//! Kafka event sink implementation.

pub trait MessageSink {
    fn dispatch_event(&mut self, payload: &str) -> Result<usize, String>;
}

pub struct KafkaSink {
    pub topic: String,
    pub delivered: usize,
}

impl KafkaSink {
    pub fn new(topic: &str) -> Self {
        Self {
            topic: topic.to_string(),
            delivered: 0,
        }
    }

    /// Target function: KafkaSink::dispatch_event
    pub fn dispatch_event(&mut self, payload: &str) -> Result<usize, String> {
        let size = payload.len();
        self.delivered += size;
        Ok(size)
    }
}

impl MessageSink for KafkaSink {
    fn dispatch_event(&mut self, payload: &str) -> Result<usize, String> {
        self.dispatch_event(payload)
    }
}
