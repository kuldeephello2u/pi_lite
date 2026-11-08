package com.example.inventory;
public class WarehouseDispatcher {
    private final InventoryService svc = new InventoryService();
    public boolean allocateItems(String sku, int qty) { return svc.reserveStock(sku, qty); }
}
