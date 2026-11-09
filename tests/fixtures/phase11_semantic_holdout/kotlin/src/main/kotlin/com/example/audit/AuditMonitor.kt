package com.example.audit

class AuditMonitor {
    /**
     * Unrelated same-name method in audit package (negative control).
     */
    fun processInvoice(invoiceId: String): String {
        return "AUDIT:RECORDED"
    }
}

