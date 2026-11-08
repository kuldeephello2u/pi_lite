//! Negative Control 1: NetworkSocket defines flush_buffer on unrelated I/O socket.

pub struct NetworkSocket {
    pub socket_fd: i32,
}

impl NetworkSocket {
    pub fn new(fd: i32) -> Self {
        Self { socket_fd: fd }
    }

    /// Negative control method: identical name flush_buffer but on NetworkSocket.
    pub fn flush_buffer(&mut self) -> Result<usize, std::io::Error> {
        Ok(0)
    }
}

