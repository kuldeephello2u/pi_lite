#include <string>
#include <memory>

namespace app {

class IOrderReceiver {
public:
    virtual ~IOrderReceiver() = default;
    virtual std::string processOrder(const std::string& orderId) = 0;
};

class PaymentProcessor {
public:
    explicit PaymentProcessor(std::shared_ptr<IOrderReceiver> receiver)
        : receiver_(std::move(receiver)) {}

    /**
     * Indirect polymorphic virtual dispatch.
     */
    std::string completePayment(const std::string& orderId) {
        return receiver_->processOrder(orderId);
    }

private:
    std::shared_ptr<IOrderReceiver> receiver_;
};

} // namespace app

