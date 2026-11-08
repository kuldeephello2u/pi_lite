//! Event emitting macro definitions.

#[macro_export]
macro_rules! emit_sink_event {
    ($sink:expr, $payload:expr) => {
        $sink.dispatch_event($payload)
    };
}
