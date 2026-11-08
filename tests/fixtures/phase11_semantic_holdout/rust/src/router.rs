//! Dynamic event router using polymorphic trait objects.
use crate::sinks::kafka::MessageSink;

pub struct RouterService {
    pub sink: Box<dyn MessageSink>,
}

impl RouterService {
    pub fn new(sink: Box<dyn MessageSink>) -> Self {
        Self { sink }
    }

    pub fn route_event(&mut self, data: &str) -> Result<usize, String> {
        // Dynamic dispatch via Box<dyn MessageSink>
        self.sink.dispatch_event(data)
    }
}
