package com.example.inventory
interface IReceiver { fun reserveStock(sku: String, qty: Int): Boolean }
class StockAllocator(private val r: IReceiver) {
    fun dispatch(sku: String, qty: Int): Boolean = r.reserveStock(sku, qty)
}
