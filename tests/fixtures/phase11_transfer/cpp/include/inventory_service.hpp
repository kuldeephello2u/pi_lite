#pragma once
#include <string>
namespace holdout {
class InventoryService {
public:
    bool reserveStock(const std::string& sku, int qty) { return qty > 0; }
};
}
