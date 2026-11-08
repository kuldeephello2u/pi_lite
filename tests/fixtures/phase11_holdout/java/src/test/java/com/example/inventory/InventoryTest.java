package com.example.inventory;
public class InventoryTest {
    public void testReserve() { assert new InventoryService().reserveStock("A", 1); }
}
