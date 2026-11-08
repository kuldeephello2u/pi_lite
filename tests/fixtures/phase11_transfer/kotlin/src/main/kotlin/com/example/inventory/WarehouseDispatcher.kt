package com.example.inventory
class WarehouseDispatcher(private val svc: InventoryService = InventoryService()) {
    fun allocateItems(sku: String, qty: Int): Boolean = svc.reserveStock(sku, qty)
}
