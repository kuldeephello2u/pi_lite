package com.example.payments;

public class PaymentService implements IPaymentGateway {
    private final String gatewayName;

    public PaymentService() {
        this("default_gateway");
    }

    public PaymentService(String gatewayName) {
        this.gatewayName = gatewayName;
    }

    @Override
    public String processPayment(String orderId, double amount) {
        return "PAID:" + orderId + ":" + amount;
    }

    public String processPayment(String orderId, int loyaltyPoints) {
        return "POINTS:" + orderId + ":" + loyaltyPoints;
    }

    public String getGatewayName() {
        return gatewayName;
    }
}

