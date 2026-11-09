package com.example.billing

class BillingService(val billingId: String = "primary_billing") : IBillingReceiver {
    /**
     * Primary target method for BillingService.
     */
    override fun processInvoice(invoiceId: String): String {
        return "INVOICE:$billingId:$invoiceId:PROCESSED"
    }
}

