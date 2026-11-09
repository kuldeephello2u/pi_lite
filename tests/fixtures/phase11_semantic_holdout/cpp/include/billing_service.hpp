#pragma once

#include <string>

namespace healthcare {

class BillingService {
public:
    explicit BillingService(std::string department = "billing_primary");

    /**
     * Target method for C++ semantic dependency analysis.
     */
    std::string processInvoice(const std::string& invoiceId);

    const std::string& getDepartment() const;

private:
    std::string department_;
};

} // namespace healthcare

