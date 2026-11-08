namespace Holdout.Services;
public interface IReceiver { bool ReserveStock(string sku, int qty); }
public class StockAllocator {
    private readonly IReceiver _r;
    public StockAllocator(IReceiver r) { _r = r; }
    public bool Dispatch(string sku, int qty) => _r.ReserveStock(sku, qty);
}
