#include "inventory_service.hpp"
#include <cassert>
int main() { assert(holdout::InventoryService().reserveStock("A", 1)); return 0; }
