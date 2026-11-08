//! Generic event broadcaster with trait bound.
use crate::sinks::kafka::MessageSink;

pub struct EventBroadcaster;

impl EventBroadcaster {
    pub fn broadcast<S: MessageSink>(sink: &mut S, msg: &str) -> Result<usize, String> {
        // Generic polymorphic dispatch constrained by MessageSink trait bound
        sink.dispatch_event(msg)
    }
}
