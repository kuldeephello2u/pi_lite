package com.example.orders;

public class OrderFacade {
    private final OrderService defaultService = new OrderService("facade_service");

    public OrderService getDefaultService() {
        return defaultService;
    }
}

