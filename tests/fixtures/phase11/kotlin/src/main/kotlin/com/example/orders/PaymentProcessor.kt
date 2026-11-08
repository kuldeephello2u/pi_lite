package com.example.orders

interface OrderProcessor {
    fun processOrder(orderId: String): String
}

class PaymentProcessor(private val processor: OrderProcessor) {
    /**
     * Indirect dispatch via OrderProcessor interface.
     */
    fun completePayment(orderId: String): String {
        return processor.processOrder(orderId)
    }
}

