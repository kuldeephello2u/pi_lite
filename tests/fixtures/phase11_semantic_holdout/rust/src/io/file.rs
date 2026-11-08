//! Negative Control 2: FileWriter defines flush_buffer on unrelated filesystem stream.

pub struct FileWriter {
    pub path: String,
}

impl FileWriter {
    pub fn new(path: &str) -> Self {
        Self { path: path.to_string() }
    }

    /// Negative control method: identical name flush_buffer but on FileWriter.
    pub fn flush_buffer(&mut self) -> Result<usize, std::io::Error> {
        Ok(0)
    }
}

