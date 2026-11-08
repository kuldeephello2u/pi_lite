package com.example.orders;

interface IOrderHandler {
    String processOrder(String orderId);
}

public class PaymentProcessor {
    private final IOrderHandler handler;

    public PaymentProcessor(IOrderHandler handler) {
        this.handler = handler;
    }

    /**
     * Indirect dispatch via IOrderHandler interface.
     */
    public String completePayment(String orderId) {
        return handler.processOrder(orderId);
    }
}

