//! Negative Control: AuditLogger defines process_order on an unrelated struct.

pub struct AuditLogger {
    pub channel: String,
}

impl AuditLogger {
    pub fn new(channel: &str) -> Self {
        Self {
            channel: channel.to_string(),
        }
    }

    /// Negative control method: identical symbol name but completely unrelated to OrderService.
    pub fn process_order(&self, audit_id: &str) -> bool {
        !audit_id.is_empty()
    }
}

