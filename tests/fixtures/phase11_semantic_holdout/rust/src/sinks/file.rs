//! File event sink implementation (alternative MessageSink implementation).
use crate::sinks::kafka::MessageSink;

pub struct FileSink {
    pub destination_path: String,
    pub bytes_written: usize,
}

impl FileSink {
    pub fn new(path: &str) -> Self {
        Self {
            destination_path: path.to_string(),
            bytes_written: 0,
        }
    }
}

impl MessageSink for FileSink {
    fn dispatch_event(&mut self, payload: &str) -> Result<usize, String> {
        let size = payload.len();
        self.bytes_written += size;
        Ok(size)
    }
}
