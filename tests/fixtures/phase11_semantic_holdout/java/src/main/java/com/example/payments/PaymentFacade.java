package com.example.payments;

public class PaymentFacade {
    private final PaymentService paymentService = new PaymentService("facade_gateway");

    public PaymentService getPaymentService() {
        return paymentService;
    }
}

