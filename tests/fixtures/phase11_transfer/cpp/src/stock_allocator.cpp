#include <string>
namespace holdout {
class IReceiver { public: virtual ~IReceiver() = default; virtual bool reserveStock(const std::string& sku, int qty) = 0; };
class StockAllocator {
    IReceiver* r_;
public:
    StockAllocator(IReceiver* r) : r_(r) {}
    bool dispatch(const std::string& sku, int qty) { return r_->reserveStock(sku, qty); }
};
}
