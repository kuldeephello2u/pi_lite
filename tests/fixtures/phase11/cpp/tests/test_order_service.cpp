#include "order_service.hpp"
#include <cassert>
#include <iostream>

void testProcessOrder() {
    app::OrderService service("test_service");
    std::string result = service.processOrder("ORD-CPP-1");
    assert(result.find("ORD-CPP-1") != std::string::npos);
}

void testInvariant() {
    app::OrderService service;
    assert(service.getServiceName() == "cpp_primary_service");
}

int main() {
    testProcessOrder();
    testInvariant();
    std::cout << "All C++ tests passed.\n";
    return 0;
}

