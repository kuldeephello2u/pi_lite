package com.example.billing

class BillingService(val billingId: String = "primary_billing") : IBillingReceiver {
    /**
     * Primary target method for BillingService.
     */
    fun processInvoice(invoiceId: String): String {
        return "INVOICE:$billingId:$invoiceId:PROCESSED"
    }
}

