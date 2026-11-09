package com.example.payments;

public interface IPaymentGateway {
    String processPayment(String orderId, double amount);
}
