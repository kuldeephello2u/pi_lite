package com.example.orders

import kotlin.test.Test
import kotlin.test.assertEquals

class OrderServiceTest {
    @Test
    fun testProcessOrder() {
        val service = OrderService("test_service")
        val result = service.processOrder("ORD-KT-1")
        assertEquals("KT:ORDER:test_service:ORD-KT-1:PROCESSED", result)
    }

    @Test
    fun testInvariant() {
        val service = OrderService()
        assertEquals("kt_primary_service", service.serviceName)
    }
}

