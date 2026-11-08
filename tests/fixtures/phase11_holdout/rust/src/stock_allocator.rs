pub trait InventoryReceiver { fn reserve_stock(&self, sku: &str, qty: u32) -> String; }
use crate::inventory_service::InventoryService;
impl InventoryReceiver for InventoryService {
    fn reserve_stock(&self, sku: &str, qty: u32) -> String { self.reserve_stock(sku, qty) }
}
pub struct StockAllocator { r: Box<dyn InventoryReceiver> }
impl StockAllocator {
    pub fn new(r: Box<dyn InventoryReceiver>) -> Self { Self { r } }
    pub fn dispatch(&self, sku: &str, qty: u32) -> String { self.r.reserve_stock(sku, qty) }
}
