#include "billing_service.hpp"

namespace healthcare {

class InvoiceController {
public:
    explicit InvoiceController(BillingService billingService = BillingService())
        : billingService_(std::move(billingService)) {}

    /**
     * Direct method call on BillingService::processInvoice.
     */
    std::string createInvoice(const std::string& invoiceId) {
        return billingService_.processInvoice(invoiceId);
    }

private:
    BillingService billingService_;
};

} // namespace healthcare

