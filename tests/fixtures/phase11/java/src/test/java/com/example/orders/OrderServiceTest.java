package com.example.orders;

public class OrderServiceTest {
    public void testProcessOrder() {
        OrderService service = new OrderService("test_service");
        String result = service.processOrder("ORD-JV-1");
        assert result.contains("ORD-JV-1");
    }

    public void testInvariant() {
        OrderService service = new OrderService();
        assert "java_primary_service".equals(service.getServiceName());
    }
}

