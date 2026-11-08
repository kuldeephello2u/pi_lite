//! File dispatcher invoking FileSink.
use crate::sinks::file::FileSink;
use crate::sinks::kafka::MessageSink;

pub struct FileDispatcher {
    pub sink: FileSink,
}

impl FileDispatcher {
    pub fn new(path: &str) -> Self {
        Self {
            sink: FileSink::new(path),
        }
    }

    pub fn sync_file_event(&mut self, data: &str) -> Result<usize, String> {
        // Inherent invocation on FileSink - unrelated to KafkaSink
        self.sink.dispatch_event(data)
    }
}
