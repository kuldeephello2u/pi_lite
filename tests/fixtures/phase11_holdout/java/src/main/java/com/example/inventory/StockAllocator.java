package com.example.inventory;
interface IReceiver { boolean reserveStock(String sku, int qty); }
public class StockAllocator {
    private final IReceiver r;
    public StockAllocator(IReceiver r) { this.r = r; }
    public boolean dispatch(String sku, int qty) { return r.reserveStock(sku, qty); }
}
