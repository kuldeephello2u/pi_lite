package com.example.payments;

public class PaymentRouter {
    private final IPaymentGateway gateway;

    public PaymentRouter(IPaymentGateway gateway) {
        this.gateway = gateway;
    }

    public String routePayment(String orderId, double amount) {
        return gateway.processPayment(orderId, amount);
    }
}

