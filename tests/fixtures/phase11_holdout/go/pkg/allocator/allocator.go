package allocator
type Receiver interface { ReserveStock(sku string, qty int) string }
type StockAllocator struct { R Receiver }
func (a *StockAllocator) Dispatch(sku string, qty int) string { return a.R.ReserveStock(sku, qty) }
