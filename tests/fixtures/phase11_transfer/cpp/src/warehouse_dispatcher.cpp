#include "inventory_service.hpp"
namespace holdout {
class WarehouseDispatcher {
    InventoryService svc_;
public:
    bool allocateItems(const std::string& sku, int qty) { return svc_.reserveStock(sku, qty); }
};
}
