package com.example.billing

class InvoiceController(private val service: BillingService = BillingService()) {
    /**
     * Direct method invocation on BillingService.processInvoice.
     */
    fun createInvoice(invoiceId: String): String {
        return service.processInvoice(invoiceId)
    }
}

