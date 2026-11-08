package com.example.orders;

public class CheckoutController {
    private final OrderService orderService;

    public CheckoutController(OrderService orderService) {
        this.orderService = orderService;
    }

    /**
     * Direct method invocation on OrderService.processOrder.
     */
    public String handleCheckout(String orderId) {
        // Direct call target
        return orderService.processOrder(orderId);
    }
}

