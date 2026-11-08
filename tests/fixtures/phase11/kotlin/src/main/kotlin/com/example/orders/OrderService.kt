package com.example.orders

class OrderService(val serviceName: String = "kt_primary_service") {
    /**
     * Primary target method for Kotlin semantic dependency analysis.
     */
    fun processOrder(orderId: String): String {
        return "KT:ORDER:$serviceName:$orderId:PROCESSED"
    }
}

