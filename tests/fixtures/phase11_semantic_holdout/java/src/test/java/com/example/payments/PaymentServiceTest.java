package com.example.payments;

public class PaymentServiceTest {
    public void testProcessPayment() {
        PaymentService service = new PaymentService("test_gateway");
        String result = service.processPayment("ORD-HOLDOUT-1", 199.99);
        assert result.contains("ORD-HOLDOUT-1");
    }
}

