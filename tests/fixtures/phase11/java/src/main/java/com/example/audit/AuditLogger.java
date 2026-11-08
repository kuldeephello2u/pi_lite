package com.example.audit;

/**
 * Negative Control: AuditLogger defines processOrder in an unrelated package.
 */
public class AuditLogger {
    private final String channel;

    public AuditLogger(String channel) {
        this.channel = channel;
    }

    /**
     * Negative control: identical method name processOrder but in package com.example.audit.
     */
    public boolean processOrder(String auditLogId) {
        return auditLogId != null && !auditLogId.isEmpty();
    }
}

