package com.example.audit

/**
 * Negative Control: AuditLogger defines processOrder in package com.example.audit.
 */
class AuditLogger(val channel: String = "kt_audit") {
    /**
     * Negative control: identical method name processOrder but in unrelated package.
     */
    fun processOrder(auditLogId: String): Boolean {
        return auditLogId.isNotEmpty()
    }
}

