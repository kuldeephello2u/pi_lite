package com.example.billing

interface IBillingReceiver {
    fun processInvoice(invoiceId: String): String
}

class HospitalClaimsProcessor(private val receiver: IBillingReceiver) {
    /**
     * Polymorphic indirect dispatch to IBillingReceiver.
     */
    fun submitClaim(invoiceId: String): String {
        return receiver.processInvoice(invoiceId)
    }
}

