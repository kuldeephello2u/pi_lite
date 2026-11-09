package com.example.billing

import kotlin.test.Test
import kotlin.test.assertEquals

class BillingServiceTest {
    @Test
    fun testProcessInvoice() {
        val service = BillingService("test_billing")
        val res = service.processInvoice("INV-001")
        assertEquals("INVOICE:test_billing:INV-001:PROCESSED", res)
    }
}

