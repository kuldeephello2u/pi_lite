package com.example.orders

class CheckoutController(private val orderService: OrderService = OrderService()) {
    /**
     * Direct method invocation on OrderService.processOrder.
     */
    fun handleCheckout(orderId: String): String {
        // Direct call target
        return orderService.processOrder(orderId)
    }
}

