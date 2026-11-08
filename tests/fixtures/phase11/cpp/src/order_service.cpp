#include "order_service.hpp"

namespace app {

OrderService::OrderService(std::string serviceName)
    : serviceName_(std::move(serviceName)) {}

std::string OrderService::processOrder(const std::string& orderId) {
    return "CPP:ORDER:" + serviceName_ + ":" + orderId + ":PROCESSED";
}

const std::string& OrderService::getServiceName() const {
    return serviceName_;
}

} // namespace app

