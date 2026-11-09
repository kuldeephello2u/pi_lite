#include "billing_service.hpp"

namespace healthcare {

BillingService::BillingService(std::string department)
    : department_(std::move(department)) {}

std::string BillingService::processInvoice(const std::string& invoiceId) {
    return "INVOICE:" + department_ + ":" + invoiceId + ":PROCESSED";
}

const std::string& BillingService::getDepartment() const {
    return department_;
}

} // namespace healthcare

