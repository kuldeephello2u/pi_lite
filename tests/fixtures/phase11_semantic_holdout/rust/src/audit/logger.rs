//! Audit logging facility with same-name dispatch_event method.

pub struct AuditLogger {
    pub prefix: String,
}

impl AuditLogger {
    pub fn new(prefix: &str) -> Self {
        Self {
            prefix: prefix.to_string(),
        }
    }

    pub fn dispatch_event(&self, record: &str) -> bool {
        // Negative control: unrelated method on AuditLogger
        !record.is_empty()
    }
}
