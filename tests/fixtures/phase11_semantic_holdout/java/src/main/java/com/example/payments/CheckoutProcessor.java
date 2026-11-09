package com.example.payments;

public class CheckoutProcessor {
    private final PaymentService paymentService;

    public CheckoutProcessor(PaymentService paymentService) {
        this.paymentService = paymentService;
    }

    public String processOrderCheckout(String orderId, double total) {
        return paymentService.processPayment(orderId, total);
    }
}

