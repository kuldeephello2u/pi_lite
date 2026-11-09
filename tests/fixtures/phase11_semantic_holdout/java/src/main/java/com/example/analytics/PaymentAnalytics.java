package com.example.analytics;

/**
 * Negative control: PaymentAnalytics defines processPayment in unrelated package com.example.analytics.
 */
public class PaymentAnalytics {
    public boolean processPayment(String eventId, double amount) {
        return amount > 0;
    }
}

