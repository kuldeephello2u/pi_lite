#include "billing_service.hpp"
#include <cassert>
#include <iostream>

void testProcessInvoice() {
    healthcare::BillingService service("test_dept");
    std::string result = service.processInvoice("INV-2026-001");
    assert(result.find("INV-2026-001") != std::string::npos);
}

void testInvariant() {
    healthcare::BillingService service;
    assert(service.getDepartment() == "billing_primary");
}

int main() {
    testProcessInvoice();
    testInvariant();
    std::cout << "All C++ billing holdout tests passed.\n";
    return 0;
}

