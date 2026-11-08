package com.example.orders;

public class OrderService {
    private final String serviceName;

    public OrderService() {
        this("java_primary_service");
    }

    public OrderService(String serviceName) {
        this.serviceName = serviceName;
    }

    /**
     * Primary target method for Java semantic dependency analysis.
     */
    public String processOrder(String orderId) {
        return "JAVA:ORDER:" + serviceName + ":" + orderId + ":PROCESSED";
    }

    public String getServiceName() {
        return serviceName;
    }
}

