#include "order_service.hpp"

namespace app {

class CheckoutController {
public:
    explicit CheckoutController(OrderService orderService = OrderService())
        : orderService_(std::move(orderService)) {}

    /**
     * Direct method call on OrderService::processOrder.
     */
    std::string handleCheckout(const std::string& orderId) {
        // Direct call target
        return orderService_.processOrder(orderId);
    }

private:
    OrderService orderService_;
};

} // namespace app

