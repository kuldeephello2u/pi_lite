#include <string>
#include <memory>

namespace healthcare {

class IBillingReceiver {
public:
    virtual ~IBillingReceiver() = default;
    virtual std::string processInvoice(const std::string& invoiceId) = 0;
};

class InsuranceClaimProcessor {
public:
    explicit InsuranceClaimProcessor(std::shared_ptr<IBillingReceiver> receiver)
        : receiver_(std::move(receiver)) {}

    /**
     * Indirect polymorphic virtual dispatch.
     */
    std::string processClaim(const std::string& claimId) {
        return receiver_->processInvoice(claimId);
    }

private:
    std::shared_ptr<IBillingReceiver> receiver_;
};

} // namespace healthcare

